"""接收飞书通知、检查提交状态、复用本地任务队列。"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.sqlite import insert

from app.applications.linklens.integrations.feishu_client import FeishuClientError
from app.applications.linklens.models.research_task_notice import ResearchTaskNotice
from app.applications.linklens.schemas.feishu import FeishuErrorCode
from app.applications.linklens.integrations.feishu_fields import plain_value
from app.applications.linklens.services.research_tasks.task_service import ResearchTaskInputError

_LOGGER = logging.getLogger(__name__)


class ResearchTaskIntake:
    def __init__(self, tasks, feishu, config):
        self.tasks, self.feishu, self.config = tasks, feishu, config
        self.database = tasks.database

    def notify(self, record_ids):
        """同步回调仅持久化行 ID；失败让 SDK 返回失败供飞书重投。"""
        ids = set(record_ids)
        if any(not isinstance(rid, str) or not re.fullmatch(r"rec[A-Za-z0-9_-]+", rid) for rid in ids):
            raise ValueError("记录变更事件包含无效的行 ID")
        with self.database.session() as session:
            session.execute(text("PRAGMA busy_timeout = 1000"))
            for rid in ids:
                values = dict(record_id=rid, generation=str(uuid4()), updated_at=datetime.now(timezone.utc))
                statement = insert(ResearchTaskNotice).values(**values)
                session.execute(statement.on_conflict_do_update(
                    index_elements=["record_id"],
                    set_={"generation": values["generation"], "updated_at": values["updated_at"]},
                ))

    def _pending(self):
        with self.database.session() as session:
            return list(session.scalars(select(ResearchTaskNotice)
                        .order_by(ResearchTaskNotice.updated_at).limit(50)))

    def _finish(self, notice):
        with self.database.session() as session:
            # 新通知可能在远端确认期间到达；下一轮重新检查当前状态。
            session.execute(update(ResearchTaskNotice).where(
                ResearchTaskNotice.record_id == notice.record_id,
                ResearchTaskNotice.generation != notice.generation,
            ).values(run_id=None))
            session.execute(delete(ResearchTaskNotice).where(
                ResearchTaskNotice.record_id == notice.record_id,
                ResearchTaskNotice.generation == notice.generation,
            ))

    async def reconcile(self):
        # 每次只取待提交行；处理并回写后，下次查询会继续返回其余行。
        records = await self.feishu.search_bitable_records(
            self.config.wiki_url, table_id=self.config.task_table_id,
            field_name=self.config.submission_field, contains="待提交",
            operator="is", max_records=50,
        )
        await asyncio.to_thread(self.notify, [record["record_id"] for record in records])

    async def _check(self, notice):
        try:
            record = await self.feishu.get_bitable_record(
                self.config.wiki_url, table_id=self.config.task_table_id,
                record_id=notice.record_id,
            )
        except FeishuClientError as exc:
            if exc.code == FeishuErrorCode.NOT_FOUND:
                await asyncio.to_thread(self._finish, notice)
                return
            raise
        if plain_value(record["fields"].get(self.config.submission_field)) != "待提交":
            await asyncio.to_thread(self._finish, notice)
            return
        fields = {self.config.submission_field: "已受理"}
        try:
            if notice.run_id is None:
                # 在任务入队事务中绑定通知，消除入队后退出的恢复窗口。
                await self.tasks.submit(notice.record_id, bind_notice=True)
        except ResearchTaskInputError as exc:
            fields = {self.config.submission_field: "提交失败", "执行摘要": str(exc)}
        await self.feishu.update_bitable_record(
            self.config.wiki_url, table_id=self.config.task_table_id,
            record_id=notice.record_id, fields=fields,
        )
        actual = await self.feishu.get_bitable_record(
            self.config.wiki_url, table_id=self.config.task_table_id,
            record_id=notice.record_id,
        )
        if plain_value(actual["fields"].get(self.config.submission_field)) != fields[self.config.submission_field]:
            raise ValueError("提交状态读回不一致")
        await asyncio.to_thread(self._finish, notice)

    async def process_pending(self):
        for notice in await asyncio.to_thread(self._pending):
            try:
                await self._check(notice)
            except Exception as exc:
                _LOGGER.warning("任务接收暂未完成，保留通知重试: record_id=%s type=%s",
                                notice.record_id, type(exc).__name__)

    async def run(self, stop):
        next_reconcile = 0.0
        loop = asyncio.get_running_loop()
        while not stop.is_set():
            if loop.time() >= next_reconcile:
                try:
                    await self.reconcile()
                except Exception as exc:
                    _LOGGER.warning("待提交任务补查失败: type=%s", type(exc).__name__)
                next_reconcile = loop.time() + self.config.reconcile_interval_seconds
            try:
                await self.process_pending()
            except Exception as exc:
                _LOGGER.warning("任务接收存储暂不可用: type=%s", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.config.intake_interval_seconds)
            except asyncio.TimeoutError:
                pass
