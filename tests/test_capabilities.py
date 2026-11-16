import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.applications.linklens.api.dependencies import get_auth_service, get_capability_service
from app.applications.linklens.api.router import api_router
from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient, FeishuClientError
from app.applications.linklens.schemas.feishu import FeishuErrorCode
from app.applications.linklens.services import capability_service as service_module
from app.applications.linklens.services.capability_service import CapabilityService


def record(name="灵动岛", **fields):
    return {
        "record_id": "rec_demo",
        "fields": {"能力名称": [{"type": "text", "text": name}], **fields},
        "last_modified_time": 1_790_310_753_000,
    }


def service(records, *, ttl=60):
    client = SimpleNamespace(list_bitable_records=AsyncMock(return_value=records))
    settings = FeishuSettings(_env_file=None, capability_cache_ttl_seconds=ttl)
    return CapabilityService(settings, client=client), client


@pytest.mark.anyio
async def test_real_field_shapes_and_empty_rows():
    instance, _ = service([
        record(**{
            "别名": [{"type": "text", "text": "AI sug"}],
            "简要": [{"text": "第一行\n"}, {"text": "第二行"}],
            "领域": "原子化", "状态": "已开放", "适用场景": "所有",
            "开放时间": "16.1",
            "领域负责人": [{"name": "负责人", "email": "private@example.com", "id": "ou_private"}],
            "文档链接": [{"type": "mention", "text": "文档", "link": "https://example.com/wiki/doc"}],
        }),
        {"record_id": "rec_empty", "fields": {}},
    ])
    result = await instance.list_capabilities()
    assert result.total == 1
    item = result.items[0]
    assert item.name == "灵动岛"
    assert item.alias == "AI sug"
    assert item.description == "第一行\n第二行"
    assert item.status == "已开放"
    assert item.opening_time == "16.1"
    assert item.owners == ["负责人"]
    assert item.document_url == "https://example.com/wiki/doc"
    assert int(item.updated_at.timestamp() * 1000) == 1_790_310_753_000
    assert "private@example.com" not in result.model_dump_json()
    assert "ou_private" not in result.model_dump_json()


@pytest.mark.anyio
async def test_missing_optional_fields_unknown_status_and_unsafe_link():
    instance, _ = service([record(**{"状态": "试点中", "文档链接": "javascript:alert(1)"})])
    item = (await instance.list_capabilities()).items[0]
    assert item.status == "试点中"
    assert item.domain == "未分类"
    assert item.owners == []
    assert item.document_url is None
    assert item.opening_time is None


@pytest.mark.anyio
async def test_cache_expiry_and_refresh(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(service_module, "monotonic", lambda: clock[0])
    instance, client = service([record()])
    first = await instance.list_capabilities()
    first.items.clear()  # 调用方修改返回结果不会破坏缓存。
    assert (await instance.list_capabilities()).total == 1
    assert len((await instance.list_capabilities()).items) == 1
    assert client.list_bitable_records.await_count == 1
    await instance.list_capabilities(refresh=True)
    assert client.list_bitable_records.await_count == 2
    clock[0] += 61
    await instance.list_capabilities()
    assert client.list_bitable_records.await_count == 3


@pytest.mark.anyio
async def test_zero_ttl_disables_cache():
    instance, client = service([record()], ttl=0)
    await instance.list_capabilities()
    await instance.list_capabilities()
    assert client.list_bitable_records.await_count == 2


@pytest.mark.anyio
async def test_concurrent_refreshes_share_fetch():
    instance, client = service([record()])
    started, release = asyncio.Event(), asyncio.Event()

    async def fetch(*args, **kwargs):
        started.set()
        await release.wait()
        return [record()]

    client.list_bitable_records.side_effect = fetch
    first = asyncio.create_task(instance.list_capabilities(refresh=True))
    await started.wait()
    second = asyncio.create_task(instance.list_capabilities(refresh=True))
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(first, second)
    assert [item.total for item in results] == [1, 1]
    assert client.list_bitable_records.await_count == 1


@pytest.mark.anyio
async def test_failed_refresh_is_not_reported_as_success():
    instance, client = service([record()])
    previous = await instance.list_capabilities()
    client.list_bitable_records.side_effect = FeishuClientError(
        FeishuErrorCode.PERMISSION_DENIED, "private upstream response"
    )
    with pytest.raises(FeishuClientError):
        await instance.list_capabilities(refresh=True)
    assert (await instance.list_capabilities()).synced_at == previous.synced_at


@pytest.mark.anyio
async def test_unconfigured_service_does_not_call_feishu():
    instance = CapabilityService(FeishuSettings(_env_file=None, app_id="", app_secret=""))
    with pytest.raises(FeishuClientError) as exc:
        await instance.list_capabilities()
    assert exc.value.code == FeishuErrorCode.NOT_CONFIGURED


@pytest.mark.anyio
async def test_api_authentication_refresh_and_error_message():
    app = FastAPI()
    app.include_router(api_router)
    instance, client = service([record()])
    app.dependency_overrides[get_auth_service] = lambda: SimpleNamespace(
        authenticate=lambda token: SimpleNamespace(id="user_test") if token == "valid" else None
    )
    app.dependency_overrides[get_capability_service] = lambda: instance
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.get("/api/capabilities")).status_code == 401
        assert (await http.get("/api/capabilities", headers={"Cookie": "linklens_session=invalid"})).status_code == 401
        client.list_bitable_records.assert_not_awaited()
        headers = {"Cookie": "linklens_session=valid"}
        result = await http.get("/api/capabilities", headers=headers)
        assert result.status_code == 200
        assert result.json()["total"] == 1
        await http.get("/api/capabilities", headers=headers)
        assert client.list_bitable_records.await_count == 1
        assert (await http.get("/api/capabilities?refresh=true", headers=headers)).status_code == 200
        assert client.list_bitable_records.await_count == 2
        client.list_bitable_records.side_effect = FeishuClientError(
            FeishuErrorCode.TIMEOUT, "private upstream response"
        )
        failed = await http.get("/api/capabilities?refresh=true", headers=headers)
        assert failed.status_code == 504
        assert "private upstream response" not in failed.text


def bitable_client(pages):
    instance = FeishuClient.__new__(FeishuClient)
    instance._get_wiki_node = AsyncMock(return_value={"obj_type": "bitable", "obj_token": "base_test"})
    fetch = AsyncMock(side_effect=pages)
    instance._client = SimpleNamespace(bitable=SimpleNamespace(v1=SimpleNamespace(
        app_table_record=SimpleNamespace(alist=fetch)
    )))
    return instance, fetch


def page(*, items=(), has_more=False, page_token=None, code=0):
    return SimpleNamespace(success=lambda: code == 0, code=code, msg="test response", error=None,
        data=SimpleNamespace(items=items, has_more=has_more, page_token=page_token))


@pytest.mark.anyio
async def test_bitable_follows_empty_page_and_preserves_rich_text():
    fields = {"文档链接": [{"link": "https://example.com/doc", "type": "mention"}]}
    row = SimpleNamespace(record_id="rec_test", fields=fields, last_modified_time=123, created_time=100)
    instance, fetch = bitable_client([
        page(has_more=True, page_token="next"), page(items=[row]),
    ])
    result = await instance.list_bitable_records("EM1MwHDPMiHB98kSSN3c660JnZb", table_id="tbl_test")
    assert result == [{"record_id": "rec_test", "fields": fields, "last_modified_time": 123, "created_time": 100}]
    first, second = [call.args[0] for call in fetch.call_args_list]
    assert first.text_field_as_array is True and first.automatic_fields is True
    assert second.page_token == "next"


@pytest.mark.anyio
@pytest.mark.parametrize("pages,expected", [
    ([page(has_more=True)], FeishuErrorCode.SERVICE_UNAVAILABLE),
    ([page(has_more=True, page_token="same"), page(has_more=True, page_token="same")], FeishuErrorCode.SERVICE_UNAVAILABLE),
    ([page(has_more=True, page_token="next"), page(code=99991672)], FeishuErrorCode.PERMISSION_DENIED),
    ([TimeoutError("timeout")], FeishuErrorCode.TIMEOUT),
])
async def test_bitable_incomplete_reads_raise(pages, expected):
    instance, _ = bitable_client(pages)
    with pytest.raises(FeishuClientError) as exc:
        await instance.list_bitable_records("EM1MwHDPMiHB98kSSN3c660JnZb", table_id="tbl_test")
    assert exc.value.code == expected


@pytest.mark.anyio
async def test_fetch_bitable_records_requires_table_id_and_sanitizes():
    fields = {
        "能力名称": "灵动岛",
        "领域负责人": [
            {"name": "张三", "email": "a@b.com", "open_id": "ou_x"}
        ],
    }
    row = SimpleNamespace(record_id="rec_1", fields=fields, last_modified_time=1)
    instance, _ = bitable_client([page(items=[row])])

    missing = await instance.fetch_bitable_records(
        "https://transsioner.feishu.cn/wiki/EM1MwHDPMiHB98kSSN3c660JnZb"
    )
    assert missing.status == "error"
    assert missing.error is not None
    assert missing.error.code == FeishuErrorCode.INVALID_ARGUMENT

    result = await instance.fetch_bitable_records(
        "https://transsioner.feishu.cn/base/basDemo?table=tbl_test"
    )
    assert result.status == "success"
    assert result.table_id == "tbl_test"
    assert result.records[0].fields["领域负责人"] == [{"name": "张三"}]
