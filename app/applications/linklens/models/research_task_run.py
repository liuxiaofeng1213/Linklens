from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.applications.linklens.infra.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ResearchTaskRun(Base):
    """飞书任务的一轮执行；同一行保留历史，最多一轮处于活动状态。

    领取和心跳更新由服务层使用事务及领取标识校验完成。
    JSON 字段更新时应赋予新对象，避免原地修改未被 ORM 检测。
    """

    __tablename__ = "research_task_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'writing', 'completed', "
            "'partial', 'failed', 'interrupted')",
            name="ck_research_task_runs_status",
        ),
        CheckConstraint(
            "phase IN ('queued', 'analysis', 'writeback', 'finalize', 'finished')",
            name="ck_research_task_runs_phase",
        ),
        Index("idx_research_task_runs_queue", "status", "created_at"),
        Index("idx_research_task_runs_history", "record_id", "created_at"),
        Index("idx_research_task_runs_lease", "status", "lease_expires_at"),
        # 终态记录不参与唯一性检查，允许同一行产生多轮历史。
        # 当前数据库为 SQLite；活动状态变更也受此约束保护。
        Index(
            "uq_research_task_runs_active_record",
            "record_id",
            unique=True,
            sqlite_where=text("status IN ('queued', 'running', 'writing')"),
        ),
    )

    run_id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    record_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # 输入快照
    input_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    # 状态（目前仅允许：queued、running、writing、completed、partial、failed、interrupted）
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued"
    )
    # 阶段（目前仅允许：queued、analysis、writeback、finalize、finished）
    phase: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued"
    )
    worker_id: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    agent_thread_id: Mapped[str | None] = mapped_column(String(255))
    agent_turn_id: Mapped[str | None] = mapped_column(String(255))
    result: Mapped[dict | None] = mapped_column(JSON)
    # 保存业务键、飞书记录 ID 及状态写回进度；具体结构由写回服务定义。
    writeback_progress: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict
    )
    error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )
