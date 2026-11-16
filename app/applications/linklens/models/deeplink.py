from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Index, String, Text, UniqueConstraint
from sqlalchemy.types import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.applications.linklens.infra.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Deeplink(Base):
    """调研 / 逆向任务沉淀下来的 Deeplink 入口，按包名归集成全局库。

    去重键为 ``(package_name, scheme, host, path_pattern)``；host / path_pattern
    缺失时统一以空字符串入库，保证 SQLite 下唯一约束可靠生效（多个 NULL 会被视为
    互不相同）。
    """

    __tablename__ = "deeplinks"
    __table_args__ = (
        UniqueConstraint(
            "package_name",
            "scheme",
            "host",
            "path_pattern",
            name="uq_deeplinks_uri",
        ),
        Index("idx_deeplinks_package", "package_name"),
        Index("idx_deeplinks_updated", "updated_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    # 归集主键：包名。app_label 仅作展示。
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    app_label: Mapped[str | None] = mapped_column(String(255))

    # URI 三要素；host / path_pattern 缺失以 "" 入库。
    scheme: Mapped[str] = mapped_column(String(255), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    path_pattern: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
        default="",
    )

    # Manifest 侧属性。
    component: Mapped[str | None] = mapped_column(String(512))
    exported: Mapped[bool | None] = mapped_column(Boolean)
    enabled: Mapped[bool | None] = mapped_column(Boolean)
    permission: Mapped[str | None] = mapped_column(String(255))
    # 同一入口多条 data 规则的真实组合，形如 [{"scheme","host","path"...}]。
    intent_conditions: Mapped[list | None] = mapped_column(JSON)

    # 深入分析结果。
    # params: [{"name","required","meaning","evidence"}]
    params: Mapped[list | None] = mapped_column(JSON)
    target_action: Mapped[str | None] = mapped_column(String(512))
    # AI 粗略推测的跳转界面（结合 scheme/host/path 与 App 业务）。始终尽量给出，
    # 仅为推测、不代表代码确认；与 target_action（偏代码确认的动作）区分展示。
    inferred_destination: Mapped[str | None] = mapped_column(String(512))
    note: Mapped[str | None] = mapped_column(Text)

    # 证据强度：static_manifest < static_code < verified。
    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="static_manifest",
    )
    # confirmed / inferred。
    confidence: Mapped[str | None] = mapped_column(String(16))
    # expanded（已展开参数）/ discovered（已发现，参数未展开）。
    analysis_depth: Mapped[str | None] = mapped_column(String(32))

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
