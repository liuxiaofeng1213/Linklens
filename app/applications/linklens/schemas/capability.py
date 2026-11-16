"""能力货架对外返回的数据，不包含飞书人员邮箱及内部鉴权信息。"""

from datetime import datetime

from pydantic import BaseModel, Field


class CapabilityResponse(BaseModel):
    id: str
    name: str
    alias: str = ""
    description: str = ""
    domain: str = "未分类"
    status: str | None = None
    scenarios: str = ""
    opening_time: str | None = None
    owners: list[str] = Field(default_factory=list)
    document_url: str | None = None
    updated_at: datetime | None = None


class CapabilityListResponse(BaseModel):
    items: list[CapabilityResponse]
    total: int
    source_url: str
    synced_at: datetime
