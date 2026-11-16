"""
    输入模型的上下文信息
"""

from dataclasses import dataclass
from typing import Any

from .messages import Message

@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class Context:
    system_prompt: str
    messages: list[Message]
    tools: list[ToolDefinition]


