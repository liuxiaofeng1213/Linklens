"""Harness-only SQLAlchemy Core schema; tables are created by Alembic."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


metadata = sa.MetaData()

agent_sessions = sa.Table(
    "agent_sessions", metadata,
    sa.Column("id", UUID(as_uuid=False), nullable=False),
    sa.Column("revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.Column("last_seq", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.PrimaryKeyConstraint("id", name="pk_agent_sessions"),
    sa.CheckConstraint("revision >= 0", name="ck_agent_sessions_revision"),
    sa.CheckConstraint("last_seq >= 0", name="ck_agent_sessions_last_seq"),
)

agent_messages = sa.Table(
    "agent_messages", metadata,
    sa.Column("id", UUID(as_uuid=False), nullable=False),
    sa.Column("session_id", UUID(as_uuid=False), nullable=False),
    sa.Column("seq", sa.BigInteger, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_agent_messages"),
    sa.ForeignKeyConstraint(
        ["session_id"], ["agent_sessions.id"], name="fk_agent_messages_session",
    ),
    sa.UniqueConstraint("session_id", "seq", name="uq_agent_messages_session_seq"),
    sa.CheckConstraint("seq > 0", name="ck_agent_messages_seq"),
)
