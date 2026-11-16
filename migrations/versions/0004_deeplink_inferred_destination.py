"""Add inferred_destination column to deeplinks.

Revision ID: 0004_deeplink_inferred_destination
Revises: 0003_deeplinks
Create Date: 2026-10-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0004_deeplink_inferred_destination"
down_revision: str | None = "0003_deeplinks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deeplinks",
        sa.Column("inferred_destination", sa.String(length=512), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("deeplinks", "inferred_destination")
