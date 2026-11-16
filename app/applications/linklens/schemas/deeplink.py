"""Deeplink 库的数据定义。

包含两类结构：
- 结构化分析结果；
- 对外 API 响应。

本模块不发起网络请求、不读写文件、不访问数据库。
"""

from __future__ import annotations

from datetime import datetime

from app.applications.linklens.schemas.bitable import BitableRecordSource, BitableReadMetadata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.applications.linklens.schemas.deeplink_infer import (
    infer_destination,
    is_placeholder_destination,
)


PackageName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$",
        max_length=255,
    ),
]

SourceType = Literal["static_manifest", "static_code", "verified"]
Confidence = Literal["confirmed", "inferred"]
AnalysisDepth = Literal["expanded", "discovered"]

# 证据强度排序，用于 upsert 时就高合并。
SOURCE_TYPE_RANK: dict[str, int] = {
    "static_manifest": 0,
    "static_code": 1,
    "verified": 2,
}


def fallback_destination(
    *,
    path_pattern: str,
    host: str,
    component: str | None,
) -> str:
    """没有 inferred_destination 时的兜底推断。

    把 path/host/组件名翻译成中文业务含义（如 miniapp-food → 外卖点餐小程序页），
    而不是复述英文 slug。带「（推测）」标记，不代表已确认；更准确的判断仍可由 AI 覆盖。
    """

    return infer_destination(
        path_pattern=path_pattern,
        host=host,
        component=component,
    )


class DeeplinkParam(BaseModel):
    """单个 Deeplink 参数的静态分析结果。"""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=128)
    required: bool | None = None
    meaning: str | None = Field(default=None, max_length=512)
    evidence: str | None = Field(default=None, max_length=1024)


class DeeplinkEntry(BaseModel):
    """一条 Deeplink 入口的采集产物。"""

    model_config = ConfigDict(extra="ignore")

    scheme: str = Field(min_length=1, max_length=255)
    host: str = Field(default="", max_length=255)
    path_pattern: str = Field(default="", max_length=512)
    component: str | None = Field(default=None, max_length=512)
    exported: bool | None = None
    enabled: bool | None = None
    permission: str | None = Field(default=None, max_length=255)
    intent_conditions: list[dict] | None = None
    params: list[DeeplinkParam] = Field(default_factory=list)
    target_action: str | None = Field(default=None, max_length=512)
    # AI 粗略推测的跳转界面（结合 scheme/host/path 与 App 业务）；仅为推测。
    inferred_destination: str | None = Field(default=None, max_length=512)
    note: str | None = Field(default=None, max_length=4096)
    source_type: SourceType = "static_manifest"
    confidence: Confidence | None = None
    analysis_depth: AnalysisDepth | None = None

    @field_validator("scheme", "host", "path_pattern")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _ensure_inferred_destination(self) -> "DeeplinkEntry":
        """保证每条入库 Deeplink 都有中文业务推断；旧的英文复述占位一并替换。"""

        if is_placeholder_destination(self.inferred_destination):
            self.inferred_destination = fallback_destination(
                path_pattern=self.path_pattern,
                host=self.host,
                component=self.component,
            )
        return self

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence(cls, value: object) -> object:
        """兼容产物里的 high/medium/low 等写法，规范到 confirmed/inferred。

        模型容易写成置信度等级词；这里做容错映射，无法识别的值丢弃为 None，
        避免整条产物因枚举不符而无法入库。
        """

        if value is None:
            return None
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"confirmed", "high"}:
                return "confirmed"
            if normalized in {"inferred", "medium", "low"}:
                return "inferred"
            return None
        return value

    @field_validator("intent_conditions", mode="before")
    @classmethod
    def _coerce_intent_conditions(cls, value: object) -> object:
        """兼容把 intent_conditions 写成字符串数组的产物。

        规范形态是对象数组 ``[{"actions"/"categories"/"data": ...}]``。若收到
        ``["android.intent.action.VIEW", ...]`` 这类字符串列表，按前缀归类成
        actions / categories，包成单个 dict，保证能通过 list[dict] 校验且不丢信息。
        """

        if not isinstance(value, list) or not value:
            return value
        if all(isinstance(item, dict) for item in value):
            return value

        actions: list[str] = []
        categories: list[str] = []
        others: list[str] = []
        for item in value:
            if not isinstance(item, str):
                # 混入非字符串时放弃容错，交回原值让校验按原规则处理。
                return value
            text = item.strip()
            if not text:
                continue
            if ".category." in text or text.endswith("CATEGORY"):
                categories.append(text)
            elif ".action." in text:
                actions.append(text)
            else:
                others.append(text)

        condition: dict[str, list[str]] = {}
        if actions:
            condition["actions"] = actions
        if categories:
            condition["categories"] = categories
        if others:
            condition["raw"] = others
        return [condition] if condition else None


class DeeplinkArtifact(BaseModel):
    """按 App 组织的 Deeplink 结构化分析结果。"""

    model_config = ConfigDict(extra="ignore")

    package_name: PackageName
    app_label: str | None = Field(default=None, max_length=255)
    entries: list[DeeplinkEntry] = Field(default_factory=list)


class DeeplinkResponse(BitableRecordSource):
    """对外返回的单条 Deeplink 记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    uri: str | None = None
    package_name: str
    app_label: str | None
    scheme: str
    host: str
    path_pattern: str
    component: str | None
    exported: bool | None
    enabled: bool | None
    permission: str | None
    intent_conditions: list | None
    params: list | None
    target_action: str | None
    inferred_destination: str | None
    note: str | None
    source_type: str | None
    confidence: str | None
    analysis_depth: str | None
    first_seen_conversation_id: str | None
    created_at: datetime | None
    updated_at: datetime | None

    @model_validator(mode="after")
    def _refresh_placeholder_destination(self) -> "DeeplinkResponse":
        """列表展示时把旧的「xxx 相关页面」机械复述替换成中文业务含义。"""

        if self.record_url is None and is_placeholder_destination(self.inferred_destination):
            self.inferred_destination = infer_destination(
                path_pattern=self.path_pattern,
                host=self.host,
                component=self.component,
            )
        return self


class DeeplinkAppFacet(BaseModel):
    """按 App（包名）聚合的统计，供筛选器与概览使用。"""

    package_name: str
    app_label: str | None
    deeplink_count: int


class DeeplinkAppsResponse(BitableReadMetadata):
    """Deeplink 库的 App 维度汇总。"""

    total_deeplinks: int
    total_apps: int
    apps: list[DeeplinkAppFacet]
    schemes: list[str] = Field(default_factory=list)


class DeeplinkListResponse(BitableReadMetadata):
    """Deeplink 列表及分页信息。"""

    total: int
    page: int
    page_size: int
    items: list[DeeplinkResponse]
    overview: DeeplinkAppsResponse | None = None
