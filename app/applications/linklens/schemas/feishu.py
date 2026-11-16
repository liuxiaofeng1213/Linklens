"""飞书文档 MCP 工具的数据定义。

本模块不发起网络请求、不读写文件、不加载配置。
"""

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FeishuErrorCode(str, Enum):
    """稳定错误码，调用方据此区分失败原因。"""

    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    AUTH_FAILED = "AUTH_FAILED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    NOT_FOUND = "NOT_FOUND"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    NETWORK_ERROR = "NETWORK_ERROR"
    TIMEOUT = "TIMEOUT"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class FeishuError(BaseModel):
    """面向调用方的错误，不携带凭据和原始 HTTP 响应。"""

    code: FeishuErrorCode
    message: str
    retryable: bool = False


class FeishuSearchHit(BaseModel):
    """单条搜索命中。"""

    model_config = ConfigDict(frozen=True)

    title: str
    url: str | None = None
    token: str | None = None
    entity_type: str | None = None
    doc_type: str | None = None
    owner_name: str | None = None
    summary: str | None = None


class FeishuSearchResult(BaseModel):
    """文档搜索工具统一返回结构。"""

    status: Literal["success", "error"]
    query: str | None = None
    total: int | None = None
    has_more: bool = False
    page_token: str | None = None
    hits: list[FeishuSearchHit] = Field(default_factory=list)
    error: FeishuError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "FeishuSearchResult":
        if self.status == "success":
            if self.error is not None:
                raise ValueError("成功结果不能包含 error")
        elif self.error is None:
            raise ValueError("失败结果必须包含 error")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        query: str | None = None,
        retryable: bool = False,
    ) -> "FeishuSearchResult":
        return cls(
            status="error",
            query=query,
            error=FeishuError(code=code, message=message, retryable=retryable),
        )


class FeishuWikiNode(BaseModel):
    """Wiki 目录中的一个子节点。"""

    model_config = ConfigDict(frozen=True)

    title: str
    node_token: str
    obj_token: str | None = None
    obj_type: str | None = None
    has_child: bool = False
    url: str | None = None


class FeishuWikiChildrenResult(BaseModel):
    """列出 Wiki 子节点的统一返回结构。"""

    status: Literal["success", "error"]
    parent_title: str | None = None
    parent_node_token: str | None = None
    space_id: str | None = None
    has_more: bool = False
    page_token: str | None = None
    children: list[FeishuWikiNode] = Field(default_factory=list)
    error: FeishuError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "FeishuWikiChildrenResult":
        if self.status == "success":
            if self.error is not None:
                raise ValueError("成功结果不能包含 error")
        elif self.error is None:
            raise ValueError("失败结果必须包含 error")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "FeishuWikiChildrenResult":
        return cls(
            status="error",
            error=FeishuError(code=code, message=message, retryable=retryable),
        )


class FeishuDocContentResult(BaseModel):
    """读取文档正文的统一返回结构。"""

    status: Literal["success", "error"]
    title: str | None = None
    url: str | None = None
    node_token: str | None = None
    obj_token: str | None = None
    obj_type: str | None = None
    content: str | None = None
    truncated: bool = False
    error: FeishuError | None = None

    # 检查结果是否符合预期
    @model_validator(mode="after")
    def check_status(self) -> "FeishuDocContentResult":
        if self.status == "success":
            if self.error is not None or self.content is None:
                raise ValueError("成功结果必须包含 content，且不能包含 error")
        elif self.error is None or self.content is not None:
            raise ValueError("失败结果必须包含 error，且不能包含 content")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "FeishuDocContentResult":
        return cls(
            status="error",
            error=FeishuError(code=code, message=message, retryable=retryable),
        )


class FeishuSlidesContentResult(BaseModel):
    """读取飞书幻灯片文本内容的统一返回结构。"""

    status: Literal["success", "error"]
    title: str | None = None
    url: str | None = None
    presentation_id: str | None = None
    revision_id: int | None = None
    slide_count: int | None = None
    content: str | None = None
    truncated: bool = False
    error: FeishuError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "FeishuSlidesContentResult":
        if self.status == "success":
            if self.error is not None or self.content is None:
                raise ValueError("成功结果必须包含 content，且不能包含 error")
        elif self.error is None or self.content is not None:
            raise ValueError("失败结果必须包含 error，且不能包含 content")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "FeishuSlidesContentResult":
        return cls(
            status="error",
            error=FeishuError(code=code, message=message, retryable=retryable),
        )


class FeishuCreateDocResult(BaseModel):
    """创建飞书 Wiki 云文档的统一返回结构。"""

    status: Literal["success", "error"]
    title: str | None = None
    url: str | None = None
    node_token: str | None = None
    document_id: str | None = None
    error: FeishuError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "FeishuCreateDocResult":
        if self.status == "success":
            if self.error is not None or not all(
                (self.title, self.url, self.node_token, self.document_id)
            ):
                raise ValueError("成功结果必须包含文档标题、链接和标识，且不能包含 error")
        elif self.error is None:
            raise ValueError("失败结果必须包含 error")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "FeishuCreateDocResult":
        return cls(
            status="error",
            error=FeishuError(code=code, message=message, retryable=retryable),
        )


class FeishuBitableTable(BaseModel):
    """多维表格中的一张数据表。"""

    model_config = ConfigDict(frozen=True)

    table_id: str
    name: str


class FeishuBitableTablesResult(BaseModel):
    """列出多维表格内数据表的统一返回结构。"""

    status: Literal["success", "error"]
    title: str | None = None
    url: str | None = None
    app_token: str | None = None
    tables: list[FeishuBitableTable] = Field(default_factory=list)
    error: FeishuError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "FeishuBitableTablesResult":
        if self.status == "success":
            if self.error is not None:
                raise ValueError("成功结果不能包含 error")
        elif self.error is None:
            raise ValueError("失败结果必须包含 error")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "FeishuBitableTablesResult":
        return cls(
            status="error",
            error=FeishuError(code=code, message=message, retryable=retryable),
        )


class FeishuBitableRecord(BaseModel):
    """多维表格中的一行记录（字段已脱敏，不含邮箱/open_id）。"""

    model_config = ConfigDict(frozen=True)

    record_id: str
    fields: dict[str, object] = Field(default_factory=dict)
    last_modified_time: int | None = None


class FeishuBitableRecordsResult(BaseModel):
    """读取多维表格记录的统一返回结构。"""

    status: Literal["success", "error"]
    title: str | None = None
    url: str | None = None
    app_token: str | None = None
    table_id: str | None = None
    total: int | None = None
    truncated: bool = False
    records: list[FeishuBitableRecord] = Field(default_factory=list)
    error: FeishuError | None = None

    @model_validator(mode="after")
    def check_status(self) -> "FeishuBitableRecordsResult":
        if self.status == "success":
            if self.error is not None or self.total is None:
                raise ValueError("成功结果必须包含 total，且不能包含 error")
        elif self.error is None:
            raise ValueError("失败结果必须包含 error")
        return self

    @classmethod
    def failure(
        cls,
        code: FeishuErrorCode,
        message: str,
        *,
        retryable: bool = False,
    ) -> "FeishuBitableRecordsResult":
        return cls(
            status="error",
            error=FeishuError(code=code, message=message, retryable=retryable),
        )
