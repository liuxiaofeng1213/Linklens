"""
    agent messages 数据结构
"""

from dataclasses import dataclass, field
from typing import Literal, Any


# -----------tool 结构------------
# tool由llm一次调用
@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # 参数解析失败的原因;有值时 arguments 为空,工具不会被执行
    arguments_error: str | None = None

# -----------message 结构------------

# 用户消息
@dataclass(kw_only=True)
class UserMessage:
    role: Literal["user"] = "user"
    content: str

# LLM回复信息
@dataclass(kw_only=True)
class AssistantMessage:
    role: Literal["assistant"] = "assistant"
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: Literal["stop", "tool_use", "length", "aborted", "error"]
    error_message: str | None = None


# 工具调用信息
@dataclass(kw_only=True)
class ToolMessage:
    role: Literal["tool"] = "tool"
    tool_call_id: str
    tool_name: str
    content: str
    is_error: bool = False

# 作为总消息体，包含所有消息类型
Message = UserMessage | AssistantMessage | ToolMessage
