from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.applications.linklens.infra.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CompetitorIntel(Base):
    """调研中沉淀下来的友商/OEM 合作情报，按包名归集成全局库。

    一条记录 = 「某 App 与某友商/OEM 在某能力上的合作」。去重键为
    ``(package_name, vendor, capability)``；vendor / capability 缺失时统一以空字符串
    入库，保证 SQLite 下唯一约束可靠生效（多个 NULL 会被视为互不相同）。
    """

    __tablename__ = "competitor_intel"
    __table_args__ = (
        UniqueConstraint(
            "package_name",
            "vendor",
            "capability",
            name="uq_competitor_intel",
        ),
        Index("idx_competitor_intel_package", "package_name"),
        Index("idx_competitor_intel_updated", "updated_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    # 归集主键：包名。app_label 仅作展示。
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    app_label: Mapped[str | None] = mapped_column(String(255))

    # 合作三要素：友商/OEM + 合作能力；缺失以 "" 入库。
    vendor: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    capability: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    # 合作内容与状态。
    description: Mapped[str | None] = mapped_column(Text)
    # rumored / in_progress / integrated / launched / deprecated（自由文本 + 建议词表）。
    status: Mapped[str | None] = mapped_column(String(32))

    # 证据强度：public_info < static_code < verified。
    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="public_info",
    )
    # confirmed / inferred。
    confidence: Mapped[str | None] = mapped_column(String(16))
    # 证据链接（公开报道、文档、商店页等）。
    source_url: Mapped[str | None] = mapped_column(String(1024))
    note: Mapped[str | None] = mapped_column(Text)

    # 溯源：首次发现的用户与会话（不设外键，会话删除后仍保留库条目）。
    first_seen_owner_user_id: Mapped[str | None] = mapped_column(String(36))
    first_seen_conversation_id: Mapped[str | None] = mapped_column(String(36))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )
