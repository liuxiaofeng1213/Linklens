"""
模型可靠性压测:对指定模型各跑 N 次 tool-calling agent_loop,统计成功率与耗时。

用法(在 linklens 目录下):
    python scripts/smoke_model_reliability.py

可选环境变量:
    SMOKE_ROUNDS=10
    SMOKE_ONLY=openai/gpt-5.5,openai/gpt-5.6-luna
"""

from __future__ import annotations

import asyncio
import os
import statistics
import sys
import time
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

MODELS = [
    "openai/gpt-5.5",
    "openai/gpt-5.6-luna",
    "openai/gpt-5.6-sol",
    "openai/gpt-5.6-terra",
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
class RunResult:
    model: str
    round: int
    ok: bool
    stop_reason: str
    seconds: float
    output: str
    error: str


def _run_one(model_id: str, round_no: int, api_key: str, base_url: str) -> RunResult:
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
        final = next(
            (m.content for m in reversed(result.new_messages) if m.role == "assistant" and m.content),
            "",
        )
        ok = used_tool and result.stop_reason == "completed"
        error = result.error_message or ("" if ok else "no successful tool result")
        return RunResult(
            model=model_id,
            round=round_no,
            ok=ok,
            stop_reason=result.stop_reason,
            seconds=seconds,
            output=(final or "")[:120].replace("\n", " "),
            error=error[:200],
        )
    except Exception as exc:
        return RunResult(
            model=model_id,
            round=round_no,
            ok=False,
            stop_reason="exception",
            seconds=time.perf_counter() - started,
            output="",
            error=f"{type(exc).__name__}: {exc}"[:200],
        )


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
    return ordered[index]


def _summarize(model: str, runs: list[RunResult]) -> None:
    ok_runs = [r for r in runs if r.ok]
    fail_runs = [r for r in runs if not r.ok]
    seconds = [r.seconds for r in runs]
    ok_seconds = [r.seconds for r in ok_runs]
    timeouts = sum(1 for r in fail_runs if "timed out" in r.error.lower() or "timeout" in r.error.lower())

    print(f"\n===== {model} =====")
    print(f"success: {len(ok_runs)}/{len(runs)} = {len(ok_runs) / len(runs) * 100:.0f}%")
    print(
        f"latency all: avg={statistics.mean(seconds):.1f}s  "
        f"p50={_pct(seconds, 0.5):.1f}s  p95={_pct(seconds, 0.95):.1f}s  "
        f"min={min(seconds):.1f}s  max={max(seconds):.1f}s"
    )
    if ok_seconds:
        print(
            f"latency ok:  avg={statistics.mean(ok_seconds):.1f}s  "
            f"p50={_pct(ok_seconds, 0.5):.1f}s  max={max(ok_seconds):.1f}s"
        )
    print(f"timeouts: {timeouts}")
    if fail_runs:
        print("failures:")
        for r in fail_runs:
            print(f"  #{r.round}: {r.stop_reason} | {r.seconds:.1f}s | {r.error}")


def main() -> None:
    api_key = os.environ["LINKLENS_CODEX_API_KEY"]
    base_url = os.environ["LINKLENS_CODEX_BASE_URL"]
    rounds = int(os.environ.get("SMOKE_ROUNDS", "10"))
    only = os.environ.get("SMOKE_ONLY")
    models = [m.strip() for m in only.split(",")] if only else MODELS

    print(f"input prompt: {PROMPT}")
    print(f"models={models}")
    print(f"rounds_per_model={rounds}")
    print(f"total_runs={len(models) * rounds}")

    by_model: dict[str, list[RunResult]] = {m: [] for m in models}
    total = len(models) * rounds
    done = 0

    for model_id in models:
        for round_no in range(1, rounds + 1):
            done += 1
            print(f"\n[{done}/{total}] {model_id} #{round_no}", flush=True)
            result = _run_one(model_id, round_no, api_key, base_url)
            by_model[model_id].append(result)
            status = "PASS" if result.ok else "FAIL"
            print(
                f"  -> {status} | {result.stop_reason} | {result.seconds:.1f}s | "
                f"out={result.output or '-'} | err={result.error or '-'}",
                flush=True,
            )

    print("\n========== SUMMARY ==========")
    print(f"{'model':<24} {'ok':>4} {'rate':>6} {'avg':>7} {'p50':>7} {'p95':>7} {'max':>7} {'timeout':>8}")
    print("-" * 90)
    for model_id, runs in by_model.items():
        ok = sum(1 for r in runs if r.ok)
        seconds = [r.seconds for r in runs]
        timeouts = sum(
            1 for r in runs if (not r.ok) and ("timed out" in r.error.lower() or "timeout" in r.error.lower())
        )
        print(
            f"{model_id:<24} {ok:>2}/{len(runs):<2} {ok / len(runs) * 100:>5.0f}% "
            f"{statistics.mean(seconds):>6.1f}s {_pct(seconds, 0.5):>6.1f}s "
            f"{_pct(seconds, 0.95):>6.1f}s {max(seconds):>6.1f}s {timeouts:>8}"
        )
        _summarize(model_id, runs)


if __name__ == "__main__":
    main()
