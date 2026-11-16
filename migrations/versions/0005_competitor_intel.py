"""Create the competitor intel library table.

Revision ID: 0005_competitor_intel
Revises: 0004_deeplink_inferred_destination
Create Date: 2026-10-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0005_competitor_intel"
down_revision: str | None = "0004_deeplink_inferred_destination"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "competitor_intel",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("package_name", sa.String(length=255), nullable=False),
        sa.Column("app_label", sa.String(length=255), nullable=True),
        sa.Column(
            "vendor",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "capability",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column(
            "source_type",
            sa.String(length=32),
            nullable=False,
            server_default="public_info",
        ),
        sa.Column("confidence", sa.String(length=16), nullable=True),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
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
            "vendor",
            "capability",
            name="uq_competitor_intel",
        ),
    )
    op.create_index(
        "idx_competitor_intel_package",
        "competitor_intel",
        ["package_name"],
    )
    op.create_index(
        "idx_competitor_intel_updated",
        "competitor_intel",
        ["updated_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_competitor_intel_updated", table_name="competitor_intel")
    op.drop_index("idx_competitor_intel_package", table_name="competitor_intel")
    op.drop_table("competitor_intel")
