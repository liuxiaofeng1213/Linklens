from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.applications.linklens.infra.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """LinkLens 用户及其外部身份映射。"""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint(
            "auth_provider",
            "external_subject",
            name="uq_users_provider_subject",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    auth_provider: Mapped[str] = mapped_column(String(50), nullable=False)
    external_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    employee_no: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))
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

    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    conversations: Mapped[list[Conversation]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )


from app.applications.linklens.models.conversation import Conversation  # noqa: E402
from app.applications.linklens.models.user_session import UserSession  # noqa: E402
