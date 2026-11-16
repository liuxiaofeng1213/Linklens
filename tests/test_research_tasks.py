import asyncio
import json
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.applications.linklens.services.research_tasks.intake_service import ResearchTaskIntake
from app.applications.linklens.integrations.feishu_task_events import FeishuTaskEvents
from app.applications.linklens.infra.feishu_config import FeishuSettings
from lark_oapi.api.drive.v1 import P2DriveFileBitableRecordChangedV1
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.applications.linklens.agents.codex_agent import CodexTurnInterrupted
from app.applications.linklens.infra.database import Database
from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient, FeishuClientError
from app.applications.linklens.models import ResearchTaskRun, ResearchTaskNotice
from app.applications.linklens.schemas.feishu import FeishuErrorCode
from app.applications.linklens.schemas.research_task import ResearchTaskResult, ResearchTaskSnapshot
from app.applications.linklens.services.research_tasks.result_service import ResearchResultService
from app.applications.linklens.services.research_tasks.task_service import (
    ResearchTaskInputError, ResearchTaskLeaseLostError, ResearchTaskService,
)
from app.applications.linklens.workers.research_tasks import ResearchWorker, agent_output_schema, parse_agent_result


class FakeFeishu:
    def __init__(self, config):
        self.config = config
        self.input = {
            "APP名": [{"text": "Example"}], "包名": "com.example.app",
            "分析范围": ["Deeplink分析", "友商接入情况"], "具体要求": "检查扫码入口",
        }
        self.tables = {
            config.task_table_id: {"recTask123": {"record_id": "recTask123", "fields": self.input}},
            config.deeplink_table_id: {}, config.competitor_intel_table_id: {},
        }
        self.searches = []
        self.relation_shape = "strings"
        self.creates = 0
        self.client_tokens = []
        self.timeout_after_create = False
        self.reject_creates = False
        self.reject_completion = False

    async def get_bitable_record(self, url, *, table_id, record_id):
        await asyncio.sleep(0)
        if record_id not in self.tables[table_id]:
            raise FeishuClientError(FeishuErrorCode.NOT_FOUND, "missing")
        record = deepcopy(self.tables[table_id][record_id])
        if "所属任务" in record["fields"]:
            ids = record["fields"]["所属任务"]
            if self.relation_shape == "link_record_ids":
                record["fields"]["所属任务"] = {"link_record_ids": ids}
            elif self.relation_shape == "objects":
                record["fields"]["所属任务"] = [{"record_ids": ids, "text": "task", "type": "text"}]
            elif self.relation_shape == "wrong":
                record["fields"]["所属任务"] = {"link_record_ids": ["recWrong"]}
        return record

    async def list_bitable_records(self, url, *, table_id):
        raise AssertionError("研究结果写回不应全量读取结果表")

    async def search_bitable_records(self, url, *, table_id, field_name, contains, max_records=2, operator="contains"):
        self.searches.append((table_id, field_name, contains, max_records))
        return deepcopy([
            record for record in self.tables[table_id].values()
            if (record["fields"].get(field_name) == contains if operator == "is"
                else contains in record["fields"].get(field_name, ""))
        ][:max_records])

    async def update_bitable_record(self, url, *, table_id, record_id, fields):
        if self.reject_completion and fields.get("执行状态") == "已完成":
            raise FeishuClientError(FeishuErrorCode.PERMISSION_DENIED, "denied")
        self.tables[table_id][record_id]["fields"].update(deepcopy(fields))
        return deepcopy(self.tables[table_id][record_id])

    async def create_bitable_records(self, url, *, table_id, records, client_token=None):
        assert UUID(client_token).version == 4
        self.client_tokens.append(client_token)
        if self.reject_creates:
            raise FeishuClientError(FeishuErrorCode.PERMISSION_DENIED, "denied")
        created = []
        for fields in records:
            self.creates += 1
            record_id = f"recResult{self.creates}"
            record = {"record_id": record_id, "fields": deepcopy(fields)}
            self.tables[table_id][record_id] = record
            created.append(record)
        if self.timeout_after_create:
            self.timeout_after_create = False
            raise FeishuClientError(FeishuErrorCode.TIMEOUT, "timeout", retryable=True)
        return deepcopy(created)


@pytest.fixture
def research(tmp_path):
    config = ResearchTaskSettings(
        _env_file=None, workspace_root=tmp_path / "work",
        writeback_retries=1, writeback_retry_delay_seconds=0,
    )
    db = Database(tmp_path / "test.db")
    ResearchTaskRun.__table__.create(db.engine)
    ResearchTaskNotice.__table__.create(db.engine)
    feishu = FakeFeishu(config)
    tasks = ResearchTaskService(db, feishu, config)
    results = ResearchResultService(feishu, tasks, config)
    yield SimpleNamespace(config=config, db=db, feishu=feishu, tasks=tasks, results=results)
    db.dispose()


def output(*, competitor_status="completed", no_findings=False):
    return {
        "package_name": "com.example.app", "summary": "静态分析完成",
        "deeplinks": {
            "status": "no_findings" if no_findings else "completed", "summary": "检查 Manifest",
            "entries": [] if no_findings else [{
                "scheme": "example", "host": "qr", "path_pattern": "/scan",
                "inferred_destination": "扫码页（推测）", "source_type": "static_manifest",
                "confidence": "inferred", "params": [{"name": "id", "required": None}],
            }], "limitations": ["未实机验证"], "error": None,
        },
        "competitor_intel": {
            "status": competitor_status, "summary": "检查公开资料",
            "entries": [] if competitor_status in ("failed", "no_findings") else [{
                "vendor": "OEM", "capability": "Widget", "description": "存在接入线索",
                "status": "rumored", "source_type": "public_info", "confidence": "inferred",
                "source_url": "https://example.com/source",
            }], "limitations": [], "error": "资料不可访问" if competitor_status == "failed" else None,
        },
    }


def worker(research, data=None, executor=None):
    calls = []
    def execute(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(final_response=json.dumps(data or output()), thread_id="thread", turn_id="turn")
    instance = ResearchWorker(
        research.tasks, research.results, research.config, executor=executor or execute,
        codex_home=research.config.workspace_root / "codex-home",
    )
    return instance, calls


@pytest.mark.anyio
async def test_submit_concurrent_history_and_input_validation(research):
    responses = await asyncio.gather(*(research.tasks.submit("recTask123") for _ in range(8)))
    assert len({r.run_id for r in responses}) == 1
    first_id = responses[0].run_id
    with research.db.session() as s:
        assert s.scalar(select(func.count()).select_from(ResearchTaskRun)) == 1
        run = s.get(ResearchTaskRun, first_id)
        run.status = "completed"
        run.phase = "finished"
    research.feishu.input["分析范围"].reverse()
    research.feishu.input["执行摘要"] = "excluded from hash"
    assert (await research.tasks.submit("recTask123")).run_id == first_id
    research.feishu.input["具体要求"] = "new requirement"
    second = await research.tasks.submit("recTask123")
    assert second.run_id != first_id
    with research.db.session() as s:
        s.get(ResearchTaskRun, second.run_id).status = "failed"
    research.feishu.input["分析范围"] = ["Deeplink分析", "Deeplink分析"]
    with pytest.raises(ResearchTaskInputError):
        await research.tasks.submit("recTask123")


@pytest.mark.anyio
async def test_worker_complete_and_timeout_reconciliation(research):
    started = await research.tasks.submit("recTask123")
    research.feishu.timeout_after_create = True
    instance, calls = worker(research)
    assert await instance.process_once()
    run = research.tasks.get_run(started.run_id)
    assert run.status == "completed" and run.phase == "finished"
    assert run.agent_thread_id == "thread" and run.agent_turn_id == "turn"
    assert len(calls) == 1 and research.feishu.creates == 2
    assert calls[0]["output_schema"] == agent_output_schema()
    assert calls[0]["developer_instructions"].endswith(
        json.dumps(agent_output_schema(), ensure_ascii=False)
    )
    assert len(run.writeback_progress["records"]) == 2
    assert set(run.writeback_progress["client_tokens"].values()) == set(research.feishu.client_tokens)
    assert research.feishu.input["执行状态"] == "已完成"
    deeplink = next(iter(research.feishu.tables[research.config.deeplink_table_id].values()))["fields"]
    assert len(deeplink) == 19 and deeplink["所属任务"] == ["recTask123"]
    assert deeplink["是否导出"] == "未知" and deeplink["证据类型"] == "Manifest声明"
    assert started.run_id in deeplink["备注"]
    assert not await instance.process_once()


@pytest.mark.anyio
@pytest.mark.parametrize("data, expected", [
    (output(competitor_status="failed"), "partial"),
    (output(competitor_status="no_findings", no_findings=True), "completed"),
])
async def test_partial_and_no_findings(research, data, expected):
    started = await research.tasks.submit("recTask123")
    instance, _ = worker(research, data=data)
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == expected
    if data["deeplinks"]["status"] == "no_findings":
        assert research.feishu.creates == 0
        assert "未发现" in research.feishu.input["执行摘要"]


@pytest.mark.anyio
async def test_writeback_retry_does_not_rerun_agent(research):
    started = await research.tasks.submit("recTask123")
    research.feishu.reject_creates = True
    instance, calls = worker(research)
    await instance.process_once()
    run = research.tasks.get_run(started.run_id)
    assert run.status == "failed" and run.phase == "writeback" and run.result
    first_token = research.feishu.client_tokens[0]
    assert list(run.writeback_progress["client_tokens"].values()) == [first_token]
    research.feishu.reject_creates = False
    assert (await research.tasks.submit("recTask123")).run_id == started.run_id
    # 模拟 Worker 重启：token 必须从数据库恢复，不依赖原实例内存。
    restarted, restarted_calls = worker(research)
    await restarted.process_once()
    assert research.tasks.get_run(started.run_id).status == "completed"
    assert len(calls) == 1
    assert not restarted_calls
    assert research.feishu.client_tokens[1] == first_token


@pytest.mark.anyio
async def test_writeback_token_persisted_before_request(research, monkeypatch):
    started = await research.tasks.submit("recTask123")
    original = research.feishu.create_bitable_records
    async def create(url, *, table_id, records, client_token=None):
        progress = research.tasks.get_run(started.run_id).writeback_progress
        assert client_token in progress["client_tokens"].values()
        return await original(url, table_id=table_id, records=records, client_token=client_token)
    monkeypatch.setattr(research.feishu, "create_bitable_records", create)
    instance, _ = worker(research)
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == "completed"


@pytest.mark.anyio
async def test_final_status_retry_does_not_duplicate_records(research):
    started = await research.tasks.submit("recTask123")
    research.feishu.reject_completion = True
    instance, calls = worker(research)
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).phase == "finalize"
    research.feishu.reject_completion = False
    await research.tasks.submit("recTask123")
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == "completed"
    assert research.feishu.creates == 2 and len(calls) == 1


@pytest.mark.anyio
async def test_ownership_and_crash_recovery(research):
    started = await research.tasks.submit("recTask123")
    first = research.tasks.claim_next("first")
    assert research.tasks.claim_next("second") is None
    with research.db.session() as s:
        s.get(ResearchTaskRun, first.run_id).lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    with pytest.raises(ResearchTaskLeaseLostError):
        research.tasks.heartbeat(first.run_id, first.worker_id)
    assert research.tasks.recover_expired() == 1
    instance, calls = worker(research)
    await instance.process_once()
    assert not calls
    assert research.tasks.get_run(started.run_id).status == "interrupted"
    assert (await research.tasks.submit("recTask123")).run_id != started.run_id
    with pytest.raises(ResearchTaskLeaseLostError):
        research.tasks.update_owned(first.run_id, first.worker_id, status="completed")


@pytest.mark.anyio
async def test_agent_invalid_result_never_written(research):
    started = await research.tasks.submit("recTask123")
    data = output(); data["package_name"] = "com.other.app"
    instance, _ = worker(research, data=data)
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == "failed"
    assert research.feishu.creates == 0


@pytest.mark.anyio
@pytest.mark.parametrize("raw", [
    "这是一段说明文字",
    "```json\n" + json.dumps(output()) + "\n```",
    json.dumps({"package_name": "com.example.app"}),
    json.dumps(dict(output(), competitor_intel=None)),
    json.dumps(dict(output(), deeplinks=dict(output()["deeplinks"], status="success"))),
    json.dumps(dict(output(), deeplinks=dict(output()["deeplinks"], entries=[]))),
    json.dumps(dict(output(), deeplinks=dict(output()["deeplinks"], entries=[{
        "scheme": "example", "source_type": "invented_source",
    }]))),
])
async def test_invalid_output_never_reaches_writeback(research, raw):
    started = await research.tasks.submit("recTask123")
    def execute(**kwargs):
        assert kwargs["output_schema"] == agent_output_schema()
        return SimpleNamespace(final_response=raw, thread_id="thread", turn_id="turn")
    instance, _ = worker(research, executor=execute)
    await instance.process_once()
    run = research.tasks.get_run(started.run_id)
    assert run.status == "failed" and run.phase == "analysis"
    assert run.result is None
    assert research.feishu.creates == 0
    assert research.feishu.input["执行状态"] == "失败"


def test_prompt_schema_and_native_intent_array():
    schema = agent_output_schema()
    assert schema["$defs"]["DeeplinkEntry"]["additionalProperties"] is False
    intent_schema = schema["$defs"]["DeeplinkEntry"]["properties"]["intent_conditions"]
    assert [branch["type"] for branch in intent_schema["anyOf"]] == ["array", "null"]
    task = ResearchTaskSnapshot(record_id="recTask123", app_name="Example", package_name="com.example.app", analysis_scopes=["Deeplink分析", "友商接入情况"])
    data = output()
    data["deeplinks"]["entries"][0]["intent_conditions"] = [{"actions": ["android.intent.action.VIEW"]}]
    result = parse_agent_result(json.dumps(data), task)
    assert result.deeplinks.entries[0].intent_conditions[0]["actions"] == ["android.intent.action.VIEW"]
    data["deeplinks"]["entries"][0]["intent_conditions"] = json.dumps(data["deeplinks"]["entries"][0]["intent_conditions"])
    with pytest.raises(ValueError):
        parse_agent_result(json.dumps(data), task)


def test_gateway_schema_keeps_contract_and_local_validation():
    schema = agent_output_schema()
    removed = {"minLength", "maxLength", "pattern", "minItems", "maxItems", "minimum", "maximum"}
    def check(node):
        if isinstance(node, dict):
            assert not removed.intersection(node)
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)
    check(schema)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    entry = schema["$defs"]["CompetitorIntelEntry"]
    assert entry["properties"]["source_type"]["enum"] == ["public_info", "static_code", "verified"]
    assert ResearchTaskResult.model_json_schema()["properties"]["package_name"]["pattern"]
    task = ResearchTaskSnapshot(record_id="recTask123", app_name="Example", package_name="com.example.app", analysis_scopes=["Deeplink分析", "友商接入情况"])
    for changes in ({"package_name": "invalid package"}, {"summary": "x" * 4097}):
        with pytest.raises(ValueError):
            parse_agent_result(json.dumps(dict(output(), **changes)), task)


@pytest.mark.anyio
async def test_heartbeat_keeps_slow_analysis_owned(research, monkeypatch):
    research.config.heartbeat_interval_seconds = 0.05
    research.config.lease_seconds = 0.5
    started = await research.tasks.submit("recTask123")
    ticks = []
    original = research.tasks.heartbeat
    def heartbeat(*args):
        ticks.append(args)
        return original(*args)
    monkeypatch.setattr(research.tasks, "heartbeat", heartbeat)
    def slow(**kwargs):
        kwargs["on_event"](SimpleNamespace(method="turn/started", payload=SimpleNamespace(thread_id="early-thread", turn=SimpleNamespace(id="early-turn"))))
        time.sleep(0.65)
        return SimpleNamespace(final_response=json.dumps(output()), thread_id="early-thread", turn_id="early-turn")
    instance, _ = worker(research, executor=slow)
    await instance.process_once()
    assert len(ticks) >= 2
    assert research.tasks.get_run(started.run_id).status == "completed"


@pytest.mark.anyio
async def test_interrupted_analysis_has_history_and_no_result_write(research):
    started = await research.tasks.submit("recTask123")
    def interrupted(**kwargs):
        raise CodexTurnInterrupted(thread_id="stopped-thread", turn_id="stopped-turn")
    instance, _ = worker(research, executor=interrupted)
    await instance.process_once()
    run = research.tasks.get_run(started.run_id)
    assert run.status == "interrupted" and run.agent_thread_id == "stopped-thread"
    assert research.feishu.creates == 0
    assert (await research.tasks.submit("recTask123")).run_id != started.run_id


def test_task_http_entry_removed_and_api_still_starts(research, monkeypatch):
    from app.applications.linklens import main
    monkeypatch.setattr(main.settings, "database_path", research.db.path)
    with TestClient(main.app) as client:
        assert client.post("/api/research-tasks/start", json={"record_id": "recTask123"}).status_code == 404
        assert client.get("/healthz").status_code == 200
        assert not hasattr(main.app.state, "research_task_service")
        assert not hasattr(main.app.state, "research_task_config")
        assert not any(path.startswith("/api/research-tasks") for path in main.app.openapi()["paths"])
    with research.db.session() as session:
        assert session.scalar(select(func.count()).select_from(ResearchTaskRun)) == 0


def test_confidence_level_is_not_promoted_to_confirmed():
    task = ResearchTaskSnapshot(record_id="recTask123", app_name="Example", package_name="com.example.app", analysis_scopes=["Deeplink分析", "友商接入情况"])
    data = output(); data["competitor_intel"]["entries"][0]["confidence"] = "high"
    with pytest.raises(ValueError):
        parse_agent_result(json.dumps(data), task)


@pytest.mark.parametrize("actual", [
    ["recTask123"], {"link_record_ids": ["recTask123"]},
    {"record_ids": ["recTask123"]},
    [{"record_ids": ["recTask123"], "text": "task", "type": "text"}],
    [{"link_record_ids": ["recTask123"], "text": "task"}],
])
def test_relation_readback_shapes(actual):
    ResearchResultService._verify_fields({"所属任务": actual}, {"所属任务": ["recTask123"]})
    ResearchResultService._verify_fields({"备注": [{"text": "a"}, {"text": "b"}]}, {"备注": "ab"})


@pytest.mark.parametrize("actual", [
    {"link_record_ids": ["recWrong"]}, [{"text": "recTask123"}],
    {"record_ids": "recTask123"}, None,
    {"record_ids": ["recTask123"], "link_record_ids": ["recWrong"]},
])
def test_relation_readback_rejects_wrong_or_missing_ids(actual):
    with pytest.raises(ValueError):
        ResearchResultService._verify_fields({"所属任务": actual}, {"所属任务": ["recTask123"]})


@pytest.mark.anyio
@pytest.mark.parametrize("shape", ["link_record_ids", "objects"])
async def test_realistic_readback_with_history_and_timeout(research, shape):
    table = research.feishu.tables[research.config.deeplink_table_id]
    for index in range(1000):
        table[f"recHistory{index}"] = {"record_id": f"recHistory{index}", "fields": {"备注": "old run"}}
    research.feishu.relation_shape = shape
    research.feishu.timeout_after_create = True
    started = await research.tasks.submit("recTask123")
    instance, calls = worker(research)
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == "completed"
    assert research.feishu.creates == 2 and len(calls) == 1
    assert len(research.feishu.searches) == 3
    assert all(field == "备注" and started.run_id in marker and limit == 2
               for _, field, marker, limit in research.feishu.searches)


@pytest.mark.anyio
async def test_saved_record_retry_uses_real_relation_ids(research):
    research.feishu.relation_shape = "wrong"
    started = await research.tasks.submit("recTask123")
    instance, calls = worker(research)
    await instance.process_once()
    run = research.tasks.get_run(started.run_id)
    assert run.status == "failed" and len(run.writeback_progress["records"]) == 1
    search_count = len(research.feishu.searches)
    research.feishu.relation_shape = "objects"
    await research.tasks.submit("recTask123")
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == "completed"
    assert research.feishu.creates == 2 and len(calls) == 1
    assert len(research.feishu.searches) == search_count + 1


@pytest.mark.anyio
async def test_sdk_filtered_search_pagination_and_limit(monkeypatch):
    client = object.__new__(FeishuClient)
    requests = []
    async def resolve(url):
        return {"app_token": "baseToken"}
    async def call(method, request):
        assert method == "asearch"
        requests.append(request)
        index = len(requests)
        ids = ["recOne"] if index == 1 else ["recOne", "recTwo"]
        return SimpleNamespace(data=SimpleNamespace(
            items=[SimpleNamespace(record_id=rid, fields={"备注": "marker"}) for rid in ids],
            has_more=True, page_token=f"page{index}",
        ))
    monkeypatch.setattr(client, "_resolve_bitable", resolve)
    monkeypatch.setattr(client, "_call_bitable_record_api", call)
    result = await client.search_bitable_records("wiki", table_id="tblTest", field_name="备注", contains="marker")
    assert [r["record_id"] for r in result] == ["recOne", "recTwo"]
    assert len(requests) == 2 and requests[1].page_token == "page1"
    body = requests[0].request_body
    assert body.field_names == ["备注"] and requests[0].page_size == 2
    condition = body.filter.conditions[0]
    assert (condition.field_name, condition.operator, condition.value) == ("备注", "contains", ["marker"])


@pytest.mark.anyio
@pytest.mark.parametrize("token", [None, "same"])
async def test_sdk_filtered_search_rejects_broken_cursor(monkeypatch, token):
    client = object.__new__(FeishuClient)
    async def resolve(url):
        return {"app_token": "baseToken"}
    async def call(method, request):
        return SimpleNamespace(data=SimpleNamespace(items=[], has_more=True, page_token=token))
    monkeypatch.setattr(client, "_resolve_bitable", resolve)
    monkeypatch.setattr(client, "_call_bitable_record_api", call)
    with pytest.raises(FeishuClientError, match="分页游标"):
        await client.search_bitable_records("wiki", table_id="tblTest", field_name="备注", contains="marker")


@pytest.mark.anyio
async def test_duplicate_marker_stops_creation(research):
    started = await research.tasks.submit("recTask123")
    task = ResearchTaskSnapshot.model_validate(research.tasks.get_run(started.run_id).input_snapshot)
    result = ResearchTaskResult.model_validate(output())
    table_id, key, fields = research.results._rows(started.run_id, task, result)[0]
    for rid in ("recDuplicateOne", "recDuplicateTwo"):
        research.feishu.tables[table_id][rid] = {"record_id": rid, "fields": deepcopy(fields)}
    instance, _ = worker(research)
    await instance.process_once()
    assert research.tasks.get_run(started.run_id).status == "failed"
    assert research.feishu.creates == 0


def test_relation_compares_all_ids_independent_of_order():
    ResearchResultService._verify_fields(
        {"所属任务": [{"record_ids": ["recTwo"], "text": "two"},
                     {"record_ids": ["recOne"], "text": "one"}]},
        {"所属任务": ["recOne", "recTwo"]},
    )
    with pytest.raises(ValueError):
        ResearchResultService._verify_fields(
            {"所属任务": {"link_record_ids": ["recOne", "recTwo"]}},
            {"所属任务": ["recOne"]},
        )



def pending_notices(research):
    with research.db.session() as session:
        return list(session.scalars(select(ResearchTaskNotice)))


def record_event(research, **overrides):
    event = {"file_token": "baseToken", "table_id": research.config.task_table_id,
             "action_list": [{"action": "record_edited", "record_id": "recTask123"}]}
    event.update(overrides)
    return P2DriveFileBitableRecordChangedV1({"event": event})


@pytest.mark.anyio
async def test_event_intake_enqueue_and_no_writeback_loop(research):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    listener = FeishuTaskEvents(research.config, FeishuSettings(_env_file=None), "baseToken", intake,
                                client_factory=lambda *args, **kwargs: None)
    listener.on_event(record_event(research))
    await intake.process_pending()
    assert not pending_notices(research)
    with research.db.session() as session:
        assert session.scalar(select(func.count()).select_from(ResearchTaskRun)) == 0
    research.feishu.input["提交状态"] = "待提交"
    listener.on_event(record_event(research))
    listener.on_event(record_event(research))
    assert len(pending_notices(research)) == 1
    await intake.process_pending()
    assert research.feishu.input["提交状态"] == "已受理"
    assert not pending_notices(research)
    listener.on_event(record_event(research))
    await intake.process_pending()
    with research.db.session() as session:
        assert session.scalar(select(func.count()).select_from(ResearchTaskRun)) == 1
    listener.close()
    listener.on_event(record_event(research))
    assert not pending_notices(research)


@pytest.mark.parametrize("overrides", [
    {"file_token": "otherBase"}, {"table_id": "tblResults"},
    {"action_list": [{"action": "record_deleted", "record_id": "recTask123"}]},
])
def test_event_intake_filters_unrelated_events(research, overrides):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    listener = FeishuTaskEvents(research.config, FeishuSettings(_env_file=None), "baseToken", intake,
                                client_factory=lambda *args, **kwargs: None)
    listener.on_event(record_event(research, **overrides))
    assert not pending_notices(research)


@pytest.mark.anyio
async def test_intake_restart_recovers_persisted_notice(research):
    research.feishu.input["提交状态"] = "待提交"
    ResearchTaskIntake(research.tasks, research.feishu, research.config).notify(["recTask123"])
    recovered = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    await recovered.process_pending()
    assert research.feishu.input["提交状态"] == "已受理"
    assert not pending_notices(research)


@pytest.mark.anyio
async def test_intake_reconcile_only_pending_records(research):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    await intake.reconcile()
    assert not pending_notices(research)
    research.feishu.input["提交状态"] = "待提交"
    await intake.reconcile()
    assert len(pending_notices(research)) == 1
    await intake.process_pending()
    assert research.feishu.input["提交状态"] == "已受理"
    await intake.reconcile()
    assert not pending_notices(research)


@pytest.mark.anyio
async def test_intake_ack_retry_does_not_resubmit_failed_run(research, monkeypatch):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    research.feishu.input["提交状态"] = "待提交"
    original_update = research.feishu.update_bitable_record
    async def failed_update(*args, **kwargs):
        raise FeishuClientError(FeishuErrorCode.TIMEOUT, "timeout", retryable=True)
    monkeypatch.setattr(research.feishu, "update_bitable_record", failed_update)
    intake.notify(["recTask123"])
    await intake.process_pending()
    notice = pending_notices(research)[0]
    assert notice.run_id
    with research.db.session() as session:
        session.get(ResearchTaskRun, notice.run_id).status = "failed"
    async def forbidden_submit(*args):
        raise AssertionError("已受理运行不能再次提交")
    monkeypatch.setattr(research.tasks, "submit", forbidden_submit)
    monkeypatch.setattr(research.feishu, "update_bitable_record", original_update)
    await intake.process_pending()
    assert research.feishu.input["提交状态"] == "已受理"
    assert not pending_notices(research)


@pytest.mark.anyio
async def test_intake_invalid_input_and_deleted_record(research):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    research.feishu.input["提交状态"] = "待提交"
    research.feishu.input["包名"] = ""
    intake.notify(["recTask123", "recDeleted"])
    await intake.process_pending()
    assert research.feishu.input["提交状态"] == "提交失败"
    assert not pending_notices(research)
    with research.db.session() as session:
        assert session.scalar(select(func.count()).select_from(ResearchTaskRun)) == 0


@pytest.mark.anyio
async def test_notice_during_ack_is_rechecked(research, monkeypatch):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    research.feishu.input["提交状态"] = "待提交"
    original_update = research.feishu.update_bitable_record
    async def notify_during_update(*args, **kwargs):
        result = await original_update(*args, **kwargs)
        intake.notify(["recTask123"])
        return result
    monkeypatch.setattr(research.feishu, "update_bitable_record", notify_during_update)
    intake.notify(["recTask123"])
    await intake.process_pending()
    assert len(pending_notices(research)) == 1
    await intake.process_pending()
    assert not pending_notices(research)


@pytest.mark.anyio
async def test_sdk_base_subscription_request(monkeypatch):
    client = object.__new__(FeishuClient)
    requests = []
    async def subscribe(request):
        requests.append(request)
        return SimpleNamespace(success=lambda: True)
    client._client = SimpleNamespace(drive=SimpleNamespace(v1=SimpleNamespace(
        file=SimpleNamespace(asubscribe=subscribe))))
    await client.subscribe_bitable_events("baseToken")
    assert requests[0].file_token == "baseToken" and requests[0].file_type == "bitable"


@pytest.mark.anyio
async def test_official_sdk_start_runs_alongside_worker_loop(monkeypatch, research):
    import importlib
    import lark_oapi as lark
    sdk = importlib.import_module("lark_oapi.ws.client")
    connected = []
    async def connect(client):
        connected.append(True)
    async def ping(client):
        pass
    async def select():
        pass
    monkeypatch.setattr(sdk.Client, "_connect", connect)
    monkeypatch.setattr(sdk.Client, "_ping_loop", ping)
    monkeypatch.setattr(sdk, "_select", select)
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    listener = FeishuTaskEvents(research.config, FeishuSettings(_env_file=None), "baseToken", intake)
    listener.start()
    await asyncio.to_thread(listener.thread.join, 3)
    assert not listener.thread.is_alive() and connected == [True]
    listener.close()


@pytest.mark.anyio
async def test_intake_accepts_new_task_while_agent_is_running(research):
    import threading
    first = await research.tasks.submit("recTask123")
    instance, calls = worker(research)
    original_executor = instance.executor
    started = threading.Event()
    release = threading.Event()
    def blocking_executor(**kwargs):
        started.set()
        assert release.wait(5)
        return original_executor(**kwargs)
    instance.executor = blocking_executor
    processing = asyncio.create_task(instance.process_once())
    try:
        assert await asyncio.to_thread(started.wait, 3)
        fields = deepcopy(research.feishu.input)
        fields["提交状态"] = "待提交"
        research.feishu.tables[research.config.task_table_id]["recSecond"] = {
            "record_id": "recSecond", "fields": fields,
        }
        intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
        intake.notify(["recSecond"])
        await intake.process_pending()
        assert fields["提交状态"] == "已受理"
        with research.db.session() as session:
            second = session.scalar(select(ResearchTaskRun).where(ResearchTaskRun.record_id == "recSecond"))
            assert second.status == "queued"
        assert research.tasks.get_run(first.run_id).status == "running"
    finally:
        release.set()
        await processing


@pytest.mark.anyio
async def test_notice_binding_commits_atomically_with_submission(research):
    intake = ResearchTaskIntake(research.tasks, research.feishu, research.config)
    intake.notify(["recTask123"])
    response = await research.tasks.submit("recTask123", bind_notice=True)
    assert pending_notices(research)[0].run_id == response.run_id
    with research.db.session() as session:
        session.get(ResearchTaskRun, response.run_id).status = "failed"
    # 模拟入队后、远端确认前退出；再次受理必须返回同一运行，不能恢复/新建。
    repeated = await research.tasks.submit("recTask123", bind_notice=True)
    assert repeated.run_id == response.run_id and repeated.status == "failed"
