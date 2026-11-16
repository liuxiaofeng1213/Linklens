"""
冒烟脚本:用真实模型把 agent_loop 完整跑一遍,人工看结果。

用法(在 linklens 目录下):
    python scripts/smoke_agent_loop.py

会自动加载项目根目录的 .env(LINKLENS_CODEX_API_KEY / LINKLENS_CODEX_BASE_URL)。
模型名优先读 SMOKE_MODEL,没有则用 .env 里的 LINKLENS_CODEX_MODEL。

可选环境变量:
    SMOKE_MODEL=模型名
    SMOKE_REASONING=1     模型支持推理时打开
    SMOKE_PROMPT=...      自定义提问
"""

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# 让脚本能直接 import app.*
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
load_dotenv(_ROOT / ".env")

from app.agent_core.agent_loop import agent_loop
from app.agent_core.agent_type import (
    AgentContext,
    AgentLoopConfig,
    AgentTool,
    ToolResult,
)
from app.providers.models.context import ToolDefinition
from app.providers.models.messages import UserMessage
from app.providers.models.model import Model
from app.providers.openai_compatible import OpenAICompatibleProvider


# ---------- 一个最简单的工具:加法,用来逼模型发起 tool call ----------
async def _add(tool_call_id: str, arguments: dict) -> ToolResult:
    a, b = arguments["a"], arguments["b"]
    return ToolResult(content=str(a + b))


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


def _print_messages(messages) -> None:
    for i, message in enumerate(messages):
        print(f"--- [{i}] {message.role} ---")
        if message.role == "assistant":
            print(f"finish_reason: {message.finish_reason}")
            if message.error_message:
                print(f"error_message: {message.error_message}")
            for call in message.tool_calls:
                print(f"tool_call: {call.name}({call.arguments}) id={call.id}")
        if message.role == "tool":
            print(f"tool_call_id: {message.tool_call_id}  is_error: {message.is_error}")
        print(message.content)


async def main() -> None:
    api_key = os.environ["LINKLENS_CODEX_API_KEY"]
    base_url = os.environ["LINKLENS_CODEX_BASE_URL"]
    model_id = os.environ.get("SMOKE_MODEL") or os.environ["LINKLENS_CODEX_MODEL"]
    prompt = os.environ.get("SMOKE_PROMPT", "请用 add 工具计算 123 + 456,然后告诉我结果。")

    config = AgentLoopConfig(
        model=Model(
            id=model_id,
            base_url=base_url,
            api="openai",
            reasoning=os.environ.get("SMOKE_REASONING") == "1",
        ),
        get_api_key=lambda: api_key,
        max_steps=5,
    )
    context = AgentContext(
        system_prompt="你是一个乐于助人的助手。需要计算时使用工具。",
        messages=[],
        tools=[ADD_TOOL],
    )

    result = None
    async for event in agent_loop(
        context,
        config,
        OpenAICompatibleProvider(),
        UserMessage(content=prompt),
    ):
        if event.type == "message_update" and event.assistant_event.type == "text_delta":
            print(event.assistant_event.delta, end="", flush=True)
        elif event.type == "tool_execution_start":
            print(f"\n[tool] {event.tool_call.name}({event.tool_call.arguments})", flush=True)
        elif event.type == "tool_execution_end":
            print(f"[tool] -> {event.result.content}", flush=True)
        elif event.type == "agent_end":
            result = event.result

    print("\n" + "=" * 40)
    _print_messages(result.new_messages)
    print("=" * 40)
    print(f"stop_reason: {result.stop_reason}")
    if result.error_message:
        print(f"error_message: {result.error_message}")


if __name__ == "__main__":
    asyncio.run(main())
