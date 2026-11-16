"""
    assistant 事件流:provider 流式输出时产生的事件
"""

from dataclasses import dataclass
from typing import Literal

from .messages import AssistantMessage, ToolCall


@dataclass(kw_only=True)
class TextDeltaEvent:
    type: Literal["text_delta"] = "text_delta"
    delta: str


@dataclass(kw_only=True)
class ToolCallStartEvent:
    type: Literal["toolcall_start"] = "toolcall_start"
    id: str
    name: str


@dataclass(kw_only=True)
class ToolCallEndEvent:
    type: Literal["toolcall_end"] = "toolcall_end"
    tool_call: ToolCall


@dataclass(kw_only=True)
class DoneEvent:
    type: Literal["done"] = "done"
    message: AssistantMessage


@dataclass(kw_only=True)
class ErrorEvent:
    type: Literal["error"] = "error"
    message: AssistantMessage


AssistantEvent = (
    TextDeltaEvent
    | ToolCallStartEvent
    | ToolCallEndEvent
    | DoneEvent
    | ErrorEvent
)