"""Versioned, strict JSON codec for the existing Provider dataclasses."""

import json
import math
from typing import Any

from app.providers.models.messages import (
    AssistantMessage, Message, ToolCall, ToolMessage, UserMessage,
)


def encode_message(message: Message) -> dict[str, Any]:
    if isinstance(message, UserMessage):
        kind = "user"
        data = {"role": message.role, "content": message.content}
    elif isinstance(message, AssistantMessage):
        kind = "assistant"
        if type(message.tool_calls) is not list or any(
            not isinstance(call, ToolCall) for call in message.tool_calls
        ):
            raise ValueError("tool_calls must be a list of ToolCall objects")
        data = {
            "role": message.role, "content": message.content,
            "finish_reason": message.finish_reason, "error_message": message.error_message,
            "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": call.arguments,
                 "arguments_error": call.arguments_error}
                for call in message.tool_calls
            ],
        }
    elif isinstance(message, ToolMessage):
        kind = "tool"
        data = {
            "role": message.role, "content": message.content,
            "tool_call_id": message.tool_call_id, "tool_name": message.tool_name,
            "is_error": message.is_error,
        }
    else:
        raise ValueError(f"unsupported message type: {type(message).__name__}")
    payload = _json_copy({"v": 1, "type": kind, "message": data})
    _decode_payload(payload)
    return payload


def decode_message(payload: dict[str, Any]) -> Message:
    return _decode_payload(_json_copy(payload))


def _decode_payload(payload: Any) -> Message:
    envelope = _object(payload, {"v", "type", "message"}, "payload")
    if type(envelope["v"]) is not int or envelope["v"] != 1:
        raise ValueError("unsupported message format version")
    kind = _string(envelope["type"], "type")
    fields = {"role", "content"}
    if kind == "assistant":
        fields |= {"tool_calls", "finish_reason", "error_message"}
    elif kind == "tool":
        fields |= {"tool_call_id", "tool_name", "is_error"}
    elif kind != "user":
        raise ValueError(f"unsupported message type: {kind}")
    data = _object(envelope["message"], fields, "message")
    if data["role"] != kind:
        raise ValueError("message role does not match its type")
    content = _string(data["content"], "content")
    if kind == "user":
        return UserMessage(content=content)
    if kind == "tool":
        if type(data["is_error"]) is not bool:
            raise ValueError("is_error must be a boolean")
        return ToolMessage(
            content=content, tool_call_id=_string(data["tool_call_id"], "tool_call_id"),
            tool_name=_string(data["tool_name"], "tool_name"), is_error=data["is_error"],
        )
    finish_reason = _string(data["finish_reason"], "finish_reason")
    if finish_reason not in ("stop", "tool_use", "length", "aborted", "error"):
        raise ValueError(f"unsupported finish_reason: {finish_reason}")
    if type(data["tool_calls"]) is not list:
        raise ValueError("tool_calls must be a list")
    calls = []
    for item in data["tool_calls"]:
        call = _object(item, {"id", "name", "arguments", "arguments_error"}, "tool_call")
        if type(call["arguments"]) is not dict:
            raise ValueError("arguments must be an object")
        calls.append(ToolCall(
            id=_string(call["id"], "tool_call.id"),
            name=_string(call["name"], "tool_call.name"),
            arguments=call["arguments"],
            arguments_error=_nullable_string(call["arguments_error"], "arguments_error"),
        ))
    return AssistantMessage(
        content=content, tool_calls=calls, finish_reason=finish_reason,
        error_message=_nullable_string(data["error_message"], "error_message"),
    )


def _object(value: Any, fields: set[str], name: str) -> dict[str, Any]:
    if type(value) is not dict or set(value) != fields:
        raise ValueError(f"{name} must be an object with fields {sorted(fields)}")
    return value


def _string(value: Any, name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{name} must be a string")
    return value


def _nullable_string(value: Any, name: str) -> str | None:
    return None if value is None else _string(value, name)


def _json_copy(value: Any) -> Any:
    # Reject Python values that json.dumps would silently coerce (tuple, int keys,
    # dataclasses, etc.). Also detach nested arguments from the caller's objects.
    def check(item: Any) -> None:
        if item is None or type(item) in (str, bool, int):
            return
        if type(item) is float and math.isfinite(item):
            return
        if type(item) is list:
            for child in item:
                check(child)
            return
        if type(item) is dict and all(type(key) is str for key in item):
            for child in item.values():
                check(child)
            return
        raise ValueError("message payload must contain only finite JSON values and string keys")

    try:
        check(value)
        return json.loads(json.dumps(value, allow_nan=False))
    except RecursionError as exc:
        raise ValueError("message payload is cyclic or too deeply nested") from exc
