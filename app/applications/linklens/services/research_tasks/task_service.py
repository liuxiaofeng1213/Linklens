"""研究任务提交与查询；不启动 Agent 或写回飞书。"""

from __future__ import annotations

import asyncio
import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.applications.linklens.infra.database import Database
from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient
from app.applications.linklens.models import ResearchTaskRun, ResearchTaskNotice
from app.applications.linklens.schemas.research_task import (
    ResearchTaskResult,
    ResearchTaskSnapshot,
    ResearchTaskStartRequest,
    ResearchTaskStartResponse,
)


_ACTIVE_STATUSES = ("queued", "running", "writing")


class ResearchTaskInputError(ValueError):
    """提交标识或飞书任务字段不符合要求。"""


class ResearchTaskNotFoundError(LookupError):
    """本地不存在指定执行记录。"""


class ResearchTaskStateError(RuntimeError):
    """已有执行数据异常，不能安全恢复。"""


class ResearchTaskLeaseLostError(ResearchTaskStateError):
    """执行者已失去领取权，必须停止执行和写回。"""


class ResearchTaskService:
    def __init__(
        self,
        database: Database,
        feishu_client: FeishuClient,
        config: ResearchTaskSettings,
    ) -> None:
        self.database = database
        self.feishu_client = feishu_client
        self.config = config

    async def submit(self, record_id: str, *, bind_notice: bool = False) -> ResearchTaskStartResponse:
        """读取当前输入并持久化入队；网络请求不占用数据库写事务。"""

        # 1. 校验飞书行 ID 格式（rec...）。
        try:
            request = ResearchTaskStartRequest(record_id=record_id)
        except ValidationError as exc:
            raise ResearchTaskInputError("任务记录 ID 无效") from exc

        # 2. 已有活动执行则直接返回，避免重复打飞书；并发安全由 _enqueue 再查一次保证。
        if bind_notice:
            bound = await asyncio.to_thread(self._notice_submission, request.record_id)
            if bound is not None:
                return bound
        active = await asyncio.to_thread(self._get_active, request.record_id) if not bind_notice else None
        if active is not None:
            return self._response(active)

        # 3. 从飞书任务表读当前行，固化为本地快照（不信任按钮带来的业务字段）。
        record = await self.feishu_client.get_bitable_record(
            self.config.wiki_url,
            table_id=self.config.task_table_id,
            record_id=request.record_id,
        )
        if record.get("record_id") != request.record_id:
            raise ResearchTaskInputError("飞书返回的任务记录 ID 与提交不一致")
        snapshot = self._snapshot(request.record_id, record.get("fields"))

        # 4. 入队：新建 / 复用已完成 / 或将写回失败的一轮改回 queued（见 _enqueue）。
        return await asyncio.to_thread(self._enqueue, snapshot, bind_notice=bind_notice)

    def get_run(self, run_id: str) -> ResearchTaskRun:
        """查询已脱离 Session 的执行记录；异步调用方应在线程中调用。"""

        with self.database.session() as session:
            run = session.get(ResearchTaskRun, run_id)
            if run is None:
                raise ResearchTaskNotFoundError("任务执行记录不存在")
            return run

    def claim_next(self, worker_name: str) -> ResearchTaskRun | None:
        """串行领取最早的排队任务，每次领取生成新的所有权标识。"""

        now = datetime.now(timezone.utc)
        with self.database.session() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            run = session.scalar(
                select(ResearchTaskRun)
                .where(ResearchTaskRun.status == "queued")
                .order_by(ResearchTaskRun.created_at, ResearchTaskRun.run_id)
                .limit(1)
            )
            if run is None:
                return None
            run.worker_id = f"{worker_name[:80]}:{uuid4()}"
            run.status = "writing" if run.phase in ("writeback", "finalize") else "running"
            if run.phase == "queued":
                run.phase = "analysis"
            run.started_at = run.started_at or now
            run.heartbeat_at = now
            run.lease_expires_at = now + timedelta(seconds=self.config.lease_seconds)
            session.flush()
            return run

    def assert_owner(self, run_id: str, worker_id: str) -> ResearchTaskRun:
        with self.database.session() as session:
            run = session.scalar(self._owned_query(run_id, worker_id))
            if run is None:
                raise ResearchTaskLeaseLostError("任务领取权已失效")
            return run

    @staticmethod
    def _owned_query(run_id: str, worker_id: str):
        return select(ResearchTaskRun).where(
            ResearchTaskRun.run_id == run_id,
            ResearchTaskRun.worker_id == worker_id,
            ResearchTaskRun.status.in_(("running", "writing")),
            ResearchTaskRun.lease_expires_at > datetime.now(timezone.utc),
        )

    def heartbeat(self, run_id: str, worker_id: str) -> None:
        now = datetime.now(timezone.utc)
        with self.database.session() as session:
            changed = session.execute(
                update(ResearchTaskRun)
                .where(
                    ResearchTaskRun.run_id == run_id,
                    ResearchTaskRun.worker_id == worker_id,
                    ResearchTaskRun.status.in_(("running", "writing")),
                    ResearchTaskRun.lease_expires_at > now,
                )
                .values(
                    heartbeat_at=now,
                    lease_expires_at=now + timedelta(seconds=self.config.lease_seconds),
                    updated_at=now,
                )
            )
            if changed.rowcount != 1:
                raise ResearchTaskLeaseLostError("任务领取权已失效")

    def update_owned(self, run_id: str, worker_id: str, **values) -> ResearchTaskRun:
        """所有执行状态写入均校验领取权，禁止更改输入和执行标识。"""

        allowed = {
            "status", "phase", "agent_thread_id", "agent_turn_id", "result",
            "writeback_progress", "error",
        }
        if not values.keys() <= allowed:
            raise ValueError("不允许更新该执行字段")
        with self.database.session() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            run = session.scalar(self._owned_query(run_id, worker_id))
            if run is None:
                raise ResearchTaskLeaseLostError("任务领取权已失效")
            for name, value in values.items():
                setattr(run, name, deepcopy(value))
            if run.status not in _ACTIVE_STATUSES:
                run.finished_at = datetime.now(timezone.utc)
                run.worker_id = None
                run.lease_expires_at = None
                run.heartbeat_at = None
            session.flush()
            return run

    def recover_expired(self) -> int:
        """交付阶段恢复队列；分析阶段不盲目重跑，先同步中断状态。"""

        with self.database.session() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            expired = session.scalars(
                select(ResearchTaskRun).where(
                    ResearchTaskRun.status.in_(("running", "writing")),
                    ResearchTaskRun.lease_expires_at <= datetime.now(timezone.utc),
                )
            ).all()
            for run in expired:
                if run.phase not in ("writeback", "finalize"):
                    run.phase = "finalize"
                    run.error = "分析进程中断；请点击按钮重新提交分析"
                    run.writeback_progress = dict(
                        run.writeback_progress, final_status="interrupted"
                    )
                run.status = "queued"
                run.worker_id = None
                run.lease_expires_at = None
                run.heartbeat_at = None
            return len(expired)

    @staticmethod
    def _active(session: Session, record_id: str) -> ResearchTaskRun | None:
        return session.scalar(
            select(ResearchTaskRun).where(
                ResearchTaskRun.record_id == record_id,
                ResearchTaskRun.status.in_(_ACTIVE_STATUSES),
            )
        )

    def _get_active(self, record_id: str) -> ResearchTaskRun | None:
        with self.database.session() as session:
            return self._active(session, record_id)

    def _notice_submission(self, record_id):
        with self.database.session() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            notice = session.get(ResearchTaskNotice, record_id)
            if notice is None:
                raise ResearchTaskStateError("缺少持久化的提交通知")
            run = session.get(ResearchTaskRun, notice.run_id) if notice.run_id else self._active(session, record_id)
            if notice.run_id and run is None:
                raise ResearchTaskStateError("提交通知的执行记录不存在")
            if run is not None:
                notice.run_id = run.run_id
                return self._response(run)
        return None

    def _enqueue(self, snapshot: ResearchTaskSnapshot, *, bind_notice: bool = False) -> ResearchTaskStartResponse:
        normalized = snapshot.model_dump(mode="json", exclude={"record_id"})
        serialized = json.dumps(
            normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        input_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        with self.database.session() as session:
            # 当前使用 SQLite，先取得短写事务，再查询并决定是否创建。
            # 与数据库活动执行唯一索引共同防止并发提交生成重复任务。
            session.execute(text("BEGIN IMMEDIATE"))
            notice = session.get(ResearchTaskNotice, snapshot.record_id) if bind_notice else None
            if bind_notice and notice is None:
                raise ResearchTaskStateError("缺少持久化的提交通知")

            def respond(run):
                if notice is not None:
                    notice.run_id = run.run_id
                return self._response(run)

            if notice is not None and notice.run_id:
                bound = session.get(ResearchTaskRun, notice.run_id)
                if bound is None:
                    raise ResearchTaskStateError("提交通知的执行记录不存在")
                return respond(bound)
            active = self._active(session, snapshot.record_id)
            if active is not None:
                return respond(active)
            latest = session.scalar(
                select(ResearchTaskRun)
                .where(ResearchTaskRun.record_id == snapshot.record_id)
                .order_by(ResearchTaskRun.created_at.desc(), ResearchTaskRun.run_id.desc())
                .limit(1)
            )
            if latest is not None and latest.input_hash == input_hash:
                if latest.status == "completed":
                    return respond(latest)
                if (
                    latest.status in ("failed", "partial", "interrupted")
                    and latest.phase in ("writeback", "finalize")
                    and (latest.phase == "writeback" or latest.result is not None)
                ):
                    # 恢复同一轮交付；保留结果、错误及写回进度供 Worker 核查。
                    try:
                        ResearchTaskResult.model_validate(latest.result).validate_for_task(snapshot)
                    except (ValidationError, ValueError) as exc:
                        raise ResearchTaskStateError("已有分析结果无效，不能仅重试写回") from exc
                    latest.status = "queued"
                    latest.worker_id = None
                    latest.heartbeat_at = None
                    latest.lease_expires_at = None
                    latest.finished_at = None
                    session.flush()
                    return respond(latest)
            run = ResearchTaskRun(
                record_id=snapshot.record_id,
                input_snapshot=snapshot.model_dump(mode="json"),
                input_hash=input_hash,
            )
            session.add(run)
            session.flush()
            response = respond(run)
        # 离开事务提交成功后，才向调用方返回受理结果。
        return response

    @staticmethod
    def _response(run: ResearchTaskRun) -> ResearchTaskStartResponse:
        return ResearchTaskStartResponse(run_id=run.run_id, status=run.status)

    @classmethod
    def _snapshot(cls, record_id: str, fields: object) -> ResearchTaskSnapshot:
        if not isinstance(fields, dict):
            raise ResearchTaskInputError("飞书任务字段必须是字典")
        scopes = fields.get("分析范围")
        if not isinstance(scopes, list) or not all(isinstance(item, str) for item in scopes):
            raise ResearchTaskInputError("分析范围必须使用多选字段中的现有选项")
        try:
            return ResearchTaskSnapshot(
                record_id=record_id,
                app_name=cls._field_text(fields.get("APP名"), "APP名"),
                package_name=cls._field_text(fields.get("包名"), "包名"),
                analysis_scopes=tuple(sorted(item.strip() for item in scopes)),
                requirements=cls._field_text(fields.get("具体要求"), "具体要求"),
            )
        except ValidationError as exc:
            locations = ", ".join(sorted({
                str(e["loc"][0]) if e["loc"] else "任务整体约束"
                for e in exc.errors()
            }))
            raise ResearchTaskInputError(f"任务输入不符合要求：{locations}") from exc

    @staticmethod
    def _field_text(value: object, field_name: str) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, list) and all(
            isinstance(part, dict) and isinstance(part.get("text"), str)
            for part in value
        ):
            return "".join(part["text"] for part in value).strip()
        raise ResearchTaskInputError(f"{field_name} 必须是文本或文本片段数组")
