"""python -m app.applications.linklens.workers.research_tasks：消费按钮提交的本地队列。"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import socket
from copy import deepcopy
from importlib.resources import files
from uuid import uuid4

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import inspect

from app.applications.linklens.agents.codex_agent import CodexTurnInterrupted, TurnControl, execute_codex
from app.applications.linklens.agents.tool_profile import build_linklens_tool_profile
from app.applications.linklens.infra.apk_config import APKSettings, PROJECT_ROOT
from app.applications.linklens.infra.config import settings
from app.applications.linklens.infra.database import Database
from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient
from app.applications.linklens.integrations.feishu_task_events import FeishuTaskEvents
from app.applications.linklens.services.research_tasks.intake_service import ResearchTaskIntake
from app.applications.linklens.schemas import ExecutionContext
from app.applications.linklens.schemas.research_task import ResearchTaskResult, ResearchTaskSnapshot
from app.applications.linklens.services.research_tasks.result_service import ResearchResultService
from app.applications.linklens.services.research_tasks.task_service import ResearchTaskLeaseLostError, ResearchTaskService


_LOGGER = logging.getLogger(__name__)
_FEISHU_STATUS = {
    "completed": "已完成", "partial": "部分完成", "failed": "失败",
    "interrupted": "失败",
}


def agent_output_schema() -> dict:
    """生成网关兼容的输出契约；长度、正则和范围限制由本地模型校验。"""
    schema = deepcopy(ResearchTaskResult.model_json_schema())

    def visit(node):
        if isinstance(node, dict):
            for keyword in (
                "default", "minLength", "maxLength", "pattern",
                "minItems", "maxItems", "minimum", "maximum",
            ):
                node.pop(keyword, None)
            if node.get("type") == "object":
                properties = node.get("properties", {})
                node["additionalProperties"] = False
                node["required"] = list(properties)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(schema)
    return schema


def parse_agent_result(raw: str, task: ResearchTaskSnapshot) -> ResearchTaskResult:
    data = json.loads(raw)
    # 现有业务 Schema 为旧产物提供置信度容错；新研究输出不接受等级词。
    if isinstance(data, dict):
        for scope in (data.get("deeplinks"), data.get("competitor_intel")):
            if isinstance(scope, dict):
                for entry in scope.get("entries", []):
                    if entry.get("confidence") not in (None, "confirmed", "inferred"):
                        raise ValueError("研究结果必须明确区分已确认、推测和未知")
    return ResearchTaskResult.model_validate(data).validate_for_task(task)


async def check_mcp(url: str) -> None:
    """进行真正的 MCP 初始化，而非仅检查端口监听。"""
    async def initialize():
        async with streamable_http_client(url) as streams:
            async with ClientSession(*streams[:2]) as session:
                await session.initialize()
    await asyncio.wait_for(initialize(), timeout=15)


class ResearchWorker:
    def __init__(
        self, tasks: ResearchTaskService, results: ResearchResultService,
        config: ResearchTaskSettings, *, executor=execute_codex,
        tool_profile=None, codex_home=None,
    ) -> None:
        self.tasks = tasks
        self.results = results
        self.config = config
        self.executor = executor
        self.tool_profile = tool_profile or build_linklens_tool_profile()
        self.codex_home = codex_home or settings.codex_home
        self.name = f"{socket.gethostname()[:30]}-{uuid4()}"
        self.stop = asyncio.Event()
        self.control: TurnControl | None = None
        self.instructions = files("app.applications.linklens.agents").joinpath("research_task_prompt.md").read_text(encoding="utf-8")
        self.instructions += (
            "\n\n最终 JSON 的字段、类型和枚举遵守以下 JSON Schema：\n"
            + json.dumps(agent_output_schema(), ensure_ascii=False)
        )

    def request_stop(self) -> None:
        self.stop.set()
        if self.control is not None:
            self.control.request_stop()

    async def _heartbeat(self, run_id, worker_id, control, lost):
        while True:
            await asyncio.sleep(self.config.heartbeat_interval_seconds)
            try:
                await asyncio.to_thread(self.tasks.heartbeat, run_id, worker_id)
            except Exception as exc:
                _LOGGER.warning("Worker 心跳失败，停止当前分析: type=%s", type(exc).__name__)
                lost.set()
                control.request_stop()
                return

    async def process_once(self) -> bool:
        await asyncio.to_thread(self.tasks.recover_expired)
        run = await asyncio.to_thread(self.tasks.claim_next, self.name)
        if run is None:
            return False
        worker_id = run.worker_id
        control = TurnControl()
        self.control = control
        lost = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat(run.run_id, worker_id, control, lost))
        try:
            if run.phase == "analysis":
                await self.results.set_task_status(run.run_id, worker_id, "执行中", f"执行 {run.run_id}：正在分析")
                task = ResearchTaskSnapshot.model_validate(run.input_snapshot)
                context = ExecutionContext(
                    run_id=run.run_id,
                    workspace_dir=self.config.workspace_root / run.run_id,
                    codex_home=self.codex_home / "research-tasks" / run.run_id,
                )
                context.workspace_dir.mkdir(parents=True, exist_ok=True)
                prompt = (
                    "分析以下任务数据，遵守专用研究指令并返回结构化结果：\n"
                    + task.model_dump_json(indent=2)
                    + "\n已有 Skill 入口（读取后复用）：\n"
                    + str(PROJECT_ROOT / ".agents/skills/apk-static-analysis/SKILL.md")
                    + "\n" + str(PROJECT_ROOT / ".agents/skills/cooperation-research/SKILL.md")
                    + "\n项目公共 APK 产物目录：" + str(PROJECT_ROOT / "workspace/analysis_apk")
                )

                def on_event(event):
                    if getattr(event, "method", None) == "turn/started":
                        payload = getattr(event, "payload", None)
                        thread_id = getattr(payload, "thread_id", None)
                        turn_id = getattr(getattr(payload, "turn", None), "id", None)
                        if not isinstance(thread_id, str) or not isinstance(turn_id, str):
                            raise ValueError("Agent 启动事件缺少执行标识")
                        self.tasks.update_owned(
                            run.run_id, worker_id,
                            agent_thread_id=thread_id, agent_turn_id=turn_id,
                        )

                execution = await asyncio.to_thread(
                    self.executor, prompt=prompt, context=context,
                    developer_instructions=self.instructions,
                    output_schema=agent_output_schema(),
                    tool_profile=self.tool_profile, control=control, on_event=on_event,
                )
                result = parse_agent_result(execution.final_response, task)
                await asyncio.to_thread(
                    self.tasks.update_owned, run.run_id, worker_id,
                    result=result.model_dump(mode="json"),
                    agent_thread_id=execution.thread_id, agent_turn_id=execution.turn_id,
                    status="writing", phase="writeback", error=None,
                )
            if lost.is_set():
                raise ResearchTaskLeaseLostError("心跳失效")
            current = await asyncio.to_thread(self.tasks.assert_owner, run.run_id, worker_id)
            if current.phase == "writeback":
                final_status, summary = await self.results.publish(run.run_id, worker_id)
                # publish 已保存条目进度，重新读取以免覆盖。
                current = await asyncio.to_thread(self.tasks.assert_owner, run.run_id, worker_id)
                progress = dict(current.writeback_progress, final_status=final_status, final_summary=summary)
                await asyncio.to_thread(
                    self.tasks.update_owned, run.run_id, worker_id,
                    phase="finalize", writeback_progress=progress,
                )
            current = await asyncio.to_thread(self.tasks.assert_owner, run.run_id, worker_id)
            final_status = current.writeback_progress.get("final_status", "failed")
            summary = current.writeback_progress.get("final_summary") or f"执行 {run.run_id}：{current.error or '执行中断'}"
            await self.results.set_task_status(run.run_id, worker_id, _FEISHU_STATUS[final_status], summary)
            await asyncio.to_thread(
                self.tasks.update_owned, run.run_id, worker_id,
                status=final_status, phase="finished",
                error=current.error if final_status in ("failed", "interrupted") else None,
            )
        except ResearchTaskLeaseLostError:
            _LOGGER.warning("任务领取权失效，已停止写回: run_id=%s", run.run_id)
        except Exception as exc:
            await self._fail(run.run_id, worker_id, exc)
        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
            self.control = None
        return True

    async def _fail(self, run_id, worker_id, exc):
        _LOGGER.warning("研究执行失败: run_id=%s type=%s", run_id, type(exc).__name__)
        try:
            current = await asyncio.to_thread(self.tasks.assert_owner, run_id, worker_id)
            interrupted = isinstance(exc, CodexTurnInterrupted)
            if interrupted:
                await asyncio.to_thread(
                    self.tasks.update_owned, run_id, worker_id,
                    agent_thread_id=exc.thread_id or current.agent_thread_id,
                    agent_turn_id=exc.turn_id or current.agent_turn_id,
                )
            phase = current.phase
            message = f"{'分析中断' if interrupted else '执行失败'}（{phase}，{type(exc).__name__}）"
            # 保留阶段和已保存结果，使再次点击能够仅恢复写回。
            await asyncio.to_thread(self.tasks.update_owned, run_id, worker_id, error=message)
            try:
                await self.results.set_task_status(run_id, worker_id, "失败", f"执行 {run_id}：{message}；点击按钮可重试")
            except ResearchTaskLeaseLostError:
                raise
            except Exception:
                _LOGGER.warning("失败状态暂未同步至飞书: run_id=%s", run_id)
            await asyncio.to_thread(
                self.tasks.update_owned, run_id, worker_id,
                status="interrupted" if interrupted else "failed", error=message,
            )
        except ResearchTaskLeaseLostError:
            return

    async def run(self, *, once=False):
        unavailable = False
        while not self.stop.is_set():
            try:
                await check_mcp(self.tool_profile.mcp_servers[0].url)
                if unavailable:
                    _LOGGER.info("MCP 已恢复，继续领取任务")
                unavailable = False
                processed = await self.process_once()
                if once:
                    return
                if processed:
                    continue
            except Exception as exc:
                if not unavailable:
                    _LOGGER.warning("Worker 依赖或队列暂不可用，尚未领取新任务: type=%s", type(exc).__name__)
                unavailable = True
                if once:
                    raise
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.config.poll_interval_seconds)
            except asyncio.TimeoutError:
                pass


async def _main(once=False):
    config = ResearchTaskSettings()
    feishu_config = FeishuSettings()
    feishu = FeishuClient(feishu_config)
    database = Database(settings.database_path)
    try:
        if "research_task_runs" not in inspect(database.engine).get_table_names():
            raise RuntimeError("任务表未创建，请先运行 python -m alembic upgrade head")
        if config.event_intake_enabled and "research_task_notices" not in inspect(database.engine).get_table_names():
            raise RuntimeError("任务接收表未创建，请先运行 python -m alembic upgrade head")
        if config.event_intake_enabled and once:
            raise RuntimeError("--once 仅处理本地队列，请关闭事件接收或使用常驻 Worker")
        tasks = ResearchTaskService(database, feishu, config)
        worker = ResearchWorker(tasks, ResearchResultService(feishu, tasks, config), config)
        event_listener = None
        intake_task = None
        if config.event_intake_enabled:
            app_token = await feishu.resolve_bitable_app_token(config.wiki_url)
            intake = ResearchTaskIntake(tasks, feishu, config)
            try:
                await feishu.subscribe_bitable_events(app_token)
            except Exception as exc:
                _LOGGER.warning("Base 事件订阅失败，请检查应用管理权限和后台配置；待提交补查仍启用: type=%s",
                                type(exc).__name__)
            event_listener = FeishuTaskEvents(config, feishu_config, app_token, intake)
            event_listener.start()
            intake_task = asyncio.create_task(intake.run(worker.stop))
        previous = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: worker.request_stop())
        try:
            await worker.run(once=once)
        finally:
            if event_listener is not None:
                event_listener.close()
            if intake_task is not None:
                intake_task.cancel()
                try:
                    await intake_task
                except asyncio.CancelledError:
                    pass
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    finally:
        database.dispose()


def main():
    parser = argparse.ArgumentParser(description="LinkLens 独立研究任务 Worker")
    parser.add_argument("--once", action="store_true", help="最多处理一个任务后退出")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(_main(once=args.once))


if __name__ == "__main__":
    main()
