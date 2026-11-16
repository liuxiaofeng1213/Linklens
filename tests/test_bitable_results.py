import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.applications.linklens.api.dependencies import get_auth_service, get_deeplink_service, get_competitor_intel_service
from app.applications.linklens.api.router import api_router
from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.integrations.feishu_client import FeishuClientError
from app.applications.linklens.schemas.feishu import FeishuErrorCode
from app.applications.linklens.services import bitable_result_service as module
from app.applications.linklens.services.bitable_result_service import BitableResultService


def row(record_id="rec1", **fields):
    return {
        "record_id": record_id,
        "fields": {"APP名": [{"text": "演示 App"}], "包名": "com.example.app", "Scheme": "demo", **fields},
        "created_time": 1_790_310_750_000,
        "last_modified_time": 1_790_310_753_000,
    }


def service(rows, kind="deeplink", ttl=10):
    client = SimpleNamespace(list_bitable_records=AsyncMock(return_value=rows))
    config = ResearchTaskSettings(_env_file=None)
    settings = FeishuSettings(_env_file=None, result_cache_ttl_seconds=ttl)
    return BitableResultService(kind, settings, config, client=client), client


@pytest.mark.anyio
async def test_live_shapes_preserve_unknowns_and_task_ids():
    instance, _ = service([row(**{
        "deeplink": "demo:manually-edited",
        "是否导出": "未知", "是否启用": "否", "证据类型": "Manifest声明",
        "参数明细": [{"text": '[{"name":"id","required":null,"meaning":"编号","evidence":"源码:12"}]'}],
        "Intent匹配条件": '[{"actions":["VIEW"]}]',
        "所属任务": [{"text": "研究任务", "record_ids": ["recTask"], "table_id": "tblTask"}],
        "备注": "原始备注\n[LinkLens执行:abc;条目:123]",
    })])
    response = await instance.list()
    item = response.items[0]
    assert item.id == "rec1" and item.app_label == "演示 App"
    assert item.uri == "demo:manually-edited"
    assert item.exported is None and item.enabled is False
    assert item.confidence is None and item.analysis_depth is None
    assert item.inferred_destination is None  # 读取时不擅自生成或改写表内结论。
    assert item.source_type == "static_manifest"
    assert item.params[0]["evidence"] == "源码:12"
    assert item.intent_conditions == [{"actions": ["VIEW"]}]
    assert item.task_records[0].id == "recTask"
    assert "record=recTask" in item.task_records[0].url
    assert "record=rec1" in item.record_url
    assert item.created_at.timestamp() == 1_790_310_750
    assert response.synced_at == response.overview.synced_at
    assert item.note.endswith("[LinkLens执行:abc;条目:123]")


@pytest.mark.anyio
async def test_filters_facets_counts_and_pagination_use_all_records():
    records = [row(f"rec{i}", **{"Scheme": f"s{i}"}) for i in range(205)]
    records.append({"record_id": "recEmpty", "fields": {}})
    instance, _ = service(records)
    page = await instance.list(page=2, page_size=200)
    assert page.total == 205 and len(page.items) == 5
    assert len(page.overview.schemes) == 205
    assert page.overview.apps[0].deeplink_count == 205
    filtered = await instance.list(scheme="s0", keyword="EXAMPLE")
    assert filtered.total == 1
    assert filtered.overview.total_deeplinks == 205
    assert (await instance.list(package_name="other.app")).total == 0


@pytest.mark.anyio
async def test_duplicate_business_keys_are_distinct_feishu_records():
    instance, _ = service([row("rec1"), row("rec2")])
    result = await instance.list()
    assert result.total == 2
    assert {item.id for item in result.items} == {"rec1", "rec2"}


@pytest.mark.anyio
async def test_competitor_mapping_filters_safe_links_and_full_facets():
    instance, _ = service([
        row("rec1", **{"友商/OEM": "OEM A", "合作能力": "搜索", "合作状态": "已接入", "证据类型": "代码线索", "结论可信性": "推测", "来源链接": {"link": "https://example.com/source"}}),
        row("rec2", **{"友商/OEM": "OEM B", "合作能力": "通知", "来源链接": {"link": "javascript:alert(1)"}}),
    ], "competitor")
    result = await instance.list(vendor="OEM A", capability="搜索")
    assert result.total == 1
    assert result.overview.total_intel == 2 and result.overview.total_vendors == 2
    assert result.overview.vendors == ["OEM A", "OEM B"]
    item = result.items[0]
    assert item.status == "integrated" and item.confidence == "inferred"
    assert item.source_url == "https://example.com/source"
    unsafe = (await instance.list(vendor="OEM B")).items[0]
    assert unsafe.source_url is None and unsafe.source_type is None


@pytest.mark.anyio
async def test_cache_refresh_edits_deletes_and_mutation_isolation(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    instance, client = service([row()])
    result = await instance.list()
    result.items[0].scheme = "corrupted"
    assert (await instance.list()).items[0].scheme == "demo"
    await instance.list_apps()
    assert client.list_bitable_records.await_count == 1
    client.list_bitable_records.return_value = [row(**{"Scheme": "edited"}), row("rec2")]
    assert (await instance.list(refresh=True)).total == 2
    client.list_bitable_records.return_value = []
    now[0] += 11
    assert (await instance.list()).total == 0
    assert (await instance.list_apps()).total_deeplinks == 0


@pytest.mark.anyio
async def test_concurrent_refreshes_share_a_complete_snapshot():
    instance, client = service([row()])
    await instance.list()
    started, release = asyncio.Event(), asyncio.Event()

    async def fetch(*args, **kwargs):
        started.set()
        await release.wait()
        return [row("recNew")]

    client.list_bitable_records.side_effect = fetch
    first = asyncio.create_task(instance.list(refresh=True))
    await started.wait()
    second = asyncio.create_task(instance.list_apps(refresh=True))
    await asyncio.sleep(0)
    release.set()
    result, overview = await asyncio.gather(first, second)
    assert result.synced_at == overview.synced_at
    assert client.list_bitable_records.await_count == 2


@pytest.mark.anyio
async def test_failed_refresh_never_masquerades_as_success():
    instance, client = service([row()])
    await instance.list()
    client.list_bitable_records.side_effect = FeishuClientError(FeishuErrorCode.PERMISSION_DENIED, "upstream private details")
    with pytest.raises(FeishuClientError):
        await instance.list(refresh=True)
    with pytest.raises(FeishuClientError):
        await instance.list()


@pytest.mark.anyio
@pytest.mark.parametrize("fields", [{"参数明细": "not json"}, {"Intent匹配条件": "{}"}, {"是否导出": "maybe"}, {"参数明细": '[{"meaning":"missing name"}]'}])
async def test_malformed_rows_report_error_instead_of_silent_loss(fields):
    instance, _ = service([row(), row("recBad", **fields)])
    with pytest.raises(FeishuClientError, match="recBad"):
        await instance.list()


@pytest.mark.anyio
async def test_unknown_timestamps_stay_unknown():
    record = row()
    record.pop("created_time")
    record["last_modified_time"] = None
    instance, _ = service([record])
    item = (await instance.list()).items[0]
    assert item.created_at is None and item.updated_at is None


@pytest.mark.anyio
async def test_api_auth_refresh_and_sanitized_errors():
    app = FastAPI()
    app.include_router(api_router)
    instance, client = service([row()])
    competitor, _ = service([row(**{"友商/OEM": "OEM", "合作能力": "搜索"})], "competitor")
    app.dependency_overrides[get_auth_service] = lambda: SimpleNamespace(authenticate=lambda token: SimpleNamespace(id="user") if token == "valid" else None)
    app.dependency_overrides[get_deeplink_service] = lambda: instance
    app.dependency_overrides[get_competitor_intel_service] = lambda: competitor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        for path in ("/api/deeplinks", "/api/deeplinks/apps", "/api/competitor-intel", "/api/competitor-intel/apps"):
            assert (await http.get(path)).status_code == 401
            response = await http.get(path, headers={"Cookie": "linklens_session=valid"})
            assert response.status_code == 200
            assert response.json()["source_url"]
        before = client.list_bitable_records.await_count
        response = await http.get("/api/deeplinks?refresh=true", headers={"Cookie": "linklens_session=valid"})
        assert response.json()["items"][0]["id"] == "rec1"
        assert client.list_bitable_records.await_count == before + 1
        client.list_bitable_records.side_effect = FeishuClientError(FeishuErrorCode.PERMISSION_DENIED, "private details")
        response = await http.get("/api/deeplinks?refresh=true", headers={"Cookie": "linklens_session=valid"})
        assert response.status_code == 502
        assert "private details" not in response.text
