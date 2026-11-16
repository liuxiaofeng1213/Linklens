"""飞书开放平台客户端：浏览 Wiki、读写多维表格，以及读取和创建 docx。"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from copy import deepcopy
from typing import Any
from xml.etree.ElementTree import Element

import lark_oapi as lark
from lark_oapi import BaseRequest
from lark_oapi.api.bitable.v1 import (
    AppTableRecord,
    BatchCreateAppTableRecordRequest,
    BatchCreateAppTableRecordRequestBody,
    GetAppTableRecordRequest,
    SearchAppTableRecordRequest,
    SearchAppTableRecordRequestBody,
    FilterInfo,
    Condition,
    ListAppTableRecordRequest,
    ListAppTableRequest,
    UpdateAppTableRecordRequest,
)
from lark_oapi.core.enum import AccessTokenType, HttpMethod
from lark_oapi.api.drive.v1 import SubscribeFileRequest
from lark_oapi.api.docx.v1 import (
    Block,
    ConvertDocumentRequest,
    ConvertDocumentRequestBody,
    CreateDocumentBlockChildrenRequest,
    CreateDocumentBlockChildrenRequestBody,
    GetDocumentBlockRequest,
    InsertTableColumnRequest,
    InsertTableRowRequest,
    PatchDocumentBlockRequest,
    RawContentDocumentRequest,
    UpdateBlockRequest,
)
from lark_oapi.api.search.v2 import (
    DocFilter,
    SearchDocWikiRequest,
    SearchDocWikiRequestBody,
    WikiFilter,
)
from lark_oapi.api.wiki.v2 import (
    CreateSpaceNodeRequest,
    GetNodeSpaceRequest,
    ListSpaceNodeRequest,
    Node,
)

from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.schemas.feishu import (
    FeishuBitableRecord,
    FeishuBitableRecordsResult,
    FeishuBitableTable,
    FeishuBitableTablesResult,
    FeishuDocContentResult,
    FeishuErrorCode,
    FeishuSearchHit,
    FeishuSearchResult,
    FeishuSlidesContentResult,
    FeishuWikiChildrenResult,
    FeishuWikiNode,
)


_LOGGER = logging.getLogger(__name__)

# 从飞书链接中提取 token；也接受裸 token。
_URL_TOKEN_RE = re.compile(
    r"/(?:wiki|docx|docs|doc|sheets|base|slides)/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
_BARE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{10,}$")
_TABLE_ID_IN_URL_RE = re.compile(
    r"[?&#]table=(tbl[A-Za-z0-9_-]+)",
    re.IGNORECASE,
)
_HIGHLIGHT_RE = re.compile(r"</?h[^>]*>", re.IGNORECASE)
_WRITE_BATCH_SIZE = 20
# 飞书 CreateDocumentBlockChildren 创建 Table 时单次最多 9 行 × 9 列；
# 超出部分需先建上限尺寸，再通过 insert_table_row / insert_table_column 追加。
_MAX_TABLE_CREATE_ROWS = 9
_MAX_TABLE_CREATE_COLS = 9
# 人员等对象里可能带出的内部标识，不返回给 Agent。
_BITABLE_SENSITIVE_KEYS = frozenset(
    {
        "email",
        "en_email",
        "open_id",
        "union_id",
        "user_id",
        "avatar_url",
        "avatar_big",
        "avatar_middle",
        "avatar_thumb",
    }
)
_DEFAULT_BITABLE_MAX_RECORDS = 500
_MAX_BITABLE_MAX_RECORDS = 2000
_MAX_BITABLE_CREATE_BATCH = 500
_SLIDES_URL_RE = re.compile(r"/slides/", re.IGNORECASE)
_SLIDES_XML_NS = "http://www.larkoffice.com/sml/2.0"
_SLIDES_XML_NS_MAP = {"sml": _SLIDES_XML_NS}


class FeishuClientError(RuntimeError):
    """飞书业务异常，携带稳定错误码。"""

    def __init__(
        self,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class FeishuClient:
    """封装 lark-oapi，供 MCP 工具和业务服务调用。

    使用企业自建应用的 tenant_access_token；SDK 负责换票与缓存。
    """

    def __init__(self, config: FeishuSettings) -> None:
        if not config.is_configured:
            raise ValueError("飞书 App ID / App Secret 未配置")
        self.config = config
        timeout_ms = int(config.request_timeout * 1000)
        self._client = (
            lark.Client.builder()
            .app_id(config.app_id.strip())
            .app_secret(config.app_secret.strip())
            .domain(config.base_url)
            .timeout(timeout_ms)
            .build()
        )

    async def search_docs(
        self,
        query: str,
        *,
        page_size: int = 20,
        page_token: str | None = None,
        only_title: bool = False,
    ) -> FeishuSearchResult:
        cleaned = query.strip()
        if not cleaned:
            return FeishuSearchResult.failure(
                FeishuErrorCode.INVALID_ARGUMENT,
                "搜索关键词不能为空",
                query=query,
            )
        # OpenAPI 限制 query 长度；超出时截断并继续。
        search_query = cleaned[:30]
        size = max(1, min(page_size, 20))

        body_builder = (
            SearchDocWikiRequestBody.builder()
            .query(search_query)
            .page_size(size)
            .doc_filter(DocFilter.builder().only_title(only_title).build())
            .wiki_filter(WikiFilter.builder().only_title(only_title).build())
        )
        if page_token:
            body_builder.page_token(page_token)

        request = (
            SearchDocWikiRequest.builder()
            .request_body(body_builder.build())
            .build()
        )

        try:
            response = await self._client.search.v2.doc_wiki.asearch(request)
        except Exception as exc:
            return self._map_transport_error(exc, FeishuSearchResult, query=cleaned)

        if not response.success():
            return self._map_api_error(
                response,
                FeishuSearchResult,
                query=cleaned,
            )

        data = response.data
        units = getattr(data, "res_units", None) or []
        hits: list[FeishuSearchHit] = []
        for unit in units:
            meta = getattr(unit, "result_meta", None)
            hits.append(
                FeishuSearchHit(
                    title=_strip_highlight(getattr(unit, "title_highlighted", None))
                    or "",
                    url=getattr(meta, "url", None) if meta else None,
                    token=getattr(meta, "token", None) if meta else None,
                    entity_type=getattr(unit, "entity_type", None),
                    doc_type=getattr(meta, "doc_types", None) if meta else None,
                    owner_name=getattr(meta, "owner_name", None) if meta else None,
                    summary=_strip_highlight(
                        getattr(unit, "summary_highlighted", None)
                    ),
                )
            )

        return FeishuSearchResult(
            status="success",
            query=cleaned,
            total=getattr(data, "total", None),
            has_more=bool(getattr(data, "has_more", False)),
            page_token=getattr(data, "page_token", None),
            hits=hits,
        )

    async def list_wiki_children(
        self,
        node_token_or_url: str,
        *,
        page_size: int = 50,
        page_token: str | None = None,
    ) -> FeishuWikiChildrenResult:
        try:
            token = extract_feishu_token(node_token_or_url)
        except FeishuClientError as exc:
            return FeishuWikiChildrenResult.failure(exc.code, exc.message)

        try:
            node = await self._get_wiki_node(token)
        except FeishuClientError as exc:
            return FeishuWikiChildrenResult.failure(
                exc.code,
                exc.message,
                retryable=exc.retryable,
            )

        space_id = node.get("space_id")
        node_token = node.get("node_token") or token
        if not space_id:
            return FeishuWikiChildrenResult.failure(
                FeishuErrorCode.NOT_FOUND,
                "无法解析该节点所属的 Wiki 空间",
            )

        size = max(1, min(page_size, 50))
        builder = (
            ListSpaceNodeRequest.builder()
            .space_id(str(space_id))
            .parent_node_token(str(node_token))
            .page_size(size)
        )
        if page_token:
            builder.page_token(page_token)
        request = builder.build()

        try:
            response = await self._client.wiki.v2.space_node.alist(request)
        except Exception as exc:
            return self._map_transport_error(exc, FeishuWikiChildrenResult)

        if not response.success():
            return self._map_api_error(response, FeishuWikiChildrenResult)

        data = response.data
        items = getattr(data, "items", None) or []
        children: list[FeishuWikiNode] = []
        for item in items:
            node_tok = getattr(item, "node_token", None) or ""
            obj_type = getattr(item, "obj_type", None)
            children.append(
                FeishuWikiNode(
                    title=getattr(item, "title", None) or "",
                    node_token=node_tok,
                    obj_token=getattr(item, "obj_token", None),
                    obj_type=obj_type,
                    has_child=bool(getattr(item, "has_child", False)),
                    url=_guess_url(node_tok, obj_type),
                )
            )

        return FeishuWikiChildrenResult(
            status="success",
            parent_title=node.get("title"),
            parent_node_token=str(node_token),
            space_id=str(space_id),
            has_more=bool(getattr(data, "has_more", False)),
            page_token=getattr(data, "page_token", None),
            children=children,
        )

    async def fetch_doc(
        self,
        token_or_url: str,
        *,
        max_chars: int | None = None,
    ) -> FeishuDocContentResult:
        try:
            token = extract_feishu_token(token_or_url)
        except FeishuClientError as exc:
            return FeishuDocContentResult.failure(exc.code, exc.message)

        limit = (
            max_chars
            if max_chars is not None
            else self.config.max_content_chars
        )
        if limit <= 0:
            return FeishuDocContentResult.failure(
                FeishuErrorCode.INVALID_ARGUMENT,
                "max_chars 必须大于 0",
            )

        title: str | None = None
        node_token: str | None = None
        obj_token = token
        obj_type = "docx"
        url: str | None = None

        try:
            node = await self._get_wiki_node(token)
        except FeishuClientError as exc:
            if exc.code not in {
                FeishuErrorCode.NOT_FOUND,
                FeishuErrorCode.PERMISSION_DENIED,
            }:
                return FeishuDocContentResult.failure(
                    exc.code,
                    exc.message,
                    retryable=exc.retryable,
                )
            # 非 Wiki 节点时按 docx token 直接读取。
            node = None

        if node is not None:
            title = node.get("title")
            node_token = node.get("node_token") or token
            obj_token = node.get("obj_token") or token
            obj_type = (node.get("obj_type") or "docx").lower()
            url = _guess_url(str(node_token), obj_type)

            if obj_type not in {"docx", "doc"}:
                hint = ""
                if obj_type == "slides":
                    hint = "；请改用 fetch_feishu_slides"
                elif obj_type == "bitable":
                    hint = "；请改用 list_feishu_bitable_records"
                return FeishuDocContentResult.failure(
                    FeishuErrorCode.UNSUPPORTED_TYPE,
                    f"暂不支持读取该类型文档正文：{obj_type}{hint}",
                )

        request = (
            RawContentDocumentRequest.builder()
            .document_id(str(obj_token))
            .build()
        )
        try:
            response = await self._client.docx.v1.document.araw_content(request)
        except Exception as exc:
            return self._map_transport_error(exc, FeishuDocContentResult)

        if not response.success():
            return self._map_api_error(response, FeishuDocContentResult)

        content = getattr(response.data, "content", None) or ""
        truncated = len(content) > limit
        if truncated:
            content = content[:limit]

        return FeishuDocContentResult(
            status="success",
            title=title,
            url=url,
            node_token=node_token,
            obj_token=str(obj_token),
            obj_type=obj_type,
            content=content,
            truncated=truncated,
        )

    async def fetch_slides(
        self,
        token_or_url: str,
        *,
        max_chars: int | None = None,
    ) -> FeishuSlidesContentResult:
        """读取飞书幻灯片，将 XML 抽取为按页纯文本。"""

        limit = (
            max_chars
            if max_chars is not None
            else self.config.max_content_chars
        )
        if limit <= 0:
            return FeishuSlidesContentResult.failure(
                FeishuErrorCode.INVALID_ARGUMENT,
                "max_chars 必须大于 0",
            )

        try:
            resolved = await self._resolve_slides(token_or_url)
            xml_content, revision_id = await self._fetch_slides_xml(
                resolved["presentation_id"]
            )
        except FeishuClientError as exc:
            return FeishuSlidesContentResult.failure(
                exc.code, exc.message, retryable=exc.retryable
            )

        try:
            text, slide_count = _slides_xml_to_text(xml_content)
        except ET.ParseError:
            return FeishuSlidesContentResult.failure(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书返回的幻灯片 XML 无法解析",
            )

        if not text.strip():
            text = "（幻灯片无可提取文本，可能以图片或图形为主）"

        truncated = len(text) > limit
        if truncated:
            text = text[:limit]

        return FeishuSlidesContentResult(
            status="success",
            title=resolved.get("title") or None,
            url=resolved.get("url") or None,
            presentation_id=resolved["presentation_id"],
            revision_id=revision_id,
            slide_count=slide_count,
            content=text,
            truncated=truncated,
        )

    async def list_bitable_tables(
        self,
        node_token_or_url: str,
    ) -> FeishuBitableTablesResult:
        """列出多维表格应用内的数据表（table_id / 名称）。"""

        try:
            resolved = await self._resolve_bitable(node_token_or_url)
        except FeishuClientError as exc:
            return FeishuBitableTablesResult.failure(
                exc.code, exc.message, retryable=exc.retryable
            )

        tables: list[FeishuBitableTable] = []
        page_token: str | None = None
        seen_page_tokens: set[str] = set()
        while True:
            builder = (
                ListAppTableRequest.builder()
                .app_token(resolved["app_token"])
                .page_size(100)
            )
            if page_token:
                builder.page_token(page_token)
            try:
                response = await self._client.bitable.v1.app_table.alist(
                    builder.build()
                )
            except Exception as exc:
                return self._map_transport_error(exc, FeishuBitableTablesResult)

            if not response.success():
                return self._map_api_error(response, FeishuBitableTablesResult)

            data = response.data
            if data is None:
                return FeishuBitableTablesResult.failure(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "飞书未返回多维表格的数据表列表",
                )
            for item in data.items or []:
                table_id = getattr(item, "table_id", None)
                name = getattr(item, "name", None) or ""
                if isinstance(table_id, str) and table_id.strip():
                    tables.append(
                        FeishuBitableTable(
                            table_id=table_id.strip(),
                            name=str(name).strip() or table_id.strip(),
                        )
                    )
            if not data.has_more:
                return FeishuBitableTablesResult(
                    status="success",
                    title=resolved.get("title"),
                    url=resolved.get("url"),
                    app_token=resolved["app_token"],
                    tables=tables,
                )

            next_page_token = data.page_token
            if not next_page_token or next_page_token in seen_page_tokens:
                return FeishuBitableTablesResult.failure(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "飞书多维表格分页游标缺失或重复，无法确认数据表列表完整性",
                )
            seen_page_tokens.add(next_page_token)
            page_token = next_page_token

    async def list_bitable_records(
        self,
        node_token_or_url: str,
        *,
        table_id: str,
    ) -> list[dict[str, Any]]:
        """读取多维表格中指定数据表的全部记录。

        保留原始字段、富文本链接和毫秒级更新时间；业务字段转换、
        空行过滤及缓存由调用方处理。任一分页失败时抛出异常，
        不把已读到的部分记录当作完整结果返回。
        """

        cleaned_table_id = table_id.strip()
        if not cleaned_table_id:
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT,
                "数据表 table_id 不能为空",
            )

        resolved = await self._resolve_bitable(node_token_or_url)
        return await self._list_bitable_records_raw(
            resolved["app_token"],
            cleaned_table_id,
        )

    async def resolve_bitable_app_token(self, node_token_or_url: str) -> str:
        """供事件订阅使用真实 Base token，不能使用 Wiki 节点 token。"""
        return (await self._resolve_bitable(node_token_or_url))["app_token"]

    async def subscribe_bitable_events(self, app_token: str) -> None:
        """复用官方 SDK，以应用身份订阅此 Base 的记录变更通知。"""
        request = (SubscribeFileRequest.builder().file_token(app_token)
                   .file_type("bitable")
                   .build())
        try:
            response = await self._client.drive.v1.file.asubscribe(request)
        except Exception as exc:
            raise self._to_client_error(exc) from exc
        if not response.success():
            raise self._response_to_client_error(response)

    async def search_bitable_records(
        self, node_token_or_url: str, *, table_id: str,
        field_name: str, contains: str, max_records: int = 2,
        operator: str = "contains",
    ) -> list[dict[str, Any]]:
        """服务端按文本包含条件检索；达到上限即可用于检测重复标识。"""
        table_id = self._validate_bitable_id(table_id, "tbl")
        if (not isinstance(field_name, str) or not field_name.strip()
                or not isinstance(contains, str) or not contains.strip()
                or type(max_records) is not int or not 1 <= max_records <= 500
                or operator not in ("contains", "is")):
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, "无效的过滤字段、文本或记录上限"
            )
        resolved = await self._resolve_bitable(node_token_or_url)
        body = (SearchAppTableRecordRequestBody.builder()
                .field_names([field_name])
                .filter(FilterInfo.builder().conjunction("and").conditions([
                    Condition.builder().field_name(field_name)
                    .operator(operator).value([contains]).build()
                ]).build()).build())
        records: dict[str, dict[str, Any]] = {}
        page_token = None
        seen_tokens: set[str] = set()
        while True:
            builder = (SearchAppTableRecordRequest.builder()
                       .app_token(resolved["app_token"]).table_id(table_id)
                       .page_size(max_records).request_body(body))
            if page_token:
                builder.page_token(page_token)
            response = await self._call_bitable_record_api("asearch", builder.build())
            for item in getattr(response.data, "items", None) or []:
                record = self._bitable_record_dict(item)
                records[record["record_id"]] = record
                if len(records) >= max_records:
                    return list(records.values())
            if not getattr(response.data, "has_more", False):
                return list(records.values())
            next_token = getattr(response.data, "page_token", None)
            if not next_token or next_token in seen_tokens:
                raise FeishuClientError(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "飞书过滤检索分页游标缺失或重复，无法确认查询结果",
                )
            seen_tokens.add(next_token)
            page_token = next_token

    async def get_bitable_record(
        self,
        node_token_or_url: str,
        *,
        table_id: str,
        record_id: str,
    ) -> dict[str, Any]:
        """飞书多维表格任务：读取一行原始记录，保留富文本字段和自动更新时间。"""

        table_id = self._validate_bitable_id(table_id, "tbl")
        record_id = self._validate_bitable_id(record_id, "rec")
        resolved = await self._resolve_bitable(node_token_or_url)
        request = (
            GetAppTableRecordRequest.builder()
            .app_token(resolved["app_token"])
            .table_id(table_id)
            .record_id(record_id)
            .text_field_as_array(True)
            .automatic_fields(True)
            .build()
        )
        response = await self._call_bitable_record_api("aget", request)
        record = self._bitable_record_dict(
            getattr(response.data, "record", None)
        )
        if record["record_id"] != record_id:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE, "飞书返回的记录 ID 与请求不一致"
            )
        return record

    async def create_bitable_records(
        self,
        node_token_or_url: str,
        *,
        table_id: str,
        records: list[dict[str, Any]],
        client_token: str | None = None,
    ) -> list[dict[str, Any]]:
        """提交一个批次，不自动拆批或重试；超时后需由业务层核查写入结果。

        records 中每个字典就是一行的 fields。client_token 由调用方保存并
        按飞书接口规则使用，不在此处生成或承诺永久去重。
        """

        table_id = self._validate_bitable_id(table_id, "tbl")
        if not isinstance(records, list) or not 1 <= len(records) <= _MAX_BITABLE_CREATE_BATCH:
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, "单批创建记录数量必须为 1 到 500"
            )
        for fields in records:
            self._validate_bitable_fields(fields)
        if client_token is not None and not client_token.strip():
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, "client_token 不能为空字符串"
            )
        resolved = await self._resolve_bitable(node_token_or_url)
        builder = (
            BatchCreateAppTableRecordRequest.builder()
            .app_token(resolved["app_token"])
            .table_id(table_id)
            .request_body(
                BatchCreateAppTableRecordRequestBody.builder()
                .records([
                    AppTableRecord.builder().fields(deepcopy(fields)).build()
                    for fields in records
                ])
                .build()
            )
        )
        if client_token is not None:
            builder.client_token(client_token.strip())
        response = await self._call_bitable_record_api("abatch_create", builder.build())
        items = getattr(response.data, "records", None) or []
        result = [self._bitable_record_dict(item) for item in items]
        if len(result) != len(records) or len({r["record_id"] for r in result}) != len(result):
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书创建响应记录数量或 ID 异常，需核查是否已经写入",
            )
        return result

    async def update_bitable_record(
        self,
        node_token_or_url: str,
        *,
        table_id: str,
        record_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        """飞书多维表格任务：更新指定字段；其余字段不提交，读回核验由业务层负责。"""

        table_id = self._validate_bitable_id(table_id, "tbl")
        record_id = self._validate_bitable_id(record_id, "rec")
        self._validate_bitable_fields(fields)
        resolved = await self._resolve_bitable(node_token_or_url)
        request = (
            UpdateAppTableRecordRequest.builder()
            .app_token(resolved["app_token"])
            .table_id(table_id)
            .record_id(record_id)
            .request_body(AppTableRecord.builder().fields(deepcopy(fields)).build())
            .build()
        )
        response = await self._call_bitable_record_api("aupdate", request)
        record = self._bitable_record_dict(getattr(response.data, "record", None))
        if record["record_id"] != record_id:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE, "飞书返回的记录 ID 与请求不一致"
            )
        return record

    async def _call_bitable_record_api(self, method: str, request: Any) -> Any:
        try:
            response = await getattr(self._client.bitable.v1.app_table_record, method)(request)
        except Exception as exc:
            raise self._to_client_error(exc) from exc
        if not response.success():
            raise self._response_to_client_error(response)
        if response.data is None:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE, "飞书未返回多维表格记录数据"
            )
        return response

    @staticmethod
    def _validate_bitable_id(value: str, prefix: str) -> str:
        cleaned = value.strip() if isinstance(value, str) else ""
        if not re.fullmatch(rf"{prefix}[A-Za-z0-9_-]+", cleaned):
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, f"无效的 {prefix} 标识"
            )
        return cleaned

    @staticmethod
    def _validate_bitable_fields(fields: Any) -> None:
        if not isinstance(fields, dict) or not fields or any(
            not isinstance(key, str) or not key.strip() for key in fields
        ):
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, "fields 必须是含有效字段名的非空字典"
            )

    @staticmethod
    def _bitable_record_dict(record: Any) -> dict[str, Any]:
        if record is None or not getattr(record, "record_id", None):
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE, "飞书未返回有效的记录 ID"
            )
        return {
            "record_id": record.record_id,
            "fields": deepcopy(record.fields or {}),
            "last_modified_time": getattr(record, "last_modified_time", None),
        }

    async def fetch_bitable_records(
        self,
        node_token_or_url: str,
        *,
        table_id: str | None = None,
        max_records: int | None = None,
    ) -> FeishuBitableRecordsResult:
        """读取多维表格记录，供 MCP 返回；人员字段已脱敏。"""

        cleaned_table_id = (table_id or "").strip() or extract_bitable_table_id(
            node_token_or_url
        )
        if not cleaned_table_id:
            return FeishuBitableRecordsResult.failure(
                FeishuErrorCode.INVALID_ARGUMENT,
                "缺少 table_id：请传入数据表 ID，或使用带 ?table=tbl... 的链接；"
                "也可先调用 list_feishu_bitable_tables 查看可用数据表",
            )

        limit = _DEFAULT_BITABLE_MAX_RECORDS
        if max_records is not None:
            if max_records <= 0:
                return FeishuBitableRecordsResult.failure(
                    FeishuErrorCode.INVALID_ARGUMENT,
                    "max_records 必须大于 0",
                )
            limit = min(max_records, _MAX_BITABLE_MAX_RECORDS)

        try:
            resolved = await self._resolve_bitable(node_token_or_url)
            raw_records = await self._list_bitable_records_raw(
                resolved["app_token"],
                cleaned_table_id,
                max_records=limit + 1,
            )
        except FeishuClientError as exc:
            return FeishuBitableRecordsResult.failure(
                exc.code, exc.message, retryable=exc.retryable
            )

        truncated = len(raw_records) > limit
        if truncated:
            raw_records = raw_records[:limit]

        records = [
            FeishuBitableRecord(
                record_id=str(item["record_id"]),
                fields=_sanitize_bitable_fields(item.get("fields") or {}),
                last_modified_time=_as_optional_int(
                    item.get("last_modified_time")
                ),
            )
            for item in raw_records
            if item.get("record_id")
        ]
        return FeishuBitableRecordsResult(
            status="success",
            title=resolved.get("title"),
            url=resolved.get("url"),
            app_token=resolved["app_token"],
            table_id=cleaned_table_id,
            total=len(records),
            truncated=truncated,
            records=records,
        )

    async def _resolve_bitable(self, node_token_or_url: str) -> dict[str, str]:
        """将 wiki/base 链接解析为多维表格 app_token。"""

        token = extract_feishu_token(node_token_or_url)
        try:
            node = await self._get_wiki_node(token)
        except FeishuClientError as exc:
            if exc.code != FeishuErrorCode.NOT_FOUND:
                raise
            # 非 Wiki 节点时按 /base/ 直链的 app_token 继续。
            return {
                "app_token": token,
                "title": "",
                "url": f"https://transsioner.feishu.cn/base/{token}",
            }

        if (node.get("obj_type") or "").lower() != "bitable":
            raise FeishuClientError(
                FeishuErrorCode.UNSUPPORTED_TYPE,
                "该 Wiki 节点不是多维表格",
            )
        app_token = node.get("obj_token")
        if not app_token:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书未返回多维表格的 obj_token",
            )
        node_token = str(node.get("node_token") or token)
        return {
            "app_token": str(app_token),
            "title": str(node.get("title") or ""),
            "url": _guess_url(node_token, "bitable")
            or f"https://transsioner.feishu.cn/wiki/{node_token}",
        }

    async def _resolve_slides(self, token_or_url: str) -> dict[str, str]:
        """将 slides/wiki 链接解析为演示文稿 ID。"""

        cleaned = (token_or_url or "").strip()
        token = extract_feishu_token(cleaned)
        if _SLIDES_URL_RE.search(cleaned):
            return {
                "presentation_id": token,
                "title": "",
                "url": f"https://transsioner.feishu.cn/slides/{token}",
            }

        try:
            node = await self._get_wiki_node(token)
        except FeishuClientError as exc:
            if exc.code != FeishuErrorCode.NOT_FOUND:
                raise
            # 非 Wiki 节点时按 /slides/ 直链的 presentation_id 继续。
            return {
                "presentation_id": token,
                "title": "",
                "url": f"https://transsioner.feishu.cn/slides/{token}",
            }

        if (node.get("obj_type") or "").lower() != "slides":
            raise FeishuClientError(
                FeishuErrorCode.UNSUPPORTED_TYPE,
                "该 Wiki 节点不是幻灯片，请改用 fetch_feishu_doc 或其它对应工具",
            )
        presentation_id = node.get("obj_token")
        if not presentation_id:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书未返回幻灯片的 obj_token",
            )
        node_token = str(node.get("node_token") or token)
        return {
            "presentation_id": str(presentation_id),
            "title": str(node.get("title") or ""),
            "url": _guess_url(node_token, "slides")
            or f"https://transsioner.feishu.cn/wiki/{node_token}",
        }

    async def _fetch_slides_xml(
        self, presentation_id: str
    ) -> tuple[str, int | None]:
        """调用 slides_ai 接口获取演示文稿 XML。"""

        request = (
            BaseRequest.builder()
            .http_method(HttpMethod.GET)
            .uri(
                "/open-apis/slides_ai/v1/xml_presentations/:xml_presentation_id"
            )
            .token_types({AccessTokenType.TENANT})
            .paths({"xml_presentation_id": presentation_id})
            .queries(
                [
                    ("revision_id", "-1"),
                    ("remove_attr_id", "true"),
                ]
            )
            .build()
        )
        try:
            response = await self._client.arequest(request)
        except Exception as exc:
            raise self._to_client_error(exc) from exc

        if not response.success():
            raise self._response_to_client_error(response)

        raw = getattr(response, "raw", None)
        content_bytes = getattr(raw, "content", None) if raw is not None else None
        if not content_bytes:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书未返回幻灯片内容",
            )
        try:
            payload = json.loads(content_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书幻灯片响应不是合法 JSON",
            ) from exc

        data = payload.get("data") if isinstance(payload, dict) else None
        presentation = (
            data.get("xml_presentation") if isinstance(data, dict) else None
        )
        if not isinstance(presentation, dict):
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书未返回幻灯片 XML",
            )
        xml_content = presentation.get("content")
        if not isinstance(xml_content, str) or not xml_content.strip():
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书返回的幻灯片 XML 为空",
            )
        revision_id = _as_optional_int(
            presentation.get("revision_id")
            if presentation.get("revision_id") is not None
            else (data.get("revision_id") if isinstance(data, dict) else None)
        )
        return xml_content, revision_id

    async def _list_bitable_records_raw(
        self,
        app_token: str,
        table_id: str,
        *,
        max_records: int | None = None,
    ) -> list[dict[str, Any]]:
        """按 app_token + table_id 分页读取记录；失败时不返回部分结果。"""

        records: list[dict[str, Any]] = []
        page_token: str | None = None
        seen_page_tokens: set[str] = set()
        while True:
            remaining = None
            if max_records is not None:
                remaining = max_records - len(records)
                if remaining <= 0:
                    return records
            page_size = 100 if remaining is None else max(1, min(100, remaining))
            builder = (
                ListAppTableRecordRequest.builder()
                .app_token(str(app_token))
                .table_id(table_id)
                .page_size(page_size)
                .text_field_as_array(True)
                .automatic_fields(True)
            )
            if page_token:
                builder.page_token(page_token)

            try:
                response = await self._client.bitable.v1.app_table_record.alist(
                    builder.build()
                )
            except Exception as exc:
                raise self._to_client_error(exc) from exc
            if not response.success():
                raise self._response_to_client_error(response)

            data = response.data
            if data is None:
                raise FeishuClientError(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "飞书未返回多维表格记录数据",
                )
            for item in data.items or []:
                records.append(
                    {
                        "record_id": item.record_id,
                        "fields": item.fields or {},
                        "last_modified_time": item.last_modified_time,
                        "created_time": getattr(item, "created_time", None),
                    }
                )
                if max_records is not None and len(records) >= max_records:
                    return records
            if not data.has_more:
                return records

            next_page_token = data.page_token
            if not next_page_token or next_page_token in seen_page_tokens:
                raise FeishuClientError(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "飞书多维表格分页游标缺失或重复，无法确认记录完整性",
                )
            seen_page_tokens.add(next_page_token)
            page_token = next_page_token

    async def create_wiki_doc_from_text(
        self,
        *,
        parent_node_token: str,
        title: str,
        content: str,
    ) -> dict[str, str]:
        """在指定 Wiki 节点下新建 docx，并把 Markdown 转换为文档块。"""

        cleaned_title = title.strip()
        if not cleaned_title:
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, "文档标题不能为空"
            )
        if not content.strip():
            raise FeishuClientError(
                FeishuErrorCode.INVALID_ARGUMENT, "文档正文不能为空"
            )

        # 先转换并校验完整块树，避免无权限或不支持的内容留下空文档。
        convert_request = (
            ConvertDocumentRequest.builder()
            .request_body(
                ConvertDocumentRequestBody.builder()
                .content_type("markdown")
                .content(content)
                .build()
            )
            .build()
        )
        try:
            converted = await self._client.docx.v1.document.aconvert(
                convert_request
            )
        except Exception as exc:
            raise self._to_client_error(exc) from exc
        if not converted.success():
            raise self._response_to_client_error(converted)
        source_blocks, first_level_ids = _prepare_converted_blocks(
            converted.data
        )

        parent_token = extract_feishu_token(parent_node_token)
        parent = await self._get_wiki_node(parent_token)
        space_id = parent.get("space_id")
        if not space_id:
            raise FeishuClientError(
                FeishuErrorCode.NOT_FOUND, "无法解析目标 Wiki 节点所属空间"
            )

        create_request = (
            CreateSpaceNodeRequest.builder()
            .space_id(str(space_id))
            .request_body(
                Node.builder()
                .obj_type("docx")
                .node_type("origin")
                .parent_node_token(parent_token)
                .title(cleaned_title)
                .build()
            )
            .build()
        )
        try:
            created = await self._client.wiki.v2.space_node.acreate(
                create_request
            )
        except Exception as exc:
            raise self._to_client_error(exc) from exc
        if not created.success():
            raise self._response_to_client_error(created)

        created_node = getattr(created.data, "node", None)
        node_token = getattr(created_node, "node_token", None)
        document_id = getattr(created_node, "obj_token", None)
        if not node_token or not document_id:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "Wiki 节点已创建，但响应缺少文档标识，无法写入正文",
            )
        url = _guess_url(node_token, "docx")

        try:
            await self._write_converted_children(
                document_id=document_id,
                parent_block_id=document_id,
                source_ids=first_level_ids,
                source_blocks=source_blocks,
            )

            read_request = (
                RawContentDocumentRequest.builder()
                .document_id(document_id)
                .build()
            )
            try:
                checked = await self._client.docx.v1.document.araw_content(
                    read_request
                )
            except Exception as exc:
                raise self._to_client_error(exc) from exc
            if not checked.success():
                raise self._response_to_client_error(checked)
            # raw_content 包含文档标题；空文档也会返回“标题\n\n”。
            checked_text = getattr(checked.data, "content", None) or ""
            body_text = checked_text.partition("\n")[2].strip()
            if not body_text:
                raise FeishuClientError(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "文档创建后未读到正文，写入结果未通过核验",
                )
        except FeishuClientError as exc:
            raise FeishuClientError(
                exc.code,
                f"{exc.message}；已创建但未完成核验的文档：{url}",
                retryable=False,
            ) from exc

        return {
            "title": cleaned_title,
            "url": url,
            "node_token": node_token,
            "document_id": document_id,
        }

    async def _write_converted_children(
        self,
        *,
        document_id: str,
        parent_block_id: str,
        source_ids: list[str],
        source_blocks: dict[str, Block],
    ) -> None:
        for index in range(0, len(source_ids), _WRITE_BATCH_SIZE):
            source_batch = [
                source_blocks[block_id]
                for block_id in source_ids[index : index + _WRITE_BATCH_SIZE]
            ]
            request = (
                CreateDocumentBlockChildrenRequest.builder()
                .document_id(document_id)
                .block_id(parent_block_id)
                .request_body(
                    CreateDocumentBlockChildrenRequestBody.builder()
                    .children([_block_for_creation(block) for block in source_batch])
                    .index(index)
                    .build()
                )
                .build()
            )
            try:
                response = await self._client.docx.v1.document_block_children.acreate(
                    request
                )
            except Exception as exc:
                raise self._to_client_error(exc) from exc
            if not response.success():
                raise self._response_to_client_error(response)
            created_batch = getattr(response.data, "children", None) or []
            if len(created_batch) != len(source_batch):
                raise FeishuClientError(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "飞书返回的正文块数量与提交数量不一致",
                )

            for source, created in zip(source_batch, created_batch):
                if source.block_type == 31:  # 表格单元格由飞书创建表格时生成。
                    await self._fill_converted_table(
                        document_id=document_id,
                        source=source,
                        created=created,
                        source_blocks=source_blocks,
                    )
                elif source.children:
                    if not created.block_id:
                        raise FeishuClientError(
                            FeishuErrorCode.SERVICE_UNAVAILABLE,
                            "飞书返回的正文块缺少 block_id，无法写入子块",
                        )
                    await self._write_converted_children(
                        document_id=document_id,
                        parent_block_id=created.block_id,
                        source_ids=source.children,
                        source_blocks=source_blocks,
                    )

    async def _fill_converted_table(
        self,
        *,
        document_id: str,
        source: Block,
        created: Block,
        source_blocks: dict[str, Block],
    ) -> None:
        """把 convert 得到的表格内容写入已创建的 Table 块。

        创建接口最多 9×9；更大的表先扩行/扩列，再按单元格顺序填充。
        """

        if not created.block_id:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书返回的表格块缺少 block_id",
            )
        source_cells = list(getattr(source.table, "cells", None) or [])
        source_rows, source_cols = _table_dimensions(source)
        if source_rows * source_cols != len(source_cells):
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "Markdown 转换结果的表格行列与单元格数量不一致",
            )

        table = await self._expand_created_table(
            document_id=document_id,
            table_block_id=created.block_id,
            created=created,
            target_rows=source_rows,
            target_cols=source_cols,
        )
        created_cells = list(getattr(table.table, "cells", None) or [])
        if len(created_cells) != len(source_cells):
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书返回的表格单元格数量与转换结果不一致",
            )

        for source_cell_id, created_cell_id in zip(source_cells, created_cells):
            source_cell = source_blocks[source_cell_id]
            await self._write_converted_children(
                document_id=document_id,
                parent_block_id=created_cell_id,
                source_ids=source_cell.children or [],
                source_blocks=source_blocks,
            )

    async def _expand_created_table(
        self,
        *,
        document_id: str,
        table_block_id: str,
        created: Block,
        target_rows: int,
        target_cols: int,
    ) -> Block:
        """把已创建表格扩到目标行列数，返回带完整 cells 的最新 Table 块。"""

        table = created
        current_rows, current_cols = _table_dimensions(table)
        extra_rows = max(0, target_rows - current_rows)
        extra_cols = max(0, target_cols - current_cols)

        for _ in range(extra_rows):
            table = await self._patch_table_block(
                document_id=document_id,
                table_block_id=table_block_id,
                update=UpdateBlockRequest.builder()
                .insert_table_row(
                    InsertTableRowRequest.builder().row_index(-1).build()
                )
                .build(),
            )
        for _ in range(extra_cols):
            table = await self._patch_table_block(
                document_id=document_id,
                table_block_id=table_block_id,
                update=UpdateBlockRequest.builder()
                .insert_table_column(
                    InsertTableColumnRequest.builder().column_index(-1).build()
                )
                .build(),
            )

        final_rows, final_cols = _table_dimensions(table)
        created_cells = getattr(table.table, "cells", None) or []
        if (
            final_rows != target_rows
            or final_cols != target_cols
            or len(created_cells) != target_rows * target_cols
        ):
            # patch 响应偶发不带完整 cells，再拉取一次。
            table = await self._get_document_block(document_id, table_block_id)
            final_rows, final_cols = _table_dimensions(table)
            created_cells = getattr(table.table, "cells", None) or []
        if (
            final_rows != target_rows
            or final_cols != target_cols
            or len(created_cells) != target_rows * target_cols
        ):
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书表格扩容后行列/单元格数量与预期不一致",
            )
        return table

    async def _patch_table_block(
        self,
        *,
        document_id: str,
        table_block_id: str,
        update: UpdateBlockRequest,
    ) -> Block:
        request = (
            PatchDocumentBlockRequest.builder()
            .document_id(document_id)
            .block_id(table_block_id)
            .document_revision_id(-1)
            .request_body(update)
            .build()
        )
        try:
            response = await self._client.docx.v1.document_block.apatch(request)
        except Exception as exc:
            raise self._to_client_error(exc) from exc
        if not response.success():
            raise self._response_to_client_error(response)
        block = getattr(response.data, "block", None)
        if block is None or block.block_type != 31:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书表格扩容响应缺少有效的 Table 块",
            )
        return block

    async def _get_document_block(
        self, document_id: str, block_id: str
    ) -> Block:
        request = (
            GetDocumentBlockRequest.builder()
            .document_id(document_id)
            .block_id(block_id)
            .document_revision_id(-1)
            .build()
        )
        try:
            response = await self._client.docx.v1.document_block.aget(request)
        except Exception as exc:
            raise self._to_client_error(exc) from exc
        if not response.success():
            raise self._response_to_client_error(response)
        block = getattr(response.data, "block", None)
        if block is None:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "飞书未返回文档块详情",
            )
        return block

    async def _get_wiki_node(self, token: str) -> dict[str, Any]:
        request = GetNodeSpaceRequest.builder().token(token).build()
        try:
            response = await self._client.wiki.v2.space.aget_node(request)
        except Exception as exc:
            raise self._to_client_error(exc) from exc

        if not response.success():
            raise self._response_to_client_error(response)

        node = getattr(response.data, "node", None)
        if node is None:
            raise FeishuClientError(
                FeishuErrorCode.NOT_FOUND,
                "Wiki 节点不存在或无权访问",
            )
        return {
            "title": getattr(node, "title", None),
            "node_token": getattr(node, "node_token", None),
            "obj_token": getattr(node, "obj_token", None),
            "obj_type": getattr(node, "obj_type", None),
            "space_id": getattr(node, "space_id", None),
            "has_child": bool(getattr(node, "has_child", False)),
        }

    def _map_api_error(self, response: Any, result_cls: type, **kwargs: Any):
        err = self._response_to_client_error(response)
        return result_cls.failure(
            err.code,
            err.message,
            retryable=err.retryable,
            **kwargs,
        )

    def _map_transport_error(
        self,
        exc: Exception,
        result_cls: type,
        **kwargs: Any,
    ):
        err = self._to_client_error(exc)
        return result_cls.failure(
            err.code,
            err.message,
            retryable=err.retryable,
            **kwargs,
        )

    def _response_to_client_error(self, response: Any) -> FeishuClientError:
        code = getattr(response, "code", None)
        msg = getattr(response, "msg", None) or "飞书接口调用失败"
        log_id = None
        error = getattr(response, "error", None)
        if error is not None:
            log_id = getattr(error, "log_id", None)

        detail = msg if not log_id else f"{msg}（log_id={log_id}）"
        _LOGGER.warning(
            "飞书 API 失败: code=%s msg=%s log_id=%s",
            code,
            msg,
            log_id,
        )

        if code in {99991663, 99991664, 99991668, 99991672, 91403, 1254302, 1254304}:
            mapped = FeishuErrorCode.PERMISSION_DENIED
            if code == 99991672:
                mapped = FeishuErrorCode.PERMISSION_DENIED
            return FeishuClientError(mapped, detail)
        if code in {131005, 1770002, 1254040, 1254041, 1254042, 1254043, 1254044, 1254045}:
            return FeishuClientError(FeishuErrorCode.NOT_FOUND, detail)
        if code == 1255040:
            return FeishuClientError(FeishuErrorCode.TIMEOUT, detail, retryable=True)
        if code in {99991400, 1254036, 1254290, 1254291, 1254607, 1255001, 1255002}:
            return FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE, detail, retryable=True
            )
        if code in {
            1254000, 1254001, 1254003, 1254004, 1254005, 1254006, 1254007,
            1254009, 1254010, 1254015, 1254060, 1254061, 1254062, 1254063,
            1254064, 1254065, 1254066, 1254067, 1254104, 1254130, 1255006,
        }:
            return FeishuClientError(FeishuErrorCode.INVALID_ARGUMENT, detail)
        if code in {99991661, 99991668}:
            return FeishuClientError(
                FeishuErrorCode.AUTH_FAILED,
                detail,
                retryable=True,
            )
        return FeishuClientError(FeishuErrorCode.SERVICE_UNAVAILABLE, detail)

    def _to_client_error(self, exc: Exception) -> FeishuClientError:
        text = str(exc)
        lowered = text.lower()
        if "timeout" in lowered:
            return FeishuClientError(
                FeishuErrorCode.TIMEOUT,
                "飞书请求超时",
                retryable=True,
            )
        return FeishuClientError(
            FeishuErrorCode.NETWORK_ERROR,
            "飞书网络请求失败",
            retryable=True,
        )


def _prepare_converted_blocks(data: Any) -> tuple[dict[str, Block], list[str]]:
    """在创建 Wiki 节点之前检查 Markdown 转换结果的块树。"""

    if data is None:
        raise FeishuClientError(
            FeishuErrorCode.SERVICE_UNAVAILABLE,
            "飞书未返回 Markdown 转换结果",
        )
    if getattr(data, "block_id_to_image_urls", None):
        raise FeishuClientError(
            FeishuErrorCode.UNSUPPORTED_TYPE,
            "Markdown 图片需要先上传到飞书，当前写入不支持图片块",
        )

    source_blocks: dict[str, Block] = {}
    for block in getattr(data, "blocks", None) or []:
        block_id = getattr(block, "block_id", None)
        if not block_id or block_id in source_blocks:
            raise FeishuClientError(
                FeishuErrorCode.SERVICE_UNAVAILABLE,
                "Markdown 转换结果包含缺失或重复的 block_id",
            )
        if block.block_type in {23, 27}:  # 文件、图片必须走上传流程。
            raise FeishuClientError(
                FeishuErrorCode.UNSUPPORTED_TYPE,
                "Markdown 转换结果包含文件或图片块，当前写入不支持媒体上传",
            )
        source_blocks[block_id] = block

    first_level_ids = list(getattr(data, "first_level_block_ids", None) or [])
    if not first_level_ids:
        raise FeishuClientError(
            FeishuErrorCode.SERVICE_UNAVAILABLE,
            "Markdown 转换结果没有可写入的正文块",
        )

    seen: set[str] = set()

    def check_tree(block_ids: list[str], ancestors: frozenset[str]) -> None:
        for block_id in block_ids:
            if (
                block_id in ancestors
                or block_id in seen
                or block_id not in source_blocks
            ):
                raise FeishuClientError(
                    FeishuErrorCode.SERVICE_UNAVAILABLE,
                    "Markdown 转换结果的子块关系无效",
                )
            seen.add(block_id)
            block = source_blocks[block_id]
            if block.block_type == 31:
                cell_ids = getattr(block.table, "cells", None) or []
                if not cell_ids:
                    raise FeishuClientError(
                        FeishuErrorCode.SERVICE_UNAVAILABLE,
                        "Markdown 转换结果的表格缺少单元格",
                    )
                check_tree(cell_ids, ancestors | {block_id})
            elif block.children:
                check_tree(block.children, ancestors | {block_id})

    check_tree(first_level_ids, frozenset())
    return source_blocks, first_level_ids


def _table_dimensions(block: Block) -> tuple[int, int]:
    """从 Table 块读取行列数；缺省时尽量用 cells 推断。"""

    table = getattr(block, "table", None)
    if table is None:
        return 0, 0
    prop = getattr(table, "property", None)
    rows = int(getattr(prop, "row_size", None) or 0)
    cols = int(getattr(prop, "column_size", None) or 0)
    if rows > 0 and cols > 0:
        return rows, cols
    cells = getattr(table, "cells", None) or []
    if cols > 0 and cells:
        return max(rows, (len(cells) + cols - 1) // cols), cols
    if rows > 0 and cells:
        inferred_cols = max(1, (len(cells) + rows - 1) // rows)
        return rows, inferred_cols
    return rows, cols


def _block_for_creation(source: Block) -> Block:
    """去掉转换结果中仅供引用的 ID，保留实际内容和样式。"""

    block = deepcopy(source)
    block.block_id = None
    block.parent_id = None
    block.children = None
    block.comment_ids = None
    if block.block_type == 31 and block.table is not None:
        # 表格单元格由飞书在创建表格时生成，这里不能自带 cells。
        block.table.cells = None
        # merge_info 是只读字段，随 convert 返回。插入时会报错，必须清除。
        if block.table.property is not None:
            block.table.property.merge_info = None
            _clamp_table_property_for_create(block.table.property)
    return block


def _clamp_table_property_for_create(prop: Any) -> None:
    """把创建 Table 的行列裁到飞书单次上限，超出部分后续再扩容。"""

    row_size = getattr(prop, "row_size", None)
    column_size = getattr(prop, "column_size", None)
    if isinstance(row_size, int) and row_size > _MAX_TABLE_CREATE_ROWS:
        prop.row_size = _MAX_TABLE_CREATE_ROWS
    if isinstance(column_size, int) and column_size > _MAX_TABLE_CREATE_COLS:
        prop.column_size = _MAX_TABLE_CREATE_COLS
    widths = getattr(prop, "column_width", None)
    final_cols = getattr(prop, "column_size", None)
    if (
        isinstance(widths, list)
        and isinstance(final_cols, int)
        and final_cols >= 0
        and len(widths) > final_cols
    ):
        prop.column_width = widths[:final_cols]

def extract_feishu_token(value: str) -> str:
    """从 URL 或裸 token 中提取飞书文档/Wiki token。"""

    cleaned = value.strip()
    if not cleaned:
        raise FeishuClientError(
            FeishuErrorCode.INVALID_ARGUMENT,
            "token 或 URL 不能为空",
        )

    match = _URL_TOKEN_RE.search(cleaned)
    if match:
        return match.group(1)

    # 去掉 query / fragment 后再判断裸 token。
    bare = cleaned.split("?", 1)[0].split("#", 1)[0].strip()
    if _BARE_TOKEN_RE.fullmatch(bare):
        return bare

    raise FeishuClientError(
        FeishuErrorCode.INVALID_ARGUMENT,
        "无法从输入中解析飞书文档 token，请传入 wiki/docx 链接或 token",
    )


def extract_bitable_table_id(token_or_url: str) -> str | None:
    """从多维表格链接的 query/fragment 中提取 table_id（若有）。"""

    match = _TABLE_ID_IN_URL_RE.search(token_or_url or "")
    if match:
        return match.group(1)
    return None


def _sanitize_bitable_fields(fields: Any) -> dict[str, object]:
    if not isinstance(fields, dict):
        return {}
    return {
        str(key): _sanitize_bitable_value(value) for key, value in fields.items()
    }


def _sanitize_bitable_value(value: Any) -> object:
    if isinstance(value, dict):
        return {
            str(key): _sanitize_bitable_value(item)
            for key, item in value.items()
            if key not in _BITABLE_SENSITIVE_KEYS
        }
    if isinstance(value, list):
        return [_sanitize_bitable_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _as_optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


def _local_xml_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _slides_xml_to_text(xml_content: str) -> tuple[str, int]:
    """把幻灯片 XML 抽成按页可读文本，供 Agent 使用。"""

    root = ET.fromstring(xml_content)
    slides = root.findall(".//sml:slide", _SLIDES_XML_NS_MAP)
    if not slides:
        slides = [
            node
            for node in root.iter()
            if _local_xml_tag(node.tag) == "slide"
        ]

    pages: list[str] = []
    for index, slide in enumerate(slides, start=1):
        lines = _extract_slide_text_lines(slide)
        body = "\n".join(lines) if lines else "（无文本）"
        pages.append(f"## 第 {index} 页\n{body}")

    if not pages:
        # 非整包 presentation 时，退化为抽取全部段落文本。
        lines = _extract_slide_text_lines(root)
        if lines:
            return "\n".join(lines), 0
        return "", 0
    return "\n\n".join(pages), len(pages)


def _extract_slide_text_lines(node: Element) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for element in node.iter():
        tag = _local_xml_tag(element.tag)
        if tag not in {"p", "title"}:
            continue
        text = " ".join(
            part.strip() for part in element.itertext() if part and part.strip()
        )
        text = re.sub(r"\s+", " ", text).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        lines.append(text)
    return lines


def _strip_highlight(value: str | None) -> str | None:
    if value is None:
        return None
    return _HIGHLIGHT_RE.sub("", value)


def _guess_url(node_token: str | None, obj_type: str | None) -> str | None:
    if not node_token:
        return None
    kind = (obj_type or "docx").lower()
    if kind == "slides":
        return f"https://transsioner.feishu.cn/wiki/{node_token}"
    if kind in {"sheet", "bitable"}:
        # Wiki 内嵌表格仍可用 wiki token 打开。
        return f"https://transsioner.feishu.cn/wiki/{node_token}"
    if kind == "docx" or kind == "doc":
        # 优先给 wiki 链接；若其实是云空间 docx，fetch 仍可用 obj_token。
        return f"https://transsioner.feishu.cn/wiki/{node_token}"
    return f"https://transsioner.feishu.cn/wiki/{node_token}"
