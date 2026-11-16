"""
    定义agent loop所需要用到的类型
"""

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

from app.providers.models.context import ToolDefinition
from app.providers.models.event import AssistantEvent
from app.providers.models.messages import Message, ToolCall
from app.providers.models.model import Model


@dataclass
class LoopResult:
    new_messages: list[Message]
    stop_reason: Literal["completed", "error", "aborted", "length", "max_steps"]
    error_message: str | None = None

@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    # 给 UI 或日志用,不发给模型
    details: Any = None


# 带执行函数的工具:tool_definition 给模型看,execute 给 loop 用
@dataclass
class AgentTool:
    tool_definition: ToolDefinition
    # 异步函数,参数: (tool_call_id, arguments) -> ToolResult
    execute: Callable[[str, dict[str, Any]], Awaitable[ToolResult]]
    # 这个工具单次执行的时间上限(秒);None 表示用 AgentLoopConfig.tool_timeout_sec
    timeout_sec: float | None = None


# loop 手里的上下文;调用模型前转成 models.context.Context
@dataclass(kw_only=True)
class AgentContext:
    system_prompt: str
    messages: list[Message]
    tools: list[AgentTool]


# loop 的控制参数
@dataclass(kw_only=True)
class AgentLoopConfig:
    model: Model
    get_api_key: Callable[[], str]
    thinking_level: Literal["none", "low", "medium", "high"] = "medium"
    max_steps: int = 150
    # 工具单次执行的默认时间上限(秒),工具自己的 timeout_sec 优先;None 表示不限时
    tool_timeout_sec: float | None = 45.0
    # 调用模型前加工消息列表的钩子:收到完整 transcript 的副本,返回这一步实际发给模型的消息。
    # 用来做压缩、截断等;None 表示原样发送
    transform_context: Callable[[list[Message]], Awaitable[list[Message]]] | None = None
    # 要求模型的最终回答是符合这个 JSON Schema 的 JSON;None 表示普通文本(聊天)
    output_schema: dict[str, Any] | None = None


# -----------loop 对外产出的事件------------

# 模型生成过程中的增量(text_delta / toolcall_start / toolcall_end),原样透传 provider 事件
@dataclass(kw_only=True)
class MessageUpdateEvent:
    type: Literal["message_update"] = "message_update"
    assistant_event: AssistantEvent


# 一条消息落定;按顺序收集所有 message_end 就得到 LoopResult.new_messages
@dataclass(kw_only=True)
class MessageEndEvent:
    type: Literal["message_end"] = "message_end"
    message: Message


@dataclass(kw_only=True)
class ToolExecutionStartEvent:
    type: Literal["tool_execution_start"] = "tool_execution_start"
    tool_call: ToolCall


@dataclass(kw_only=True)
class ToolExecutionEndEvent:
    type: Literal["tool_execution_end"] = "tool_execution_end"
    tool_call: ToolCall
    result: ToolResult


# 一定是最后一个事件,且只有一个
@dataclass(kw_only=True)
class AgentEndEvent:
    type: Literal["agent_end"] = "agent_end"
    result: LoopResult


AgentEvent = (
    MessageUpdateEvent
    | MessageEndEvent
    | ToolExecutionStartEvent
    | ToolExecutionEndEvent
    | AgentEndEvent
)
