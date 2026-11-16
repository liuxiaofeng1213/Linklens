"""
    最小loop循环
"""

import asyncio
from contextlib import aclosing
from typing import Any, AsyncGenerator

from jsonschema.validators import validator_for

from .agent_type import (
    AgentContext,
    AgentEndEvent,
    AgentEvent,
    AgentLoopConfig,
    AgentTool,
    LoopResult,
    MessageEndEvent,
    MessageUpdateEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolResult,
)
from app.providers.models.context import Context
from app.providers.models.event import AssistantEvent, ErrorEvent
from app.providers.models.messages import AssistantMessage, Message, ToolCall, ToolMessage, UserMessage
from app.providers.models.model import CallOptions
from app.providers.base import LLMProvider


async def agent_loop(
    # 外部管理的上下文:system prompt、历史消息、可执行的工具
    context: AgentContext,
    # loop 的控制参数
    config: AgentLoopConfig,
    # 提供当前大模型的provider
    provider: LLMProvider,
    # 本轮用户输入,由外层创建
    prompt: UserMessage,
) -> AsyncGenerator[AgentEvent, None]:
    # 完整对话(历史 + 本轮输入),工作副本,不修改调用方传进来的列表
    transcript: list[Message] = [*context.messages, prompt]
    # 本次运行新增的消息,最后放进 LoopResult
    new_messages: list[Message] = [prompt]
    yield MessageEndEvent(message=prompt)

    # 按名字找工具:{名字: AgentTool}
    tools = {tool.tool_definition.name: tool for tool in context.tools}

    for _ in range(config.max_steps):
        # 1. 决定这一步发给模型的消息:transcript 是完整事实记录,始终不改;
        #    钩子只加工"发出去的那一份"(压缩、截断等),传副本防止它改到 transcript
        messages = transcript
        if config.transform_context is not None:
            try:
                messages = await config.transform_context(list(transcript))
            # 钩子是调用方的代码,出错时同样以 agent_end 收尾,不让异常穿出 loop
            except Exception as exc:
                yield AgentEndEvent(
                    result=LoopResult(
                        new_messages=new_messages,
                        stop_reason="error",
                        error_message=f"transform_context failed: {exc}",
                    )
                )
                return

        # AgentContext -> Context:provider 只需要工具的说明书,不需要 execute
        llm_context = Context(
            system_prompt=context.system_prompt,
            messages=messages,
            tools=[tool.tool_definition for tool in context.tools],
        )
        options = CallOptions(
            get_api_key=config.get_api_key,
            thinking_level=config.thinking_level,
            output_schema=config.output_schema,
        )

        # 2. 调用模型:增量事件边收边转发,终止事件里是最终消息
        assistant: AssistantMessage | None = None
        async with aclosing(_model_events(provider, config, llm_context, options)) as events:
            async for event in events:
                if event.type in ("done", "error"):
                    assistant = event.message
                    break
                yield MessageUpdateEvent(assistant_event=event)
        # _model_events 保证一定有终止事件
        assert assistant is not None

        transcript.append(assistant)
        new_messages.append(assistant)
        yield MessageEndEvent(message=assistant)

        # 3. 模型调用出问题,本轮结束
        if assistant.finish_reason in ("error", "aborted"):
            yield AgentEndEvent(
                result=LoopResult(
                    new_messages=new_messages,
                    stop_reason=assistant.finish_reason,
                    error_message=assistant.error_message,
                )
            )
            return

        # 没有工具调用等于完成本轮turn;length 说明回答被截断了
        if not assistant.tool_calls:
            yield AgentEndEvent(
                result=LoopResult(
                    new_messages=new_messages,
                    stop_reason="length" if assistant.finish_reason == "length" else "completed",
                    error_message=None,
                )
            )
            return

        # 4. 执行工具,结果作为 ToolMessage 追加
        for call in assistant.tool_calls:
            yield ToolExecutionStartEvent(tool_call=call)
            if assistant.finish_reason == "length":
                result = _truncated_tool_result(call)
            else:
                result = await _run_tool(tools, call, config.tool_timeout_sec)
            tool_message = ToolMessage(
                tool_call_id=call.id,
                tool_name=call.name,
                content=result.content,
                is_error=result.is_error,
            )
            transcript.append(tool_message)
            new_messages.append(tool_message)
            # 先让 Agent 保存工具结果，再通知调用方执行完成。
            yield MessageEndEvent(message=tool_message)
            yield ToolExecutionEndEvent(tool_call=call, result=result)

    yield AgentEndEvent(
        result=LoopResult(
            new_messages=new_messages,
            stop_reason="max_steps",
            error_message=None,
        )
    )


# 异步生成器不能 return 值,所以最终消息放在终止事件里交给 agent_loop
async def _model_events(
    provider: LLMProvider,
    config: AgentLoopConfig,
    context: Context,
    options: CallOptions,
) -> AsyncGenerator[AssistantEvent, None]:
    """转发 provider 的事件,并保证以唯一的 done/error 终止事件结束。"""
    try:
        stream = provider.stream(model=config.model, context=context, options=options)
        # 提前退出时关闭 provider 的流,释放连接
        async with aclosing(stream) as events:
            async for event in events:
                yield event
                if event.type in ("done", "error"):
                    return
    # provider 契约是不抛异常,但 get_api_key 等调用方传入的函数仍可能抛。
    # 取消(CancelledError)不是 Exception,会照常向外传播
    except Exception as exc:
        yield ErrorEvent(
            message=AssistantMessage(content="", finish_reason="error", error_message=str(exc))
        )
        return
    yield ErrorEvent(
        message=AssistantMessage(
            content="",
            finish_reason="error",
            error_message="provider stream ended without done/error event",
        )
    )


# 工具失败不是 loop 失败:所有问题都转成 is_error 的结果交给模型
async def _run_tool(
    tools: dict[str, AgentTool],
    call: ToolCall,
    default_timeout_sec: float | None,
) -> ToolResult:
    """执行工具"""
    tool = tools.get(call.name)
    if tool is None:
        return ToolResult(content=f"unknown tool: {call.name}", is_error=True)
    if call.arguments_error:
        return ToolResult(
            content=f"tool {call.name} was not executed: {call.arguments_error}",
            is_error=True,
        )
    error = _validate_arguments(tool.tool_definition.parameters, call.arguments)
    if error:
        return ToolResult(
            content=f"tool {call.name} was not executed: invalid arguments: {error}",
            is_error=True,
        )
    # 工具自己声明的上限优先,没有声明就用 loop 的默认值;None 表示不限时
    timeout_sec = tool.timeout_sec if tool.timeout_sec is not None else default_timeout_sec
    try:
        # 超时后 wait_for 会取消工具的协程,等它清理完再抛 TimeoutError
        return await asyncio.wait_for(tool.execute(call.id, call.arguments), timeout_sec)
    # 3.10 里 asyncio.TimeoutError 还不是内置 TimeoutError,两个版本都要接住
    except asyncio.TimeoutError as exc:
        # 没设上限却收到超时,说明是工具内部自己抛的,按普通失败处理
        if timeout_sec is None:
            return ToolResult(content=f"tool {call.name} failed: {exc or 'timed out'}", is_error=True)
        return ToolResult(
            content=(
                f"tool {call.name} timed out after {timeout_sec:g}s and was cancelled. "
                "It may have partially completed."
            ),
            is_error=True,
        )
    except Exception as exc:
        return ToolResult(content=f"tool {call.name} failed: {exc}", is_error=True)


def _validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """按工具声明的 JSON Schema 校验参数,返回错误描述;通过返回 None"""
    validator = validator_for(schema)(schema)
    errors = sorted(validator.iter_errors(arguments), key=lambda e: list(map(str, e.path)))
    if not errors:
        return None
    return "; ".join(f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors)


def _truncated_tool_result(call: ToolCall) -> ToolResult:
    """回答被截断不执行，统一返回prompt，让模型重新发起"""
    return ToolResult(
        content=(
            f"tool {call.name} was not executed: the response hit the output token limit, "
            "so its arguments may be truncated. Re-issue the tool call with complete arguments."
        ),
        is_error=True,
    )
