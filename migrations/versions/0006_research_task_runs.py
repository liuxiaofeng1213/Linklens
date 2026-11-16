"""Create the persistent research task queue and execution history.

Revision ID: 0006_research_task_runs
Revises: 0005_competitor_intel
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0006_research_task_runs"
down_revision: str | None = "0005_competitor_intel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_task_runs",
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=128), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("phase", sa.String(length=16), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("agent_thread_id", sa.String(length=255), nullable=True),
        sa.Column("agent_turn_id", sa.String(length=255), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("writeback_progress", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'writing', 'completed', "
            "'partial', 'failed', 'interrupted')",
            name="ck_research_task_runs_status",
        ),
        sa.CheckConstraint(
            "phase IN ('queued', 'analysis', 'writeback', 'finalize', 'finished')",
            name="ck_research_task_runs_phase",
        ),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index(
        "idx_research_task_runs_queue", "research_task_runs", ["status", "created_at"]
    )
    op.create_index(
        "idx_research_task_runs_history", "research_task_runs", ["record_id", "created_at"]
    )
    op.create_index(
        "idx_research_task_runs_lease", "research_task_runs", ["status", "lease_expires_at"]
    )
    op.create_index(
        "uq_research_task_runs_active_record",
        "research_task_runs",
        ["record_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('queued', 'running', 'writing')"),
    )


def downgrade() -> None:
    op.drop_index("uq_research_task_runs_active_record", table_name="research_task_runs")
    op.drop_index("idx_research_task_runs_lease", table_name="research_task_runs")
    op.drop_index("idx_research_task_runs_history", table_name="research_task_runs")
    op.drop_index("idx_research_task_runs_queue", table_name="research_task_runs")
    op.drop_table("research_task_runs")
