"""Add persisted titles and update times to conversations.

Revision ID: 0002_conversation_title
Revises: 0001_initial
Create Date: 2026-09-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0002_conversation_title"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("title", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE conversations SET updated_at = created_at "
        "WHERE updated_at IS NULL"
    )

    with op.batch_alter_table("conversations") as batch_op:
        batch_op.alter_column(
            "updated_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )
        batch_op.drop_index("idx_conversations_owner_created")
        batch_op.create_index(
            "idx_conversations_owner_updated",
            ["owner_user_id", "updated_at"],
        )


def downgrade() -> None:
    with op.batch_alter_table("conversations") as batch_op:
        batch_op.drop_index("idx_conversations_owner_updated")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("title")
        batch_op.create_index(
            "idx_conversations_owner_created",
            ["owner_user_id", "created_at"],
        )
