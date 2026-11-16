"""
冒烟脚本:把远程 MCP 工具适配成 AgentTool,再用真实模型跑完整 agent_loop。

用法(在 linklens 目录下):
    python scripts/smoke_mcp_agent_loop.py

默认连接 http://10.150.97.21:8001/mcp ,只调用 get_task(不会提交归档任务)。
可选环境变量:
    SMOKE_MCP_URL=...
    SMOKE_MODEL=...
    SMOKE_PROMPT=...
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
load_dotenv(_ROOT / ".env")

from mcp import Client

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


DEFAULT_MCP_URL = "http://10.150.97.21:8001/mcp"
DEFAULT_PROMPT = (
    "请调用 get_task 工具查询 task_id 为 smoke-nonexistent-id 的任务状态,"
    "然后用一句话告诉我结果。"
)


MCP_TIMEOUT_SEC = 30.0


async def list_agent_tools(client: Client) -> list[AgentTool]:
    """把 MCP 服务上的工具适配成 AgentTool。"""
    result = await asyncio.wait_for(client.list_tools(), MCP_TIMEOUT_SEC)
    return [_to_agent_tool(client, tool) for tool in result.tools]


def _to_agent_tool(client: Client, tool) -> AgentTool:
    name = tool.name
    schema = dict(tool.input_schema or {"type": "object", "properties": {}})

    async def execute(tool_call_id: str, arguments: dict[str, Any]) -> ToolResult:
        return await _call(client, name, arguments)

    return AgentTool(
        tool_definition=ToolDefinition(
            name=name,
            description=tool.description or "",
            parameters=schema,
        ),
        execute=execute,
    )


async def _call(client: Client, name: str, arguments: dict[str, Any]) -> ToolResult:
    try:
        result = await asyncio.wait_for(client.call_tool(name, arguments), MCP_TIMEOUT_SEC)
    except Exception as exc:
        return ToolResult(content=f"mcp call failed: {exc or type(exc).__name__}", is_error=True)

    texts: list[str] = []
    for block in result.content or []:
        text = getattr(block, "text", None)
        if text:
            texts.append(text)
        else:
            texts.append(f"[{getattr(block, 'type', 'unknown')}]")
    content = "\n".join(texts) if texts else json.dumps(
        result.structured_content or {},
        ensure_ascii=False,
    )
    return ToolResult(
        content=content,
        is_error=bool(result.is_error),
        details=result.model_dump(mode="json"),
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
    mcp_url = os.environ.get("SMOKE_MCP_URL", DEFAULT_MCP_URL)
    prompt = os.environ.get("SMOKE_PROMPT", DEFAULT_PROMPT)

    async with Client(mcp_url, mode="legacy", raise_exceptions=True) as client:
        ok = await _run(client, api_key, base_url, model_id, prompt)
    print(f"smoke_ok: {ok}")
    if not ok:
        raise SystemExit(1)


async def _run(client: Client, api_key: str, base_url: str, model_id: str, prompt: str) -> bool:
    tools = await list_agent_tools(client)
    print(f"MCP tools ({len(tools)}): {[t.tool_definition.name for t in tools]}")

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
        system_prompt=(
            "你是助手。需要查询归档任务状态时必须调用 get_task 工具,"
            "不要编造结果。"
        ),
        messages=[],
        tools=tools,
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

    roles = [m.role for m in result.new_messages]
    tool_msgs = [m for m in result.new_messages if m.role == "tool"]
    ok = (
        result.stop_reason == "completed"
        and "tool" in roles
        and any("get_task" in (m.tool_name or "") for m in tool_msgs)
        and any("not_found" in m.content or "TASK_NOT_FOUND" in m.content for m in tool_msgs)
    )
    return ok


if __name__ == "__main__":
    asyncio.run(main())
