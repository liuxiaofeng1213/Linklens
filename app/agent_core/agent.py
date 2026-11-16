"""
    保存对话历史。
    保存模型、工具和系统提示配置。
    每次收到输入时调用 Loop。
    把 Loop 返回的新消息加入历史，供下一轮使用。
"""

from typing import AsyncGenerator

from jsonschema.validators import validator_for

from .agent_loop import agent_loop
from .agent_type import AgentContext, AgentEvent, AgentLoopConfig, AgentTool
from app.providers.models.messages import Message, ToolCall, ToolMessage, UserMessage
from app.providers.base import LLMProvider


class Agent:
    def __init__(
        self,
        *,
        system_prompt: str,
        tools: list[AgentTool],
        config: AgentLoopConfig,
        provider: LLMProvider,
        messages: list[Message] | None = None,
    ):
        _check_tools(tools)
        self.system_prompt = system_prompt
        self.tools = tools
        self.config = config
        self.provider = provider
        # 拷贝一份，避免和调用方共享同一个列表
        self.messages: list[Message] = list(messages or [])

    async def run(self, user_input: str) -> AsyncGenerator[AgentEvent, None]:
        """流式处理输入并保存内存历史；提前退出时须 aclose 生成器。"""
        # agent_loop 开始时会复制一份历史,所以下面边迭代边追加 self.messages 是安全的
        events = agent_loop(
            context=AgentContext(
                system_prompt=self.system_prompt,
                messages=self.messages,
                tools=self.tools,
            ),
            config=self.config,
            provider=self.provider,
            prompt=UserMessage(content=user_input),
        )

        pending_calls: dict[str, ToolCall] = {}
        try:
            async for event in events:
                if event.type == "message_end":
                    message = event.message
                    self.messages.append(message)
                    if message.role == "assistant" and message.finish_reason not in ("error", "aborted"):
                        pending_calls.update((call.id, call) for call in message.tool_calls)
                    elif message.role == "tool":
                        pending_calls.pop(message.tool_call_id, None)
                yield event
        finally:
            try:
                await events.aclose()
            finally:
                # 关闭时不再产出事件，只补齐未配对调用，供下一轮重放历史。
                for call in pending_calls.values():
                    self.messages.append(ToolMessage(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        content=f"run interrupted before a result was recorded for tool {call.name}",
                        is_error=True,
                    ))

def _check_tools(tools: list[AgentTool]) -> None:
    """工具名必须唯一,parameters 必须是合法的 JSON Schema"""
    seen: set[str] = set()
    for tool in tools:
        definition = tool.tool_definition
        if definition.name in seen:
            raise ValueError(f"duplicate tool name: {definition.name}")
        seen.add(definition.name)
        validator_for(definition.parameters).check_schema(definition.parameters)
