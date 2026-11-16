# tests/test_openai_compatible_provider.py
import asyncio
import json

import httpx

from app.providers.models.context import Context, ToolDefinition
from app.providers.models.messages import (
    AssistantMessage,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from app.providers.models.model import CallOptions, Model
from app.providers.openai_compatible import OpenAICompatibleProvider


def _provider() -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider()


def _model(reasoning: bool = True) -> Model:
    return Model(
        id="deepseek-flash",
        base_url="https://api.example.com/v1",
        api="openai",
        reasoning=reasoning,
    )


def _options(thinking_level: str = "low") -> CallOptions:
    return CallOptions(get_api_key=lambda: "test-key", thinking_level=thinking_level)


def _read_stream(response) -> AssistantMessage:
    """将原有响应用例转成 SSE，验证公开的 stream() 入口。"""
    choice = response.json()["choices"][0]
    delta = dict(choice["message"])
    if delta.get("tool_calls"):
        delta["tool_calls"] = [
            {**call, "index": index} for index, call in enumerate(delta["tool_calls"])
        ]
    chunk = {"choices": [{"delta": delta, "finish_reason": choice.get("finish_reason")}]}
    body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
    events = _stream_events(lambda request: httpx.Response(200, content=body))
    assert events[-1].type in ("done", "error")
    return events[-1].message


def _stream_events(handler) -> list:
    """用 MockTransport 代替真实网络,走完整的 stream() 请求路径。"""
    async def run() -> list:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = OpenAICompatibleProvider(client=client)
            return [
                event
                async for event in provider.stream(
                    model=_model(),
                    context=Context(system_prompt="s", messages=[], tools=[]),
                    options=_options(),
                )
            ]

    return asyncio.run(run())


def test_to_openai_message_user() -> None:
    result = _provider()._to_openai_message(UserMessage(content="hi"))
    assert result == {"role": "user", "content": "hi"}


def test_to_openai_message_tool() -> None:
    result = _provider()._to_openai_message(
        ToolMessage(tool_call_id="call_1", tool_name="get_weather", content="sunny")
    )
    assert result == {"role": "tool", "tool_call_id": "call_1", "content": "sunny"}


def test_to_openai_message_assistant_with_tool_calls() -> None:
    result = _provider()._to_openai_message(
        AssistantMessage(
            content="",
            tool_calls=[ToolCall(id="call_1", name="get_weather", arguments={"city": "Shanghai"})],
            finish_reason="tool_use",
        )
    )
    assert result["content"] is None
    assert result["tool_calls"][0]["function"]["name"] == "get_weather"
    assert result["tool_calls"][0]["function"]["arguments"] == '{"city": "Shanghai"}'


def test_build_payload_system_prompt_and_tools() -> None:
    context = Context(
        system_prompt="s",
        messages=[UserMessage(content="hi")],
        tools=[ToolDefinition(name="t", description="d", parameters={"type": "object"})],
    )
    payload = _provider()._build_payload(_model(), context, _options())
    assert payload["model"] == "deepseek-flash"
    assert payload["messages"][0] == {"role": "system", "content": "s"}
    assert payload["messages"][1] == {"role": "user", "content": "hi"}
    assert payload["reasoning_effort"] == "low"
    assert payload["tools"][0]["function"]["name"] == "t"


def test_build_payload_skips_reasoning_when_unsupported_or_none() -> None:
    context = Context(system_prompt="", messages=[UserMessage(content="hi")], tools=[])
    assert "reasoning_effort" not in _provider()._build_payload(_model(reasoning=False), context, _options())
    assert "reasoning_effort" not in _provider()._build_payload(_model(), context, _options("none"))
    assert "tools" not in _provider()._build_payload(_model(), context, _options())


def test_stream_tool_calls() -> None:
    class FakeResponse:
        def json(self):
            return {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_weather",
                                        "arguments": '{"city": "Shanghai"}',
                                    },
                                }
                            ],
                        },
                    }
                ]
            }

    result = _read_stream(FakeResponse())
    assert result.content == ""
    assert result.finish_reason == "tool_use"
    assert result.tool_calls == [
        ToolCall(id="call_1", name="get_weather", arguments={"city": "Shanghai"})
    ]


def test_stream_text() -> None:
    class FakeResponse:
        def json(self):
            return {"choices": [{"finish_reason": "stop", "message": {"content": "hello"}}]}

    result = _read_stream(FakeResponse())
    assert result.content == "hello"
    assert result.tool_calls == []
    assert result.finish_reason == "stop"


class _JsonResponse:
    def __init__(self, data: dict) -> None:
        self._data = data

    def json(self) -> dict:
        return self._data


def _tool_call_response(finish_reason, arguments='{"city": "Shanghai"}', content=None) -> _JsonResponse:
    choice = {
        "message": {
            "content": content,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": arguments},
                }
            ],
        },
    }
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return _JsonResponse({"choices": [choice]})


def test_stream_length_is_not_overridden_by_tool_calls() -> None:
    result = _read_stream(_tool_call_response("length"))
    assert result.finish_reason == "length"
    assert len(result.tool_calls) == 1


def test_stream_infers_tool_use_without_finish_reason() -> None:
    result = _read_stream(_tool_call_response(None))
    assert result.finish_reason == "tool_use"


def test_stream_unknown_finish_reason_is_error() -> None:
    response = _JsonResponse(
        {"choices": [{"finish_reason": "content_filter", "message": {"content": "partial"}}]}
    )
    result = _read_stream(response)
    assert result.finish_reason == "error"
    assert result.error_message == "provider finish_reason: content_filter"
    assert result.content == "partial"


def test_stream_invalid_arguments_keeps_message() -> None:
    response = _tool_call_response("tool_calls", arguments='{"city": "Shang', content="checking")
    result = _read_stream(response)
    assert result.finish_reason == "tool_use"
    assert result.content == "checking"
    call = result.tool_calls[0]
    assert call.arguments == {}
    assert "not valid JSON" in call.arguments_error


def test_stream_non_object_arguments() -> None:
    result = _read_stream(_tool_call_response("tool_calls", arguments="[1, 2]"))
    assert "must be a JSON object" in result.tool_calls[0].arguments_error


def test_stream_empty_arguments_is_ok() -> None:
    result = _read_stream(_tool_call_response("tool_calls", arguments=""))
    call = result.tool_calls[0]
    assert call.arguments == {}
    assert call.arguments_error is None


def test_stream_tool_call_missing_id_returns_error() -> None:
    response = _JsonResponse(
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": "{}"}}]},
                }
            ]
        }
    )
    result = _read_stream(response)
    assert result.finish_reason == "error"
    assert "missing" in result.error_message


def _http_response(status: int, body: bytes) -> httpx.Response:
    return httpx.Response(status, content=body)


def test_http_error_keeps_status_and_openai_message() -> None:
    response = _http_response(400, b'{"error":{"message":"Model Not Exist"}}')
    result = _provider()._http_error_message(response)
    assert result.finish_reason == "error"
    assert result.error_message == "HTTP 400: Model Not Exist"


def test_http_error_json_without_message_falls_back_to_body() -> None:
    response = _http_response(500, b'{"code":50001,"errMsg":"upstream overloaded"}')
    message = _provider()._http_error_message(response).error_message
    assert message.startswith("HTTP 500: ")
    assert "upstream overloaded" in message


def test_http_error_non_json_body_is_truncated() -> None:
    response = _http_response(502, b"<html>" + b"x" * 5000 + b"</html>")
    message = _provider()._http_error_message(response).error_message
    assert message.startswith("HTTP 502: <html>")
    assert len(message) <= len("HTTP 502: ") + 2000


def test_http_error_empty_body_only_status() -> None:
    response = _http_response(503, b"")
    assert _provider()._http_error_message(response).error_message == "HTTP 503"


def test_stream_sends_request_to_chat_completions_with_bearer_key() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

    events = _stream_events(handler)

    assert [e.type for e in events] == ["text_delta", "done"]
    assert str(seen[0].url) == "https://api.example.com/v1/chat/completions"
    assert seen[0].headers["Authorization"] == "Bearer test-key"
    assert json.loads(seen[0].content)["stream"] is True


def test_stream_http_error_reads_body_before_reporting() -> None:
    events = _stream_events(
        lambda request: httpx.Response(429, content=b'{"error":{"message":"rate limited"}}')
    )

    assert [e.type for e in events] == ["error"]
    assert events[0].message.error_message == "HTTP 429: rate limited"


def test_stream_network_failure_becomes_error_event() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    events = _stream_events(handler)

    assert [e.type for e in events] == ["error"]
    assert "connection refused" in events[0].message.error_message


def test_stream_cut_off_before_done_is_error_with_partial_content() -> None:
    events = _stream_events(
        lambda request: httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"par"}}]}\n\n')
    )

    assert [e.type for e in events] == ["text_delta", "error"]
    assert events[-1].message.content == "par"
    assert events[-1].message.error_message == "stream ended before completion"


def test_build_payload_output_schema_is_optional() -> None:
    context = Context(system_prompt="", messages=[UserMessage(content="hi")], tools=[])
    schema = {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
        "additionalProperties": False,
    }

    assert "response_format" not in _provider()._build_payload(_model(), context, _options())

    options = CallOptions(get_api_key=lambda: "test-key", output_schema=schema)
    payload = _provider()._build_payload(_model(), context, options)
    assert payload["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "output", "strict": True, "schema": schema},
    }

