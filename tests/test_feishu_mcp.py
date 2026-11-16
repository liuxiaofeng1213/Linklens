"""飞书客户端与 MCP 工具的单元测试（不打真实网络）。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp import Client

from lark_oapi.api.docx.v1.model.block import Block
from lark_oapi.api.docx.v1.model.table import Table
from lark_oapi.api.docx.v1.model.table_merge_info import TableMergeInfo
from lark_oapi.api.docx.v1.model.table_property import TableProperty

from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.integrations.apk_platform_client import APKPlatformClient
from app.applications.linklens.integrations.feishu_client import (
    FeishuClient,
    FeishuClientError,
    _block_for_creation,
    _prepare_converted_blocks,
    _sanitize_bitable_value,
    _slides_xml_to_text,
    extract_bitable_table_id,
    extract_feishu_token,
)
from app.applications.linklens.schemas.feishu import (
    FeishuBitableRecord,
    FeishuBitableRecordsResult,
    FeishuBitableTable,
    FeishuBitableTablesResult,
    FeishuCreateDocResult,
    FeishuDocContentResult,
    FeishuErrorCode,
    FeishuSearchHit,
    FeishuSearchResult,
    FeishuSlidesContentResult,
    FeishuWikiChildrenResult,
    FeishuWikiNode,
)
from app.applications.linklens.tools import mcp_server


pytestmark = pytest.mark.anyio


def test_extract_token_from_url_and_bare():
    assert (
        extract_feishu_token(
            "https://transsioner.feishu.cn/wiki/BLCfwrLvjiDLqqkWwd9ccvthn1e"
        )
        == "BLCfwrLvjiDLqqkWwd9ccvthn1e"
    )
    assert (
        extract_feishu_token(
            "https://transsioner.feishu.cn/docx/Hh7GdjLMIojcuZxmEfucISM3nce#frag"
        )
        == "Hh7GdjLMIojcuZxmEfucISM3nce"
    )
    assert extract_feishu_token("BLCfwrLvjiDLqqkWwd9ccvthn1e") == (
        "BLCfwrLvjiDLqqkWwd9ccvthn1e"
    )
    with pytest.raises(FeishuClientError) as exc:
        extract_feishu_token("not a token")
    assert exc.value.code == FeishuErrorCode.INVALID_ARGUMENT


@pytest.fixture
def feishu_settings():
    return FeishuSettings(
        app_id="cli_test",
        app_secret="secret_test",
        base_url="https://open.feishu.cn",
    )


@pytest.fixture
def service(config, repository, monkeypatch, feishu_settings):
    instances = []

    class TestPlatformClient(APKPlatformClient):
        def __init__(self, settings):
            http = httpx.AsyncClient(
                transport=httpx.MockTransport(repository.handle)
            )
            super().__init__(settings, http=http)
            self._owns_http = True
            instances.append(self)

    class FakeFeishu:
        async def search_docs(self, query, **kwargs):
            return FeishuSearchResult(
                status="success",
                query=query,
                total=1,
                hits=[
                    FeishuSearchHit(
                        title="省流SDK接入",
                        token="tok_demo",
                        url="https://transsioner.feishu.cn/wiki/tok_demo",
                        entity_type="WIKI",
                        doc_type="DOCX",
                    )
                ],
            )

        async def list_wiki_children(self, node_token_or_url, **kwargs):
            return FeishuWikiChildrenResult(
                status="success",
                parent_title="07_三方应用集成开发部",
                parent_node_token="root",
                children=[
                    FeishuWikiNode(
                        title="01_部门公共",
                        node_token="n1",
                        obj_type="docx",
                        has_child=True,
                    )
                ],
            )

        async def fetch_doc(self, token_or_url, **kwargs):
            return FeishuDocContentResult(
                status="success",
                title="省流SDK接入",
                content="正文示例",
                obj_type="docx",
                truncated=False,
            )

        async def fetch_slides(self, token_or_url, **kwargs):
            return FeishuSlidesContentResult(
                status="success",
                title="示例幻灯片",
                url="https://transsioner.feishu.cn/slides/G5S1sxIAvlLne5d7QZBcbWM5nnf",
                presentation_id="G5S1sxIAvlLne5d7QZBcbWM5nnf",
                revision_id=1,
                slide_count=1,
                content="## 第 1 页\n标题",
                truncated=False,
            )

        async def list_bitable_tables(self, token_or_url):
            return FeishuBitableTablesResult(
                status="success",
                title="能力总表",
                url="https://transsioner.feishu.cn/wiki/EM1MwHDPMiHB98kSSN3c660JnZb",
                app_token="base_demo",
                tables=[
                    FeishuBitableTable(
                        table_id="tblQX76mL5zTAOnx",
                        name="能力索引表",
                    )
                ],
            )

        async def fetch_bitable_records(
            self, token_or_url, *, table_id=None, max_records=None
        ):
            return FeishuBitableRecordsResult(
                status="success",
                title="能力总表",
                url="https://transsioner.feishu.cn/wiki/EM1MwHDPMiHB98kSSN3c660JnZb",
                app_token="base_demo",
                table_id=table_id or "tblQX76mL5zTAOnx",
                total=1,
                truncated=False,
                records=[
                    FeishuBitableRecord(
                        record_id="rec_1",
                        fields={"能力名称": "灵动岛", "状态": "已开放"},
                    )
                ],
            )

        async def create_wiki_doc_from_text(
            self, *, parent_node_token, title, content
        ):
            assert parent_node_token
            assert content.strip()
            return {
                "title": title,
                "url": "https://transsioner.feishu.cn/wiki/new_doc",
                "node_token": "new_doc",
                "document_id": "doc_xyz",
            }

    monkeypatch.setattr(
        mcp_server,
        "FeishuClient",
        lambda settings: FakeFeishu(),
    )
    return (
        mcp_server.create_server(config, feishu_settings),
        instances,
    )


async def test_feishu_tools_registered_and_callable(service):
    server, _ = service
    async with Client(server, raise_exceptions=True) as client:
        listing = await client.list_tools()
        names = {tool.name for tool in listing.tools}
        assert {
            "download_apk",
            "search_feishu_docs",
            "list_feishu_wiki_children",
            "fetch_feishu_doc",
            "fetch_feishu_slides",
            "list_feishu_bitable_tables",
            "list_feishu_bitable_records",
            "create_feishu_cooperation_report",
        } <= names

        search = await client.call_tool(
            "search_feishu_docs",
            {"query": "省流SDK接入"},
        )
        search_result = FeishuSearchResult.model_validate(
            search.structured_content
        )
        assert search_result.status == "success"
        assert search_result.hits[0].title == "省流SDK接入"

        listing_result = await client.call_tool(
            "list_feishu_wiki_children",
            {"node_token_or_url": "Febvwi1Zyiq1lakN0IUc0voonmO"},
        )
        children = FeishuWikiChildrenResult.model_validate(
            listing_result.structured_content
        )
        assert children.children[0].title == "01_部门公共"

        fetched = await client.call_tool(
            "fetch_feishu_doc",
            {"token_or_url": "https://transsioner.feishu.cn/wiki/tok_demo"},
        )
        doc = FeishuDocContentResult.model_validate(
            fetched.structured_content
        )
        assert doc.content == "正文示例"

        slides = await client.call_tool(
            "fetch_feishu_slides",
            {
                "token_or_url": (
                    "https://transsioner.feishu.cn/slides/"
                    "G5S1sxIAvlLne5d7QZBcbWM5nnf"
                )
            },
        )
        slides_result = FeishuSlidesContentResult.model_validate(
            slides.structured_content
        )
        assert slides_result.status == "success"
        assert slides_result.presentation_id == "G5S1sxIAvlLne5d7QZBcbWM5nnf"
        assert "第 1 页" in (slides_result.content or "")

        tables = await client.call_tool(
            "list_feishu_bitable_tables",
            {
                "token_or_url": (
                    "https://transsioner.feishu.cn/wiki/"
                    "EM1MwHDPMiHB98kSSN3c660JnZb"
                )
            },
        )
        tables_result = FeishuBitableTablesResult.model_validate(
            tables.structured_content
        )
        assert tables_result.status == "success"
        assert tables_result.tables[0].table_id == "tblQX76mL5zTAOnx"

        records = await client.call_tool(
            "list_feishu_bitable_records",
            {
                "token_or_url": (
                    "https://transsioner.feishu.cn/wiki/"
                    "EM1MwHDPMiHB98kSSN3c660JnZb"
                ),
                "table_id": "tblQX76mL5zTAOnx",
            },
        )
        records_result = FeishuBitableRecordsResult.model_validate(
            records.structured_content
        )
        assert records_result.status == "success"
        assert records_result.records[0].fields["能力名称"] == "灵动岛"

        created = await client.call_tool(
            "create_feishu_cooperation_report",
            {
                "title": "合作情报-demo",
                "content": "# 合作判断\n\n- 结论要点",
            },
        )
        create_result = FeishuCreateDocResult.model_validate(
            created.structured_content
        )
        assert create_result.status == "success"
        assert create_result.url == (
            "https://transsioner.feishu.cn/wiki/new_doc"
        )
        assert create_result.document_id == "doc_xyz"


def test_extract_bitable_table_id_from_url():
    assert (
        extract_bitable_table_id(
            "https://transsioner.feishu.cn/base/bascnDemo?table=tblQX76mL5zTAOnx"
        )
        == "tblQX76mL5zTAOnx"
    )
    assert extract_bitable_table_id("https://transsioner.feishu.cn/wiki/abc") is None


def test_sanitize_bitable_strips_sensitive_person_fields():
    cleaned = _sanitize_bitable_value(
        {
            "name": "张三",
            "email": "zhangsan@example.com",
            "open_id": "ou_xxx",
            "nested": [{"email": "a@b.com", "text": "ok"}],
        }
    )
    assert cleaned == {
        "name": "张三",
        "nested": [{"text": "ok"}],
    }


def test_slides_xml_to_text_extracts_pages():
    xml = """
    <presentation xmlns="http://www.larkoffice.com/sml/2.0">
      <slide>
        <data>
          <shape type="text">
            <content textType="title"><p>合作机会</p></content>
          </shape>
          <shape type="text">
            <content textType="body"><p>支持 Deeplink 跳转</p></content>
          </shape>
        </data>
      </slide>
      <slide>
        <data>
          <shape type="text">
            <content textType="body"><p>第二页要点</p></content>
          </shape>
        </data>
      </slide>
    </presentation>
    """
    text, count = _slides_xml_to_text(xml)
    assert count == 2
    assert "## 第 1 页" in text
    assert "合作机会" in text
    assert "支持 Deeplink 跳转" in text
    assert "## 第 2 页" in text
    assert "第二页要点" in text


@pytest.mark.anyio
async def test_fetch_slides_uses_slides_url_and_arequest(monkeypatch):
    instance = FeishuClient.__new__(FeishuClient)
    instance.config = FeishuSettings(
        app_id="cli_test",
        app_secret="secret_test",
        max_content_chars=80_000,
    )
    instance._get_wiki_node = AsyncMock(
        side_effect=FeishuClientError(FeishuErrorCode.NOT_FOUND, "missing")
    )

    xml = """
    <presentation xmlns="http://www.larkoffice.com/sml/2.0">
      <slide><data><shape type="text"><content><p>Hello</p></content></shape></data></slide>
    </presentation>
    """
    payload = {
        "code": 0,
        "data": {
            "xml_presentation": {
                "presentation_id": "G5S1sxIAvlLne5d7QZBcbWM5nnf",
                "revision_id": 3,
                "content": xml,
            }
        },
    }

    class _Raw:
        content = json.dumps(payload).encode("utf-8")

    class _Resp:
        def success(self):
            return True

        code = 0
        msg = "ok"
        error = None
        raw = _Raw()

    arequest = AsyncMock(return_value=_Resp())
    instance._client = SimpleNamespace(arequest=arequest)

    result = await instance.fetch_slides(
        "https://transsioner.feishu.cn/slides/G5S1sxIAvlLne5d7QZBcbWM5nnf"
    )
    assert result.status == "success"
    assert result.presentation_id == "G5S1sxIAvlLne5d7QZBcbWM5nnf"
    assert result.revision_id == 3
    assert result.slide_count == 1
    assert "Hello" in (result.content or "")
    instance._get_wiki_node.assert_not_awaited()
    request = arequest.await_args.args[0]
    assert "xml_presentations" in (request.uri or "")
    assert request.paths["xml_presentation_id"] == (
        "G5S1sxIAvlLne5d7QZBcbWM5nnf"
    )


def _text_block(block_id: str) -> Block:
    block = Block()
    block.block_id = block_id
    block.block_type = 2  # 文本块
    return block


def _table_block(
    block_id: str,
    cell_ids: list[str],
    *,
    merge_info: list[TableMergeInfo] | None = None,
) -> Block:
    block = Block()
    block.block_id = block_id
    block.block_type = 31
    block.table = Table()
    block.table.cells = cell_ids
    block.table.property = TableProperty()
    block.table.property.row_size = 1
    block.table.property.column_size = len(cell_ids)
    if merge_info is not None:
        block.table.property.merge_info = merge_info
    return block


def _cell_block(block_id: str, children: list[str] | None = None) -> Block:
    block = Block()
    block.block_id = block_id
    block.block_type = 32  # 表格单元格
    block.children = children
    return block


class _FakeConvertData:
    def __init__(
        self,
        blocks: list[Block],
        first_level_block_ids: list[str],
        *,
        block_id_to_image_urls: dict | None = None,
    ):
        self.blocks = blocks
        self.first_level_block_ids = first_level_block_ids
        self.block_id_to_image_urls = block_id_to_image_urls


def test_prepare_converted_blocks_rejects_image_urls():
    data = _FakeConvertData(
        blocks=[_text_block("b1")],
        first_level_block_ids=["b1"],
        block_id_to_image_urls={"img1": "https://example.com/a.png"},
    )
    with pytest.raises(FeishuClientError) as exc:
        _prepare_converted_blocks(data)
    assert exc.value.code == FeishuErrorCode.UNSUPPORTED_TYPE


def test_prepare_converted_blocks_rejects_image_and_file_blocks():
    for block_type in (23, 27):
        media = _text_block("m1")
        media.block_type = block_type
        data = _FakeConvertData(
            blocks=[media],
            first_level_block_ids=["m1"],
        )
        with pytest.raises(FeishuClientError) as exc:
            _prepare_converted_blocks(data)
        assert exc.value.code == FeishuErrorCode.UNSUPPORTED_TYPE


def test_prepare_converted_blocks_rejects_empty_result():
    data = _FakeConvertData(blocks=[], first_level_block_ids=[])
    with pytest.raises(FeishuClientError) as exc:
        _prepare_converted_blocks(data)
    assert exc.value.code == FeishuErrorCode.SERVICE_UNAVAILABLE


def test_prepare_converted_blocks_rejects_invalid_child_reference():
    parent = _text_block("p")
    parent.children = ["missing"]
    data = _FakeConvertData(blocks=[parent], first_level_block_ids=["p"])
    with pytest.raises(FeishuClientError) as exc:
        _prepare_converted_blocks(data)
    assert exc.value.code == FeishuErrorCode.SERVICE_UNAVAILABLE


def test_prepare_converted_blocks_accepts_table_tree():
    cell = _cell_block("c1", children=[])
    table = _table_block("t1", ["c1"])
    data = _FakeConvertData(
        blocks=[table, cell], first_level_block_ids=["t1"]
    )
    source_blocks, first_level_ids = _prepare_converted_blocks(data)
    assert first_level_ids == ["t1"]
    assert set(source_blocks) == {"t1", "c1"}


def test_block_for_creation_strips_ids_and_merge_info():
    table = _table_block(
        "t1",
        ["c1", "c2"],
        merge_info=[TableMergeInfo({"row_span": 1, "col_span": 2})],
    )
    table.parent_id = "root"
    table.comment_ids = ["cm"]
    table.children = ["c1", "c2"]

    prepared = _block_for_creation(table)
    assert prepared.block_id is None
    assert prepared.parent_id is None
    assert prepared.children is None
    assert prepared.comment_ids is None
    # 表格单元格必须交给飞书生成，merge_info 是只读字段，都要清空。
    assert prepared.table.cells is None
    assert prepared.table.property.merge_info is None
    # 行列尺寸等常规属性保留。
    assert prepared.table.property.row_size == 1
    assert prepared.table.property.column_size == 2
    # 原始对象不受影响，避免多次写入间互相污染。
    assert table.table.cells == ["c1", "c2"]
    assert table.table.property.merge_info is not None


def test_block_for_creation_clamps_oversized_table():
    cell_ids = [f"c{i}" for i in range(12 * 3)]
    table = _table_block("t1", cell_ids)
    table.table.property.row_size = 12
    table.table.property.column_size = 3
    table.table.property.column_width = [100, 100, 100]

    prepared = _block_for_creation(table)
    assert prepared.table.property.row_size == 9
    assert prepared.table.property.column_size == 3
    assert prepared.table.property.column_width == [100, 100, 100]
    # 源对象不被修改，扩容逻辑仍按原始 12 行处理。
    assert table.table.property.row_size == 12


def test_block_for_creation_clamps_oversized_columns_and_widths():
    cell_ids = [f"c{i}" for i in range(2 * 12)]
    table = _table_block("t1", cell_ids)
    table.table.property.row_size = 2
    table.table.property.column_size = 12
    table.table.property.column_width = list(range(12))

    prepared = _block_for_creation(table)
    assert prepared.table.property.row_size == 2
    assert prepared.table.property.column_size == 9
    assert prepared.table.property.column_width == list(range(9))
    assert table.table.property.column_size == 12


async def test_feishu_not_configured_returns_error(config, repository, monkeypatch):
    class TestPlatformClient(APKPlatformClient):
        def __init__(self, settings):
            http = httpx.AsyncClient(
                transport=httpx.MockTransport(repository.handle)
            )
            super().__init__(settings, http=http)
            self._owns_http = True

    empty = FeishuSettings(app_id="", app_secret="")
    server = mcp_server.create_server(config, empty)
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool(
            "search_feishu_docs",
            {"query": "test"},
        )
        parsed = FeishuSearchResult.model_validate(result.structured_content)
        assert parsed.status == "error"
        assert parsed.error is not None
        assert parsed.error.code == FeishuErrorCode.NOT_CONFIGURED
