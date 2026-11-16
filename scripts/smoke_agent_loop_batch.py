"""
批量冒烟:用同一套 key/base_url,把候选模型逐个跑一遍 agent_loop。

用法(在 linklens 目录下):
    python scripts/smoke_agent_loop_batch.py

会自动加载项目根目录的 .env。
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
load_dotenv(_ROOT / ".env")

from app.agent_core.agent_loop import agent_loop
from app.agent_core.agent_type import AgentContext, AgentLoopConfig, AgentTool, ToolResult
from app.providers.models.context import ToolDefinition
from app.providers.models.messages import UserMessage
from app.providers.models.model import Model
from app.providers.openai_compatible import OpenAICompatibleProvider

# 上一轮建议单独试验的 16 个模型
MODELS = [
    "deepseek-v4.1-flash",
    "deepseek-v4-pro",
    "qwen3.6-plus",
    "MiniMax-M2.5",
    "openai/gpt-5.6-luna",
    "kimi-k2.7-code",
    "Doubao-Seed-2.1-pro",
    "glm-5.3",
    "qwen3.8-max",
    "openai/gpt-5.6-terra",
    "Doubao-Seed-2.0-mini",
    "glm-5.3-flash",
    "qwen3.8-flash",
    "kimi-k3",
    "openai/gpt-5.5",
    "openai/gpt-5.6-sol",
]

PROMPT = "请用 add 工具计算 123 + 456,然后告诉我结果。"


async def _add(tool_call_id: str, arguments: dict) -> ToolResult:
    return ToolResult(content=str(arguments["a"] + arguments["b"]))


async def _collect(events) -> list:
    return [event async for event in events]


ADD_TOOL = AgentTool(
    tool_definition=ToolDefinition(
        name="add",
        description="计算两个数字的和",
        parameters={
            "type": "object",
            "properties": {
                "a": {"type": "number"},
                "b": {"type": "number"},
            },
            "required": ["a", "b"],
        },
    ),
    execute=_add,
)


@dataclass
class SmokeResult:
    model: str
    status: str  # pass / fail / error
    used_tool: bool
    stop_reason: str
    detail: str
    seconds: float


def _run_one(model_id: str, api_key: str, base_url: str) -> SmokeResult:
    started = time.perf_counter()
    try:
        config = AgentLoopConfig(
            model=Model(id=model_id, base_url=base_url, api="openai", reasoning=False),
            get_api_key=lambda: api_key,
            max_steps=5,
        )
        context = AgentContext(
            system_prompt="你是一个乐于助人的助手。需要计算时必须使用 add 工具。",
            messages=[],
            tools=[ADD_TOOL],
        )
        events = asyncio.run(
            _collect(
                agent_loop(
                    context,
                    config,
                    OpenAICompatibleProvider(),
                    UserMessage(content=PROMPT),
                )
            )
        )
        result = events[-1].result
        seconds = time.perf_counter() - started

        used_tool = any(
            m.role == "tool" and not m.is_error and "579" in m.content
            for m in result.new_messages
        )
        stop_reason = result.stop_reason

        if stop_reason == "error":
            return SmokeResult(
                model=model_id,
                status="fail",
                used_tool=used_tool,
                stop_reason=stop_reason,
                detail=result.error_message or "provider returned error",
                seconds=seconds,
            )
        if used_tool and stop_reason == "completed":
            return SmokeResult(
                model=model_id,
                status="pass",
                used_tool=True,
                stop_reason=stop_reason,
                detail="tool call + final answer",
                seconds=seconds,
            )
        if used_tool:
            return SmokeResult(
                model=model_id,
                status="pass",
                used_tool=True,
                stop_reason=stop_reason,
                detail="tool call ok, stop_reason=" + stop_reason,
                seconds=seconds,
            )
        return SmokeResult(
            model=model_id,
            status="fail",
            used_tool=False,
            stop_reason=stop_reason,
            detail="no successful tool result",
            seconds=seconds,
        )
    except Exception as exc:
        return SmokeResult(
            model=model_id,
            status="error",
            used_tool=False,
            stop_reason="exception",
            detail=f"{type(exc).__name__}: {exc}",
            seconds=time.perf_counter() - started,
        )


def main() -> None:
    api_key = os.environ["LINKLENS_CODEX_API_KEY"]
    base_url = os.environ["LINKLENS_CODEX_BASE_URL"]
    only = os.environ.get("SMOKE_ONLY")
    models = [m.strip() for m in only.split(",")] if only else MODELS

    results: list[SmokeResult] = []
    for index, model_id in enumerate(models, start=1):
        print(f"\n[{index}/{len(models)}] {model_id}", flush=True)
        result = _run_one(model_id, api_key, base_url)
        results.append(result)
        print(
            f"  -> {result.status.upper()} | tool={result.used_tool} | "
            f"{result.stop_reason} | {result.seconds:.1f}s | {result.detail}",
            flush=True,
        )
        if result.status == "error":
            traceback.print_exc()

    print("\n========== SUMMARY ==========")
    print(f"{'model':<28} {'status':<7} {'tool':<5} {'stop':<10} {'sec':>6}  detail")
    print("-" * 100)
    for result in results:
        print(
            f"{result.model:<28} {result.status:<7} {str(result.used_tool):<5} "
            f"{result.stop_reason:<10} {result.seconds:>6.1f}  {result.detail}"
        )

    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status != "pass")
    print("-" * 100)
    print(f"pass={passed}  fail={failed}  total={len(results)}")


if __name__ == "__main__":
    main()
