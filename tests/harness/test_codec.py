import copy
import json
from dataclasses import is_dataclass

import pytest

from app.harness.session.storage.codec import decode_message, encode_message
from app.providers.models.messages import AssistantMessage, ToolCall, ToolMessage, UserMessage


pytestmark = pytest.mark.unit


def example_messages():
    return [
        UserMessage(content="你好\n🙂"),
        AssistantMessage(
            content="调用工具", finish_reason="tool_use", tool_calls=[
                ToolCall(id="call_1", name="lookup", arguments={
                    "nested": {"values": [None, True, False, 0, -12, 1.25, "中文"]},
                }),
                ToolCall(id="call_2", name="broken", arguments={},
                         arguments_error="truncated JSON"),
            ],
        ),
        ToolMessage(tool_call_id="call_1", tool_name="lookup", content="result"),
        ToolMessage(tool_call_id="call_2", tool_name="broken", content="failed", is_error=True),
        *[AssistantMessage(content="", finish_reason=reason, error_message="detail")
          for reason in ("stop", "length", "aborted", "error")],
    ]


@pytest.mark.parametrize("message", example_messages())
def test_roundtrip_restores_dataclasses_and_every_field(message):
    payload = encode_message(message)
    assert payload["v"] == 1
    assert payload["type"] == message.role
    restored = decode_message(json.loads(json.dumps(payload)))
    assert type(restored) is type(message)
    assert is_dataclass(restored)
    assert restored == message
    if isinstance(restored, AssistantMessage):
        assert all(type(call) is ToolCall for call in restored.tool_calls)


def test_codec_detaches_nested_arguments_in_both_directions():
    message = AssistantMessage(content="", finish_reason="tool_use", tool_calls=[
        ToolCall(id="c", name="t", arguments={"items": [1]}),
    ])
    payload = encode_message(message)
    message.tool_calls[0].arguments["items"].append(2)
    assert payload["message"]["tool_calls"][0]["arguments"] == {"items": [1]}
    restored = decode_message(payload)
    payload["message"]["tool_calls"][0]["arguments"]["items"].append(3)
    assert restored.tool_calls[0].arguments == {"items": [1]}


@pytest.mark.parametrize("arguments", [
    {"tuple": (1, 2)}, {1: "not a string key"}, {"value": float("nan")},
    {"value": float("inf")}, {"value": object()}, {"value": {1, 2}}, [],
])
def test_non_json_or_non_object_arguments_are_rejected(arguments):
    message = AssistantMessage(content="", finish_reason="tool_use", tool_calls=[
        ToolCall(id="c", name="t", arguments=arguments),
    ])
    with pytest.raises(ValueError):
        encode_message(message)


def test_cyclic_arguments_are_rejected():
    arguments = {}
    arguments["cycle"] = arguments
    with pytest.raises(ValueError, match="cyclic"):
        encode_message(AssistantMessage(content="", finish_reason="tool_use", tool_calls=[
            ToolCall(id="c", name="t", arguments=arguments),
        ]))


@pytest.mark.parametrize("field,value", [
    ("v", 2), ("v", True), ("type", "system"), ("type", []), ("message", None),
])
def test_invalid_envelope_is_rejected(field, value):
    payload = encode_message(UserMessage(content="hi"))
    payload[field] = value
    with pytest.raises(ValueError):
        decode_message(payload)


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(extra="unknown"),
    lambda p: p["message"].update(extra="unknown"),
    lambda p: p["message"].pop("error_message"),
    lambda p: p["message"].update(role="user"),
    lambda p: p["message"].update(content=12),
    lambda p: p["message"].update(finish_reason="unknown"),
    lambda p: p["message"].update(error_message=False),
    lambda p: p["message"].update(tool_calls={}),
    lambda p: p["message"]["tool_calls"][0].update(arguments=[]),
    lambda p: p["message"]["tool_calls"][0].update(arguments_error=1),
    lambda p: p["message"]["tool_calls"][0].update(id=None),
    lambda p: p["message"]["tool_calls"][0].update(name=12),
])
def test_corrupt_or_unknown_fields_are_not_silently_dropped(mutate):
    payload = encode_message(example_messages()[1])
    mutate(payload)
    with pytest.raises(ValueError):
        decode_message(payload)


def test_invalid_tool_boolean_and_message_objects_are_rejected():
    message = ToolMessage(tool_call_id="c", tool_name="t", content="", is_error=1)
    with pytest.raises(ValueError, match="boolean"):
        encode_message(message)
    with pytest.raises(ValueError, match="unsupported message"):
        encode_message({"role": "user", "content": "hi"})
    with pytest.raises(ValueError, match="ToolCall"):
        encode_message(AssistantMessage(content="", finish_reason="tool_use", tool_calls=[{}]))


def test_input_payload_is_not_mutated():
    payload = encode_message(example_messages()[1])
    original = copy.deepcopy(payload)
    decode_message(payload)
    assert payload == original
