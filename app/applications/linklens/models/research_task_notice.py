"""长连接通知的持久化待检查行；不存储任务正文。"""

from datetime import datetime, timezone
from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column
from app.applications.linklens.infra.database import Base


class ResearchTaskNotice(Base):
    __tablename__ = "research_task_notices"

    record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    generation: Mapped[str] = mapped_column(String(36), nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
