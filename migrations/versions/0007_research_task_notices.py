"""Persist incoming Feishu record notifications.

Revision ID: 0007_research_task_notices
Revises: 0006_research_task_runs
"""
import sqlalchemy as sa
from alembic import op

revision = "0007_research_task_notices"
down_revision = "0006_research_task_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_task_notices",
        sa.Column("record_id", sa.String(128), nullable=False),
        sa.Column("generation", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("record_id"),
    )


def downgrade():
    op.drop_table("research_task_notices")
