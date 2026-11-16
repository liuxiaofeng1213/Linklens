"""友商情报库的数据定义。

包含两类结构：
- 结构化分析结果；
- 对外 API 响应。

本模块不发起网络请求、不读写文件、不访问数据库。
"""

from __future__ import annotations

from datetime import datetime

from app.applications.linklens.schemas.bitable import BitableRecordSource, BitableReadMetadata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


PackageName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$",
        max_length=255,
    ),
]

SourceType = Literal["public_info", "static_code", "verified"]
Confidence = Literal["confirmed", "inferred"]
# 合作状态建议词表；入库为自由文本，仅做容错归一。
Status = Literal[
    "rumored",
    "in_progress",
    "integrated",
    "launched",
    "deprecated",
]

# 证据强度排序，用于 upsert 时就高合并。
SOURCE_TYPE_RANK: dict[str, int] = {
    "public_info": 0,
    "static_code": 1,
    "verified": 2,
}


class CompetitorIntelEntry(BaseModel):
    """一条友商/OEM 合作情报的采集产物。"""

    model_config = ConfigDict(extra="ignore")

    vendor: str = Field(default="", max_length=255)
    capability: str = Field(default="", max_length=255)
    description: str | None = Field(default=None, max_length=4096)
    status: str | None = Field(default=None, max_length=32)
    source_type: SourceType = "public_info"
    confidence: Confidence | None = None
    source_url: str | None = Field(default=None, max_length=1024)
    note: str | None = Field(default=None, max_length=4096)

    @field_validator("vendor", "capability")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence(cls, value: object) -> object:
        """兼容产物里的 high/medium/low 等写法，规范到 confirmed/inferred。

        模型容易写成置信度等级词；无法识别的值丢弃为 None，避免整条产物因枚举
        不符而无法入库。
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

    @field_validator("status", mode="before")
    @classmethod
    def _coerce_status(cls, value: object) -> object:
        """把常见中文 / 近义状态归一到建议词表；无法识别时保留原值（截断）。"""

        if value is None:
            return None
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return None
        normalized = text.lower()
        mapping = {
            "rumored": {"rumored", "rumor", "传闻", "传言", "疑似"},
            "in_progress": {"in_progress", "in progress", "合作中", "洽谈", "推进中"},
            "integrated": {"integrated", "已接入", "接入", "已集成", "集成"},
            "launched": {"launched", "已上线", "上线", "已发布", "released"},
            "deprecated": {"deprecated", "已下线", "下线", "弃用", "停止"},
        }
        for canonical, aliases in mapping.items():
            if normalized in aliases or text in aliases:
                return canonical
        return text[:32]


class CompetitorIntelArtifact(BaseModel):
    """按 App 组织的友商合作结构化分析结果。"""

    model_config = ConfigDict(extra="ignore")

    package_name: PackageName
    app_label: str | None = Field(default=None, max_length=255)
    entries: list[CompetitorIntelEntry] = Field(default_factory=list)


class CompetitorIntelResponse(BitableRecordSource):
    """对外返回的单条友商情报记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    package_name: str
    app_label: str | None
    vendor: str
    capability: str
    description: str | None
    status: str | None
    source_type: str | None
    confidence: str | None
    source_url: str | None
    note: str | None
    first_seen_conversation_id: str | None
    created_at: datetime | None
    updated_at: datetime | None


class CompetitorIntelAppFacet(BaseModel):
    """按 App（包名）聚合的统计，供筛选器与概览使用。"""

    package_name: str
    app_label: str | None
    intel_count: int


class CompetitorIntelAppsResponse(BitableReadMetadata):
    """友商情报库的 App 维度汇总。"""

    total_intel: int
    total_apps: int
    total_vendors: int
    apps: list[CompetitorIntelAppFacet]
    vendors: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)


class CompetitorIntelListResponse(BitableReadMetadata):
    """友商情报列表及分页信息。"""

    total: int
    page: int
    page_size: int
    items: list[CompetitorIntelResponse]
    overview: CompetitorIntelAppsResponse | None = None
