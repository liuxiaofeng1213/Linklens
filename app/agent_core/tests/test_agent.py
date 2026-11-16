# tests/test_agent.py
import asyncio
from contextlib import aclosing
from typing import AsyncIterator

import pytest
from jsonschema.exceptions import SchemaError

from app.agent_core.agent import Agent
from app.agent_core.agent_type import AgentLoopConfig, AgentTool, LoopResult, ToolResult
from app.providers.models.context import ToolDefinition
from app.providers.models.event import AssistantEvent, DoneEvent, ErrorEvent, TextDeltaEvent
from app.providers.models.messages import AssistantMessage, ToolCall
from app.providers.models.model import Model


class FakeProvider:
    """按顺序返回预设的 AssistantMessage,并记录每次收到的 context。"""

    def __init__(self, replies: list[AssistantMessage]) -> None:
        self._replies = list(replies)
        self.contexts = []

    async def stream(self, *, model, context, options) -> AsyncIterator[AssistantEvent]:
        self.contexts.append(context)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if reply.finish_reason == "error":
            yield ErrorEvent(message=reply)
        else:
            yield DoneEvent(message=reply)


def _async(fn):
    """把同步函数包成工具要求的异步 execute。"""
    async def execute(call_id, args):
        return fn(call_id, args)

    return execute


def _run(agent: Agent, user_input: str) -> LoopResult:
    async def collect() -> list:
        return [event async for event in agent.run(user_input)]

    events = asyncio.run(collect())
    assert events[-1].type == "agent_end"
    return events[-1].result


def _config(max_steps: int = 10) -> AgentLoopConfig:
    return AgentLoopConfig(
        model=Model(id="m", base_url="http://x", api="openai"),
        get_api_key=lambda: "k",
        max_steps=max_steps,
    )


def _add_tool() -> AgentTool:
    return AgentTool(
        tool_definition=ToolDefinition(
            name="add",
            description="add two numbers",
            parameters={},
        ),
        execute=_async(lambda call_id, args: ToolResult(content=str(args["a"] + args["b"]))),
    )


def test_duplicate_tool_names_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate tool name: add"):
        Agent(
            system_prompt="s",
            tools=[_add_tool(), _add_tool()],
            config=_config(),
            provider=FakeProvider([]),
        )


def test_invalid_tool_schema_rejected() -> None:
    tool = _add_tool()
    tool.tool_definition.parameters = {"type": "not-a-type"}

    with pytest.raises(SchemaError):
        Agent(system_prompt="s", tools=[tool], config=_config(), provider=FakeProvider([]))


def test_run_appends_new_messages_to_history() -> None:
    provider = FakeProvider(
        [
            AssistantMessage(
                content="",
                tool_calls=[ToolCall(id="c1", name="add", arguments={"a": 123, "b": 456})],
                finish_reason="tool_use",
            ),
            AssistantMessage(content="579", finish_reason="stop"),
        ]
    )
    agent = Agent(
        system_prompt="s",
        tools=[_add_tool()],
        config=_config(),
        provider=provider,
    )

    result = _run(agent, "123+456?")
    new_messages = result.new_messages

    assert [m.role for m in new_messages] == ["user", "assistant", "tool", "assistant"]
    assert new_messages[2].content == "579"
    assert new_messages[3].content == "579"
    # Agent 负责把本轮消息写回历史
    assert agent.messages == new_messages


def test_second_run_carries_history() -> None:
    provider = FakeProvider(
        [
            # round 1
            AssistantMessage(
                content="",
                tool_calls=[ToolCall(id="c1", name="add", arguments={"a": 123, "b": 456})],
                finish_reason="tool_use",
            ),
            AssistantMessage(content="579", finish_reason="stop"),
            # round 2
            AssistantMessage(
                content="",
                tool_calls=[ToolCall(id="c2", name="add", arguments={"a": 579, "b": 100})],
                finish_reason="tool_use",
            ),
            AssistantMessage(content="679", finish_reason="stop"),
        ]
    )
    agent = Agent(
        system_prompt="s",
        tools=[_add_tool()],
        config=_config(),
        provider=provider,
    )

    round1 = _run(agent, "123+456?").new_messages
    history_len_after_round1 = len(agent.messages)

    round2 = _run(agent, "再加100?").new_messages

    assert len(agent.messages) == history_len_after_round1 + len(round2)
    assert agent.messages[:history_len_after_round1] == round1
    assert agent.messages[history_len_after_round1:] == round2
    # 第二轮调用模型时,context 应包含第一轮全部历史
    round2_first_call = provider.contexts[2]
    assert len(round2_first_call.messages) >= history_len_after_round1 + 1
    assert round2_first_call.messages[0].content == "123+456?"
    assert round2[-1].content == "679"


def test_messages_default_is_independent_list() -> None:
    provider = FakeProvider([AssistantMessage(content="hi", finish_reason="stop")])
    agent = Agent(
        system_prompt="s",
        tools=[],
        config=_config(),
        provider=provider,
    )

    _run(agent, "hello")
    assert len(agent.messages) == 2

    other = Agent(
        system_prompt="s",
        tools=[],
        config=_config(),
        provider=FakeProvider([AssistantMessage(content="x", finish_reason="stop")]),
    )
    assert other.messages == []


def test_run_exposes_provider_error_and_keeps_history() -> None:
    provider = FakeProvider(
        [AssistantMessage(content="", finish_reason="error", error_message="HTTP 401: invalid key")]
    )
    agent = Agent(system_prompt="s", tools=[], config=_config(), provider=provider)

    result = _run(agent, "hello")

    assert result.stop_reason == "error"
    assert result.error_message == "HTTP 401: invalid key"
    assert [m.role for m in agent.messages] == ["user", "assistant"]


def test_run_keeps_user_input_when_provider_raises() -> None:
    provider = FakeProvider([RuntimeError("boom")])
    agent = Agent(system_prompt="s", tools=[], config=_config(), provider=provider)

    result = _run(agent, "hello")

    assert result.stop_reason == "error"
    assert "boom" in result.error_message
    # 出错也不能丢掉本轮用户输入
    assert agent.messages[0].content == "hello"


@pytest.mark.parametrize(
    ("stop_at", "expected_executions"),
    [("assistant", 0), ("tool_execution_start", 0), ("tool_message", 1), ("tool_execution_end", 1)],
)
def test_early_close_keeps_tool_results_paired_and_allows_next_run(stop_at, expected_executions) -> None:
    executed = []
    provider = FakeProvider(
        [
            AssistantMessage(
                content="",
                tool_calls=[
                    ToolCall(id="c1", name="add", arguments={"a": 1, "b": 2}),
                    ToolCall(id="c2", name="add", arguments={"a": 3, "b": 4}),
                ],
                finish_reason="tool_use",
            ),
            AssistantMessage(content="continued", finish_reason="stop"),
        ]
    )
    tool = _add_tool()
    tool.execute = _async(
        lambda call_id, args: executed.append(call_id) or ToolResult(content=str(args["a"] + args["b"]))
    )
    agent = Agent(system_prompt="s", tools=[tool], config=_config(), provider=provider)

    async def run_until_stop() -> None:
        async with aclosing(agent.run("1+2?")) as events:
            async for event in events:
                if event.type == stop_at:
                    break
                if event.type == "message_end" and (
                    (stop_at == "assistant" and event.message.role == "assistant")
                    or (stop_at == "tool_message" and event.message.role == "tool")
                ):
                    break

    asyncio.run(run_until_stop())

    assert [m.role for m in agent.messages] == ["user", "assistant", "tool", "tool"]
    assert [m.tool_call_id for m in agent.messages[2:]] == ["c1", "c2"]
    assert executed == ["c1"][:expected_executions]
    assert agent.messages[2].is_error is (expected_executions == 0)
    if expected_executions:
        assert agent.messages[2].content == "3"
    assert agent.messages[3].is_error is True

    result = _run(agent, "continue")

    assert result.stop_reason == "completed"
    assert executed == ["c1"][:expected_executions]
    # FakeProvider 保存了 context 引用，Loop 随后也向其中追加了最终回复。
    assert [m.role for m in provider.contexts[1].messages] == [
        "user", "assistant", "tool", "tool", "user", "assistant",
    ]


def test_early_close_releases_provider_stream() -> None:
    closed = []

    class StreamingProvider:
        async def stream(self, **kwargs):
            try:
                yield TextDeltaEvent(delta="partial")
                yield DoneEvent(message=AssistantMessage(content="partial answer", finish_reason="stop"))
            finally:
                closed.append(True)

    agent = Agent(system_prompt="s", tools=[], config=_config(), provider=StreamingProvider())

    async def run_until_first_delta() -> None:
        async with aclosing(agent.run("hello")) as events:
            async for event in events:
                if event.type == "message_update":
                    break

    asyncio.run(run_until_first_delta())

    assert closed == [True]
    assert [m.role for m in agent.messages] == ["user"]


def test_task_cancel_during_tool_keeps_history_paired() -> None:
    started = asyncio.Event()

    async def hang(call_id, args):
        started.set()
        await asyncio.Event().wait()

    provider = FakeProvider(
        [
            AssistantMessage(
                content="",
                tool_calls=[ToolCall(id="c1", name="add", arguments={"a": 1, "b": 2})],
                finish_reason="tool_use",
            ),
        ]
    )
    tool = _add_tool()
    tool.execute = hang
    agent = Agent(system_prompt="s", tools=[tool], config=_config(), provider=provider)

    async def consume() -> None:
        async for _ in agent.run("1+2?"):
            pass

    async def cancel_while_tool_runs() -> None:
        task = asyncio.create_task(consume())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_while_tool_runs())

    # 取消不会被当成工具失败吞掉,历史里的 tool call 仍然有配对的结果
    assert [m.role for m in agent.messages] == ["user", "assistant", "tool"]
    assert agent.messages[2].tool_call_id == "c1"
    assert agent.messages[2].is_error is True

