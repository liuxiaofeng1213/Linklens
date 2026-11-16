"""研究结果到现有飞书字段的确定性映射及写回核验。"""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.integrations.feishu_fields import plain_value
from app.applications.linklens.integrations.feishu_client import FeishuClient, FeishuClientError
from app.applications.linklens.schemas.research_task import ResearchTaskResult, ResearchTaskSnapshot
from app.applications.linklens.services.research_tasks.task_service import ResearchTaskService


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _related_ids(value: Any) -> list[str]:
    """关联字段按 ID 集合比较，不使用显示文本。"""
    if isinstance(value, dict):
        keys = [key for key in ("link_record_ids", "record_ids") if key in value]
        if not keys:
            raise ValueError("关联字段缺少记录 ID")
        groups = [_related_ids(value[key]) for key in keys]
        if any(group != groups[0] for group in groups):
            raise ValueError("关联字段记录 ID 不一致")
        return groups[0]
    if isinstance(value, list):
        ids = []
        for part in value:
            if isinstance(part, str) and part:
                ids.append(part)
            elif isinstance(part, dict):
                ids.extend(_related_ids(part))
            else:
                raise ValueError("关联字段记录 ID 格式错误")
        return sorted(set(ids))
    raise ValueError("关联字段格式错误")


class ResearchResultService:
    def __init__(
        self, feishu: FeishuClient, tasks: ResearchTaskService,
        config: ResearchTaskSettings,
    ) -> None:
        self.feishu = feishu
        self.tasks = tasks
        self.config = config

    async def _retry(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        for attempt in range(self.config.writeback_retries + 1):
            try:
                return await operation()
            except FeishuClientError as exc:
                if not exc.retryable or attempt == self.config.writeback_retries:
                    raise
                await asyncio.sleep(self.config.writeback_retry_delay_seconds)

    async def set_task_status(
        self, run_id: str, worker_id: str, status: str, summary: str,
    ) -> None:
        run = await asyncio.to_thread(self.tasks.assert_owner, run_id, worker_id)
        fields = {"执行状态": status, "执行摘要": summary[:20_000]}

        async def write_and_read():
            await asyncio.to_thread(self.tasks.assert_owner, run_id, worker_id)
            await self.feishu.update_bitable_record(
                self.config.wiki_url, table_id=self.config.task_table_id,
                record_id=run.record_id, fields=fields,
            )
            actual = await self.feishu.get_bitable_record(
                self.config.wiki_url, table_id=self.config.task_table_id,
                record_id=run.record_id,
            )
            self._verify_fields(actual["fields"], fields)
        await self._retry(write_and_read)

    async def publish(self, run_id: str, worker_id: str) -> tuple[str, str]:
        run = await asyncio.to_thread(self.tasks.assert_owner, run_id, worker_id)
        task = ResearchTaskSnapshot.model_validate(run.input_snapshot)
        result = ResearchTaskResult.model_validate(run.result).validate_for_task(task)
        rows = self._rows(run_id, task, result)
        # 先完整构造和校验映射，避免业务字段错误造成半批写入。
        progress = dict(run.writeback_progress)
        saved = dict(progress.get("records", {}))
        for table_id, key, fields in rows:
            await asyncio.to_thread(self.tasks.assert_owner, run_id, worker_id)
            if key in saved:
                record_id = saved[key]
            else:
                record_id = await self._ensure_record(
                    run_id, worker_id, table_id, key, fields, progress
                )
            # 已确认的 ID 先保存；核验失败也不能丢失已写入的位置。
            saved[key] = record_id
            progress["records"] = dict(saved)
            await asyncio.to_thread(
                self.tasks.update_owned, run_id, worker_id,
                writeback_progress=progress,
            )
            actual = await self._retry(
                lambda: self.feishu.get_bitable_record(
                    self.config.wiki_url, table_id=table_id, record_id=record_id
                )
            )
            self._verify_fields(actual["fields"], fields)

        scopes = [s for s in (result.deeplinks, result.competitor_intel) if s is not None]
        successes = sum(s.status != "failed" for s in scopes)
        final_status = "completed" if successes == len(scopes) else "partial" if successes or rows else "failed"
        details = []
        for name, scope in (("Deeplink", result.deeplinks), ("友商情报", result.competitor_intel)):
            if scope is not None:
                label = {"completed": "完成", "no_findings": "未发现", "failed": "失败"}[scope.status]
                details.append(f"{name}：{label}，{len(scope.entries)} 条；{scope.summary}")
                if scope.error:
                    details.append(f"原因：{scope.error}")
                if scope.limitations:
                    details.append("限制：" + "；".join(scope.limitations))
        summary = f"执行 {run_id}\n{result.summary}\n" + "\n".join(details)
        return final_status, summary

    async def _ensure_record(
        self, run_id: str, worker_id: str, table_id: str, key: str,
        fields: dict, progress: dict,
    ) -> str:
        marker = self._marker(run_id, key)

        def find(records):
            matches = [r for r in records if marker in str(plain_value(r.get("fields", {}).get("备注", "")))]
            if len(matches) > 1:
                raise ValueError("同轮执行存在重复结果标识，需要人工核查")
            return matches[0]["record_id"] if matches else None

        async def search():
            return await self._retry(
                lambda: self.feishu.search_bitable_records(
                    self.config.wiki_url, table_id=table_id,
                    field_name="备注", contains=marker, max_records=2,
                )
            )

        existing = find(await search())
        if existing:
            return existing
        # 飞书要求 UUIDv4；先持久化，进程重启或写回重试仍复用同一 token。
        token_key = f"{table_id}:{key}"
        tokens = dict(progress.get("client_tokens", {}))
        token = tokens.get(token_key)
        if token is None:
            token = str(uuid4())
            tokens[token_key] = token
            progress["client_tokens"] = tokens
            await asyncio.to_thread(
                self.tasks.update_owned, run_id, worker_id,
                writeback_progress=progress,
            )
        for attempt in range(self.config.writeback_retries + 1):
            await asyncio.to_thread(self.tasks.assert_owner, run_id, worker_id)
            try:
                created = await self.feishu.create_bitable_records(
                    self.config.wiki_url, table_id=table_id,
                    records=[fields], client_token=token,
                )
                return created[0]["record_id"]
            except FeishuClientError as exc:
                # 超时或异常响应可能已经写入；先查标识，再决定是否重试。
                refreshed = await search()
                existing = find(refreshed)
                if existing:
                    return existing
                if not exc.retryable or attempt == self.config.writeback_retries:
                    raise
                await asyncio.sleep(self.config.writeback_retry_delay_seconds)
        raise RuntimeError("写回未完成")

    @staticmethod
    def _marker(run_id: str, key: str) -> str:
        return f"[LinkLens执行:{run_id};条目:{key}]"

    def _rows(self, run_id, task, result):
        rows = []
        if result.deeplinks is not None:
            for entry in result.deeplinks.entries:
                identity = ["deeplink", entry.scheme, entry.host, entry.path_pattern]
                fields = {
                    "APP名": task.app_name, "包名": task.package_name,
                    # path_pattern 为匹配规则；此字符串不代表已经验证可启动。
                    "deeplink": f"{entry.scheme}://{entry.host}{entry.path_pattern}",
                    "推测跳转页面": entry.inferred_destination or "",
                    "参数明细": _json([p.model_dump() for p in entry.params]),
                    "对应组件": entry.component or "", "Scheme": entry.scheme,
                    "Host": entry.host, "Path匹配规则": entry.path_pattern,
                    "是否导出": self._bool(entry.exported), "是否启用": self._bool(entry.enabled),
                    "所需权限": entry.permission or "",
                    "Intent匹配条件": _json(entry.intent_conditions or []),
                    "目标动作": entry.target_action or "",
                    "证据类型": {"static_manifest": "Manifest声明", "static_code": "代码线索", "verified": "实机验证"}[entry.source_type],
                    "结论可信性": "已确认" if entry.confidence == "confirmed" else "推测",
                    "分析深度": "已展开参数" if entry.analysis_depth == "expanded" else "已发现",
                    "备注": entry.note or "", "所属任务": [task.record_id],
                }
                rows.append((self.config.deeplink_table_id, identity, fields))
        if result.competitor_intel is not None:
            statuses = {"rumored": "传闻", "in_progress": "合作中", "integrated": "已接入", "launched": "已上线", "deprecated": "已下线"}
            for entry in result.competitor_intel.entries:
                if not entry.vendor or not entry.capability:
                    raise ValueError("友商结果必须提供友商名称和合作能力")
                fields = {
                    "APP名": task.app_name, "包名": task.package_name,
                    "友商/OEM": entry.vendor, "合作能力": entry.capability,
                    "合作内容": entry.description or "",
                    "证据类型": {"public_info": "公开资料", "static_code": "代码线索", "verified": "已验证"}[entry.source_type],
                    "结论可信性": "已确认" if entry.confidence == "confirmed" else "推测",
                    "备注": entry.note or "", "所属任务": [task.record_id],
                }
                if entry.status:
                    if entry.status not in statuses:
                        raise ValueError("友商合作状态不属于飞书现有选项")
                    fields["合作状态"] = statuses[entry.status]
                if entry.source_url:
                    fields["来源链接"] = {"text": "来源", "link": entry.source_url}
                rows.append((self.config.competitor_intel_table_id, ["competitor", entry.vendor, entry.capability], fields))
        unique = {}
        for table_id, identity, fields in rows:
            key = hashlib.sha256(_json(identity).encode("utf-8")).hexdigest()
            fields["备注"] += "\n" + self._marker(run_id, key)
            if key in unique and unique[key][2] != fields:
                raise ValueError("同一业务键存在冲突结果，不能直接写入")
            unique[key] = (table_id, key, fields)
        return list(unique.values())

    @staticmethod
    def _bool(value):
        return "未知" if value is None else "是" if value else "否"

    @staticmethod
    def _verify_fields(actual, expected):
        for name, value in expected.items():
            normalize = _related_ids if name == "所属任务" else plain_value
            if normalize(actual.get(name)) != normalize(value):
                # 飞书可能省略空文本字段。
                if value == "" and actual.get(name) is None:
                    continue
                raise ValueError(f"飞书字段读回不一致：{name}")
