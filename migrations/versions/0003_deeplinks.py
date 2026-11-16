"""Create the deeplinks library table.

Revision ID: 0003_deeplinks
Revises: 0002_conversation_title
Create Date: 2026-10-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0003_deeplinks"
down_revision: str | None = "0002_conversation_title"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deeplinks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("package_name", sa.String(length=255), nullable=False),
        sa.Column("app_label", sa.String(length=255), nullable=True),
        sa.Column("scheme", sa.String(length=255), nullable=False),
        sa.Column(
            "host",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "path_pattern",
            sa.String(length=512),
            nullable=False,
            server_default="",
        ),
        sa.Column("component", sa.String(length=512), nullable=True),
        sa.Column("exported", sa.Boolean(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("permission", sa.String(length=255), nullable=True),
        sa.Column("intent_conditions", sa.JSON(), nullable=True),
        sa.Column("params", sa.JSON(), nullable=True),
        sa.Column("target_action", sa.String(length=512), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "source_type",
            sa.String(length=32),
            nullable=False,
            server_default="static_manifest",
        ),
        sa.Column("confidence", sa.String(length=16), nullable=True),
        sa.Column("analysis_depth", sa.String(length=32), nullable=True),
        sa.Column(
            "first_seen_owner_user_id",
            sa.String(length=36),
            nullable=True,
        ),
        sa.Column(
            "first_seen_conversation_id",
            sa.String(length=36),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "package_name",
            "scheme",
            "host",
            "path_pattern",
            name="uq_deeplinks_uri",
        ),
    )
    op.create_index(
        "idx_deeplinks_package",
        "deeplinks",
        ["package_name"],
    )
    op.create_index(
        "idx_deeplinks_updated",
        "deeplinks",
        ["updated_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_deeplinks_updated", table_name="deeplinks")
    op.drop_index("idx_deeplinks_package", table_name="deeplinks")
    op.drop_table("deeplinks")
