"""Create the independent Harness session and message tables."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "0001_agent_sessions"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_sessions",
        sa.Column("id", UUID(as_uuid=False), nullable=False),
        sa.Column("revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("last_seq", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.PrimaryKeyConstraint("id", name="pk_agent_sessions"),
        sa.CheckConstraint("revision >= 0", name="ck_agent_sessions_revision"),
        sa.CheckConstraint("last_seq >= 0", name="ck_agent_sessions_last_seq"),
    )
    op.create_table(
        "agent_messages",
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


def downgrade() -> None:
    op.drop_table("agent_messages")
    op.drop_table("agent_sessions")
