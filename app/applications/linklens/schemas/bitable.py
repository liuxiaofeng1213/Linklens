"""飞书结果的来源信息；读取时间与记录修改时间分别表达。"""

from datetime import datetime

from pydantic import BaseModel, Field


class TaskRecordLink(BaseModel):
    id: str
    label: str | None = None
    url: str


class BitableRecordSource(BaseModel):
    record_url: str | None = None
    task_records: list[TaskRecordLink] = Field(default_factory=list)


class BitableReadMetadata(BaseModel):
    source_url: str | None = None
    synced_at: datetime | None = None
