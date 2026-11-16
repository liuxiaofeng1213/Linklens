from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ConversationResponse(BaseModel):
    """由 LinkLens 所有权映射和 Codex Thread 共同组成的会话信息。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str | None
    created_at: datetime
    updated_at: datetime


class SendMessageRequest(BaseModel):
    """用户发送给某个会话的消息。"""

    message: str = Field(min_length=1)

    @field_validator("message")
    @classmethod
    def reject_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message 不能只包含空白字符")
        return value


class ChatResponse(BaseModel):
    """一次 Codex Turn 完成后的响应。"""

    conversation_id: str
    turn_id: str
    content: str


class AssistantMessagePart(BaseModel):
    id: str
    text: str
    phase: Literal["commentary", "final_answer"] | None = None


class ConversationMessageResponse(BaseModel):
    """一条允许前端展示的脱敏会话历史消息。"""

    id: str
    turn_id: str
    role: Literal["user", "assistant"]
    content: str
    reasoning: str | None = None
    message_parts: list[AssistantMessagePart] = Field(default_factory=list)


class ConversationMessagesResponse(BaseModel):
    """某个 LinkLens 会话的可展示消息历史。"""

    conversation_id: str
    messages: list[ConversationMessageResponse]


class ChatStreamEvent(BaseModel):
    """后端通过 SSE 发送给前端的聊天事件。"""

    type: Literal[
        "started",
        "activity",
        "text_delta",
        "message_updated",
        "reasoning_delta",
        "conversation_updated",
        "completed",
        "cancelled",
        "error",
    ]
    conversation_id: str
    turn_id: str | None = None
    delta: str | None = None
    message_id: str | None = None
    phase: Literal["commentary", "final_answer"] | None = None
    text: str | None = None
    title: str | None = None
    activity_id: str | None = None
    activity_kind: Literal[
        "skill",
        "mcp_tool",
        "command",
        "web_search",
        "file_change",
        "dynamic_tool",
        "subagent",
    ] | None = None
    activity_name: str | None = None
    activity_label: str | None = None
    activity_status: Literal[
        "running",
        "completed",
        "failed",
        "declined",
    ] | None = None
    detail: str | None = None
    duration_ms: int | None = None
    message: str | None = None
