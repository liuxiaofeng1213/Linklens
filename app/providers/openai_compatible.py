"""
    1.将 Context 转成 openai compatible 的请求体
    2.发送流式 http 请求
    3.将 SSE 事件流转成 AssistantEvent,最后产出完整的 AssistantMessage
"""

import json
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, AsyncIterator, Iterator

import httpx

from .models.context import Context, ToolDefinition
from .models.messages import AssistantMessage, Message, ToolCall
from .models.model import CallOptions, Model
from .models.event import (
    AssistantEvent,
    DoneEvent,
    ErrorEvent,
    TextDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)


_ENDPOINT = "/chat/completions"
# 错误体可能是整页 HTML,截断避免撑爆日志和历史消息
_MAX_ERROR_BODY = 2000
# 连接 10 秒;其余(含两次收到数据之间的间隔)120 秒
_TIMEOUT = httpx.Timeout(120.0, connect=10.0)

# openai 的 finish_reason -> 我们自己的 finish_reason;不在表里的(如 content_filter)按 error 处理
_FINISH_REASONS = {
    "stop": "stop",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "length",
}


@dataclass
class _StreamState:
    content: str = ""
    tool_calls: dict[int, dict] = field(default_factory=dict)
    started: set[int] = field(default_factory=set)
    raw_reason: str | None = None
    saw_done: bool = False


# 不保存对话状态:连接信息来自 Model,密钥来自 CallOptions,每次调用都带进来
class OpenAICompatibleProvider:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        # 传入的 client 由调用方创建和关闭,可复用连接池;不传则每次调用新建并关闭
        self._client = client

    async def stream(
        self,
        *,
        model: Model,
        context: Context,
        options: CallOptions,
    ) -> AsyncGenerator[AssistantEvent, None]:
        state = _StreamState()
        try:
            payload = self._build_payload(model, context, options)
            # 调用方提前 aclose 时,async with 负责关闭响应并释放连接
            async with self._open_stream(model, options, payload) as response:
                if response.status_code >= 400:
                    # 流式响应要先读完 body 才能取错误内容
                    await response.aread()
                    yield ErrorEvent(message=self._http_error_message(response))
                    return
                async for event in self._read_events(response, state):
                    yield event
            for event in self._finish(state):
                yield event
        # ValueError 覆盖 chunk 不是合法 JSON 的情况
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            yield ErrorEvent(
                message=AssistantMessage(
                    content=state.content,
                    finish_reason="error",
                    error_message=str(exc),
                )
            )

    def _build_payload(self, model: Model, context: Context, options: CallOptions) -> dict:
        messages: list[dict[str, Any]] = []
        messages.append({"role": "system", "content": context.system_prompt})
        messages.extend(
            self._to_openai_message(item)
            for item in context.messages
            if not(item.role == "assistant" and item.finish_reason in ("error", "aborted"))
            )

        payload: dict[str, Any] = {
            "model": model.id,
            "messages": messages,
        }

        payload["stream"] = True

        # 只有支持推理的模型,并且没有关闭推理时,才发送 reasoning_effort
        if model.reasoning and options.thinking_level != "none":
            payload["reasoning_effort"] = options.thinking_level

        if context.tools:
            payload["tools"] = [self._to_openai_tool(tool) for tool in context.tools]

        # strict 让服务端保证输出符合 schema;它要求每个 object 都写
        # additionalProperties=false 且所有字段都在 required 里,否则服务端返回 400
        if options.output_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "output",
                    "strict": True,
                    "schema": options.output_schema,
                },
            }
        return payload

    def _to_openai_tool(self, tool: ToolDefinition) -> dict:
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }

    @asynccontextmanager
    async def _open_stream(
        self,
        model: Model,
        options: CallOptions,
        payload: dict,
    ) -> AsyncIterator[httpx.Response]:
        """发起流式请求;退出时关闭响应,以及本次临时创建的 client。"""
        url = model.base_url.rstrip("/")
        if not url.endswith(_ENDPOINT):
            url += _ENDPOINT
        headers = {
            "Authorization": f"Bearer {options.get_api_key()}",
            "Content-Type": "application/json",
        }
        async with AsyncExitStack() as stack:
            client = self._client or await stack.enter_async_context(httpx.AsyncClient())
            yield await stack.enter_async_context(
                client.stream("POST", url, headers=headers, json=payload, timeout=_TIMEOUT)
            )

    async def _read_events(
        self,
        response: httpx.Response,
        state: _StreamState,
    ) -> AsyncGenerator[AssistantEvent, None]:
        """逐行读取 SSE,边累积到 state 边产出增量事件;不产出终止事件。"""
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[len("data:"):].strip()
            if data == "[DONE]":
                state.saw_done = True
                return

            chunk = json.loads(data)
            if not isinstance(chunk, dict):
                raise RuntimeError(f"unexpected LLM stream chunk: {data[:_MAX_ERROR_BODY]}")
            if "error" in chunk:
                raise RuntimeError(_message_from_error_body(chunk) or data[:_MAX_ERROR_BODY])

            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}

            text = delta.get("content")
            if text:
                state.content += text
                yield TextDeltaEvent(delta=text)

            for part in delta.get("tool_calls") or []:
                started = self._merge_tool_call(state, part)
                if started is not None:
                    yield started

            if choice.get("finish_reason"):
                state.raw_reason = choice["finish_reason"]

    def _merge_tool_call(self, state: _StreamState, part: dict) -> ToolCallStartEvent | None:
        """把一个 tool call 分片合并进 state;id 和 name 第一次齐全时返回 start 事件。"""
        index = part.get("index", 0)
        call = state.tool_calls.setdefault(index, {"function": {"arguments": ""}})
        if part.get("id"):
            call["id"] = part["id"]
        function = part.get("function") or {}
        if function.get("name"):
            call["function"]["name"] = function["name"]
        if function.get("arguments"):
            call["function"]["arguments"] += function["arguments"]

        if index not in state.started and call.get("id") and call["function"].get("name"):
            state.started.add(index)
            return ToolCallStartEvent(id=call["id"], name=call["function"]["name"])
        return None

    def _finish(self, state: _StreamState) -> Iterator[AssistantEvent]:
        """流读完后组装最终消息,产出 toolcall_end 和唯一的终止事件。"""
        # 既没有 [DONE] 也没有 finish_reason:连接中途断开,已收到的 tool call 参数可能不完整
        if not state.saw_done and state.raw_reason is None:
            yield ErrorEvent(
                message=AssistantMessage(
                    content=state.content,
                    finish_reason="error",
                    error_message="stream ended before completion",
                )
            )
            return

        # 先全部转换再产出:_to_tool_call 可能抛错,不能在产出一半事件后才失败
        tool_calls = [self._to_tool_call(state.tool_calls[i]) for i in sorted(state.tool_calls)]
        for call in tool_calls:
            yield ToolCallEndEvent(tool_call=call)

        message = _final_message(state.content, tool_calls, state.raw_reason)
        if message.finish_reason == "error":
            yield ErrorEvent(message=message)
        else:
            yield DoneEvent(message=message)

    def _to_tool_call(self, call: dict) -> ToolCall:
        function = call.get("function") or {}
        # 没有 id 就没法回填 ToolMessage,没有 name 就不知道调谁,只能整条消息报错
        try:
            call_id = call["id"]
            name = function["name"]
        except KeyError as exc:
            raise RuntimeError(f"tool call is missing {exc}") from exc

        # 参数不合法只影响这一个调用:交给 loop 作为工具错误回填给模型
        arguments, arguments_error = _parse_tool_arguments(function.get("arguments"))
        return ToolCall(
            id=call_id,
            name=name,
            arguments=arguments,
            arguments_error=arguments_error,
        )

    # message 的 openai 协议转化
    def _to_openai_message(self, message: Message) -> dict:
        """
            openai 协议转化
        """
        if message.role == "tool":
            return {
                "role": "tool",
                "tool_call_id": message.tool_call_id,
                "content": self._as_text(message.content),
            }
        if message.role == "assistant":
            payload: dict[str, Any] = {
                "role": "assistant",
                # 只有 tool call 没有文字时,openai 要求 content 为 null
                "content": message.content or None,
            }
            if message.tool_calls:
                payload["tool_calls"] = [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments, ensure_ascii=False),
                        },
                    }
                    for call in message.tool_calls
                ]
            return payload
        return {
            "role": "user",
            "content": self._as_text(message.content),
        }

    # 转换成字符串
    def _as_text(self, content: object) -> str:
        """将内容转换为字符串"""
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        return json.dumps(content, ensure_ascii=False)

    def _http_error_message(self, response: httpx.Response) -> AssistantMessage:
        return AssistantMessage(
            content="",
            finish_reason="error",
            error_message=self._extract_http_error(response),
        )

    @staticmethod
    def _extract_http_error(response: httpx.Response) -> str:
        """状态码始终保留;能抽出 message 就用 message,抽不出就用原始文本。"""
        prefix = f"HTTP {response.status_code}"
        try:
            message = _message_from_error_body(response.json())
        except ValueError:
            message = None
        detail = (message or response.text or "").strip()[:_MAX_ERROR_BODY]
        return f"{prefix}: {detail}" if detail else prefix


def _final_message(content: str, tool_calls: list[ToolCall], raw_reason: str | None) -> AssistantMessage:
    # 如实映射 finish_reason,不因为有 tool call 就改成 tool_use:
    # length 时参数可能被截断,要让 loop 知道
    if raw_reason is None:
        # 部分兼容服务不返回 finish_reason,只能按内容推断
        finish_reason = "tool_use" if tool_calls else "stop"
    elif raw_reason in _FINISH_REASONS:
        finish_reason = _FINISH_REASONS[raw_reason]
    else:
        return AssistantMessage(
            content=content,
            tool_calls=tool_calls,
            finish_reason="error",
            error_message=f"provider finish_reason: {raw_reason}",
        )
    return AssistantMessage(content=content, tool_calls=tool_calls, finish_reason=finish_reason)


def _parse_tool_arguments(raw: object) -> tuple[dict[str, Any], str | None]:
    """返回 (arguments, arguments_error),不抛异常。"""
    # 无参工具可能返回 null 或空字符串
    if raw is None or raw == "":
        return {}, None
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            return {}, f"tool arguments are not valid JSON ({exc.msg}): {raw[:_MAX_ERROR_BODY]}"
    else:
        # 部分兼容服务直接返回对象
        value = raw
    if not isinstance(value, dict):
        return {}, f"tool arguments must be a JSON object: {str(raw)[:_MAX_ERROR_BODY]}"
    return value, None


def _message_from_error_body(body: object) -> str | None:
    # OpenAI: {"error": {"message": "..."}}
    # 部分厂商: {"error": "..."} / {"message": "..."} / "..."
    if isinstance(body, str) and body.strip():
        return body.strip()
    if not isinstance(body, dict):
        return None

    err = body.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or err.get("msg")
        if msg:
            return str(msg)
    elif isinstance(err, str) and err.strip():
        return err.strip()

    for key in ("message", "msg", "detail"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None
