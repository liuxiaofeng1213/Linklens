# tests/test_agent_loop.py
import asyncio
from typing import AsyncIterator

import pytest

from app.agent_core.agent_loop import agent_loop
from app.agent_core.agent_type import AgentContext, AgentLoopConfig, AgentTool, LoopResult, ToolResult
from app.providers.models.context import ToolDefinition
from app.providers.models.event import AssistantEvent, DoneEvent, ErrorEvent, TextDeltaEvent
from app.providers.models.messages import AssistantMessage, ToolCall, UserMessage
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
        if reply.content:
            yield TextDeltaEvent(delta=reply.content)
        if reply.finish_reason == "error":
            yield ErrorEvent(message=reply)
        else:
            yield DoneEvent(message=reply)


def _collect(events) -> list:
    """在事件循环里把异步生成器消费完,测试主体保持同步写法。"""
    async def collect() -> list:
        return [event async for event in events]

    return asyncio.run(collect())


def _async(fn):
    """把同步函数包成工具要求的异步 execute。"""
    async def execute(call_id, args):
        return fn(call_id, args)

    return execute


def _run_loop(*args) -> LoopResult:
    events = _collect(agent_loop(*args))
    assert events[-1].type == "agent_end"
    assert [e.type for e in events].count("agent_end") == 1
    # message_end 按顺序收集起来就是 new_messages
    assert [e.message for e in events if e.type == "message_end"] == events[-1].result.new_messages
    return events[-1].result


def _config(max_steps: int = 10, tool_timeout_sec: float | None = 120.0) -> AgentLoopConfig:
    return AgentLoopConfig(
        model=Model(id="m", base_url="http://x", api="openai"),
        get_api_key=lambda: "k",
        max_steps=max_steps,
        tool_timeout_sec=tool_timeout_sec,
    )


def _tool(execute) -> AgentTool:
    return AgentTool(
        tool_definition=ToolDefinition(name="get_weather", description="d", parameters={}),
        execute=_async(execute),
    )


def _tool_call_reply() -> AssistantMessage:
    return AssistantMessage(
        content="",
        tool_calls=[ToolCall(id="c1", name="get_weather", arguments={"city": "SH"})],
        finish_reason="tool_use",
    )


def test_loop_runs_tool_then_answers() -> None:
    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="sunny", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: ToolResult(content=f"{args['city']}: sunny"))],
    )

    result = _run_loop(context, _config(), provider, UserMessage(content="weather?"))
    new_messages = result.new_messages

    assert [m.role for m in new_messages] == ["user", "assistant", "tool", "assistant"]
    assert new_messages[2].tool_call_id == "c1"
    assert new_messages[2].content == "SH: sunny"
    assert new_messages[3].content == "sunny"
    assert result.stop_reason == "completed"
    assert result.error_message is None
    # 不修改调用方的 messages
    assert context.messages == []
    # provider 只能看到工具说明书
    assert provider.contexts[0].tools[0].name == "get_weather"


def test_tool_exception_becomes_error_result() -> None:
    def boom(call_id, args):
        raise ValueError("bad")

    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(system_prompt="s", messages=[], tools=[_tool(boom)])

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    assert new_messages[2].is_error is True
    assert "bad" in new_messages[2].content
    assert new_messages[-1].content == "ok"


def test_unknown_tool_becomes_error_result() -> None:
    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(system_prompt="s", messages=[], tools=[])

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    assert new_messages[2].is_error is True
    assert "unknown tool" in new_messages[2].content


def test_max_steps_stops_loop() -> None:
    provider = FakeProvider([_tool_call_reply(), _tool_call_reply(), _tool_call_reply()])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: ToolResult(content="x"))],
    )

    result = _run_loop(context, _config(max_steps=2), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    assert len(provider.contexts) == 2
    assert new_messages[-1].role == "tool"
    assert result.stop_reason == "max_steps"


def test_provider_error_stops_loop_with_message() -> None:
    provider = FakeProvider(
        [AssistantMessage(content="", finish_reason="error", error_message="HTTP 400: Model Not Exist")]
    )
    context = AgentContext(system_prompt="s", messages=[], tools=[])

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))

    assert result.stop_reason == "error"
    assert result.error_message == "HTTP 400: Model Not Exist"
    assert [m.role for m in result.new_messages] == ["user", "assistant"]


@pytest.mark.parametrize("finish_reason", ["aborted", "length"])
def test_aborted_and_length_pass_through(finish_reason) -> None:
    provider = FakeProvider([AssistantMessage(content="partial", finish_reason=finish_reason)])
    context = AgentContext(system_prompt="s", messages=[], tools=[])

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))

    assert result.stop_reason == finish_reason


def test_length_with_tool_calls_skips_execution_and_continues() -> None:
    executed = []
    truncated = AssistantMessage(
        content="",
        tool_calls=[ToolCall(id="c1", name="get_weather", arguments={"city": "SH"})],
        finish_reason="length",
    )
    provider = FakeProvider([truncated, AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: executed.append(args) or ToolResult(content="x"))],
    )

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    # 参数能解析也不执行
    assert executed == []
    assert [m.role for m in new_messages] == ["user", "assistant", "tool", "assistant"]
    assert new_messages[2].tool_call_id == "c1"
    assert new_messages[2].is_error is True
    assert "token limit" in new_messages[2].content
    # 模型拿到错误结果后继续下一步
    assert result.stop_reason == "completed"


def test_arguments_error_becomes_error_result() -> None:
    executed = []
    bad_call = AssistantMessage(
        content="let me check",
        tool_calls=[
            ToolCall(id="c1", name="get_weather", arguments={}, arguments_error="not valid JSON")
        ],
        finish_reason="tool_use",
    )
    provider = FakeProvider([bad_call, AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: executed.append(args) or ToolResult(content="x"))],
    )

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    assert executed == []
    assert new_messages[1].content == "let me check"
    assert new_messages[2].is_error is True
    assert "not valid JSON" in new_messages[2].content
    assert result.stop_reason == "completed"


_CITY_SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "required": ["city"],
}


def _schema_tool(execute) -> AgentTool:
    return AgentTool(
        tool_definition=ToolDefinition(name="get_weather", description="d", parameters=_CITY_SCHEMA),
        execute=_async(execute),
    )


def test_invalid_arguments_skip_execution_and_return_error() -> None:
    executed = []
    bad_call = AssistantMessage(
        content="",
        tool_calls=[ToolCall(id="c1", name="get_weather", arguments={"town": "SH"})],
        finish_reason="tool_use",
    )
    provider = FakeProvider([bad_call, AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_schema_tool(lambda call_id, args: executed.append(args) or ToolResult(content="x"))],
    )

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    assert executed == []
    assert new_messages[2].is_error is True
    assert "invalid arguments" in new_messages[2].content
    # 错误里要带上缺失的字段名,模型才能自己修正
    assert "city" in new_messages[2].content
    assert result.stop_reason == "completed"


def test_valid_arguments_pass_validation() -> None:
    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="sunny", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_schema_tool(lambda call_id, args: ToolResult(content=f"{args['city']}: sunny"))],
    )

    result = _run_loop(context, _config(), provider, UserMessage(content="weather?"))

    assert result.new_messages[2].is_error is False
    assert result.new_messages[2].content == "SH: sunny"


def test_provider_exception_keeps_executed_tool_messages() -> None:
    # 第一次调用成功并执行了工具,第二次调用 provider 直接抛异常
    provider = FakeProvider([_tool_call_reply(), RuntimeError("boom")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: ToolResult(content="x"))],
    )

    result = _run_loop(context, _config(), provider, UserMessage(content="hi"))

    assert result.stop_reason == "error"
    assert "boom" in result.error_message
    # 已经执行过的工具不能因为后续异常而丢失
    assert [m.role for m in result.new_messages] == ["user", "assistant", "tool", "assistant"]


def test_events_order_for_tool_round() -> None:
    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="sunny", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: ToolResult(content="SH: sunny"))],
    )

    events = _collect(agent_loop(context, _config(), provider, UserMessage(content="weather?")))

    assert [e.type for e in events] == [
        "message_end",           # user
        "message_end",           # assistant(tool call)
        "tool_execution_start",
        "message_end",           # tool
        "tool_execution_end",
        "message_update",        # "sunny" 的 text_delta
        "message_end",           # assistant(final)
        "agent_end",
    ]
    assert events[2].tool_call.id == "c1"
    assert events[4].result.content == "SH: sunny"
    # provider 的终止事件不透传,最终消息由 message_end 给出
    assert events[5].assistant_event.type == "text_delta"
    assert events[5].assistant_event.delta == "sunny"


def test_loop_is_lazy_until_iterated() -> None:
    provider = FakeProvider([AssistantMessage(content="hi", finish_reason="stop")])
    context = AgentContext(system_prompt="s", messages=[], tools=[])

    events = agent_loop(context, _config(), provider, UserMessage(content="hi"))

    # 生成器在第一次迭代前不会调用模型
    assert provider.contexts == []
    _collect(events)
    assert len(provider.contexts) == 1


def _hanging_tool(cancelled: list, timeout_sec: float | None = None) -> AgentTool:
    async def hang(call_id, args):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(call_id)

    return AgentTool(
        tool_definition=ToolDefinition(name="get_weather", description="d", parameters={}),
        execute=hang,
        timeout_sec=timeout_sec,
    )


def test_tool_timeout_cancels_tool_and_lets_model_continue() -> None:
    cancelled = []
    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(system_prompt="s", messages=[], tools=[_hanging_tool(cancelled)])

    result = _run_loop(context, _config(tool_timeout_sec=0.01), provider, UserMessage(content="hi"))
    new_messages = result.new_messages

    # 卡住的工具被取消,而不是留在后台继续跑
    assert cancelled == ["c1"]
    assert new_messages[2].is_error is True
    assert "timed out after 0.01s" in new_messages[2].content
    # 超时只是一次工具失败,模型拿到结果后继续
    assert result.stop_reason == "completed"
    assert new_messages[-1].content == "ok"


def test_tool_own_timeout_overrides_loop_default() -> None:
    cancelled = []
    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_hanging_tool(cancelled, timeout_sec=0.01)],
    )

    # loop 默认不限时,靠工具自己的 timeout_sec 结束
    result = _run_loop(context, _config(tool_timeout_sec=None), provider, UserMessage(content="hi"))

    assert "timed out after 0.01s" in result.new_messages[2].content
    assert result.stop_reason == "completed"


def test_timeout_raised_inside_tool_without_limit_is_plain_failure() -> None:
    async def inner_timeout(call_id, args):
        raise asyncio.TimeoutError("upstream slow")

    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="ok", finish_reason="stop")])
    tool = AgentTool(
        tool_definition=ToolDefinition(name="get_weather", description="d", parameters={}),
        execute=inner_timeout,
    )
    context = AgentContext(system_prompt="s", messages=[], tools=[tool])

    result = _run_loop(context, _config(tool_timeout_sec=None), provider, UserMessage(content="hi"))

    assert result.new_messages[2].is_error is True
    assert result.new_messages[2].content == "tool get_weather failed: upstream slow"


def test_default_tool_timeout_is_45_seconds() -> None:
    config = AgentLoopConfig(model=Model(id="m", base_url="http://x", api="openai"), get_api_key=lambda: "k")
    assert config.tool_timeout_sec == 45.0


def test_transform_context_changes_what_model_sees_but_not_the_record() -> None:
    seen_by_hook = []

    async def keep_last_two(messages):
        seen_by_hook.append([m.role for m in messages])
        return messages[-2:]

    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="sunny", finish_reason="stop")])
    history = [UserMessage(content="old question"), AssistantMessage(content="old answer", finish_reason="stop")]
    context = AgentContext(
        system_prompt="s",
        messages=history,
        tools=[_tool(lambda call_id, args: ToolResult(content="SH: sunny"))],
    )
    config = _config()
    config.transform_context = keep_last_two

    result = _run_loop(context, config, provider, UserMessage(content="weather?"))

    # 每次调用模型前都会经过钩子,钩子拿到的是完整记录
    assert seen_by_hook == [
        ["user", "assistant", "user"],
        ["user", "assistant", "user", "assistant", "tool"],
    ]
    # 模型只看到钩子返回的那一份
    assert [m.role for m in provider.contexts[0].messages] == ["assistant", "user"]
    assert [m.role for m in provider.contexts[1].messages] == ["assistant", "tool"]
    # 事实记录完整,调用方的历史也没被改
    assert [m.role for m in result.new_messages] == ["user", "assistant", "tool", "assistant"]
    assert len(history) == 2


def test_transform_context_cannot_mutate_transcript() -> None:
    async def clear_in_place(messages):
        kept = list(messages)
        messages.clear()
        return kept

    provider = FakeProvider([_tool_call_reply(), AssistantMessage(content="ok", finish_reason="stop")])
    context = AgentContext(
        system_prompt="s",
        messages=[],
        tools=[_tool(lambda call_id, args: ToolResult(content="x"))],
    )
    config = _config()
    config.transform_context = clear_in_place

    _run_loop(context, config, provider, UserMessage(content="hi"))

    # 第二次调用时钩子仍然拿到完整的三条消息
    assert [m.role for m in provider.contexts[1].messages] == ["user", "assistant", "tool"]


def test_transform_context_failure_ends_run_with_error() -> None:
    async def boom(messages):
        raise ValueError("compaction broke")

    provider = FakeProvider([AssistantMessage(content="never", finish_reason="stop")])
    context = AgentContext(system_prompt="s", messages=[], tools=[])
    config = _config()
    config.transform_context = boom

    result = _run_loop(context, config, provider, UserMessage(content="hi"))

    assert result.stop_reason == "error"
    assert result.error_message == "transform_context failed: compaction broke"
    assert provider.contexts == []
    assert [m.role for m in result.new_messages] == ["user"]


def test_output_schema_is_passed_to_provider_options() -> None:
    schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    seen = []

    class RecordingProvider:
        async def stream(self, *, model, context, options):
            seen.append(options.output_schema)
            yield DoneEvent(message=AssistantMessage(content="{}", finish_reason="stop"))

    context = AgentContext(system_prompt="s", messages=[], tools=[])
    config = _config()

    _run_loop(context, config, RecordingProvider(), UserMessage(content="hi"))
    config.output_schema = schema
    _run_loop(context, config, RecordingProvider(), UserMessage(content="hi"))

    assert seen == [None, schema]

