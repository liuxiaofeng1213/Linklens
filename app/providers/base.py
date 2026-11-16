from contextlib import aclosing
from typing import AsyncGenerator, Protocol
from .models.event import AssistantEvent
from .models.messages import AssistantMessage
from .models.model import Model, CallOptions
from .models.context import Context

class LLMProvider(Protocol):
    def stream(
        self,
        *,
        model:Model,
        context: Context,
        options:CallOptions
    ) -> AsyncGenerator[AssistantEvent, None]:
        """
            流式调用模型,边接收边产出事件。
            实现写成 async def + yield;调用方提前停止时要 aclose 来释放连接。
        """
        ...


async def complete(
    provider: LLMProvider,
    *,
    model: Model,
    context: Context,
    options: CallOptions,
) -> AssistantMessage:
    """非流式调用:消费完事件流,返回最终消息"""
    async with aclosing(provider.stream(model=model, context=context, options=options)) as events:
        async for event in events:
            if event.type in ("done", "error"):
                return event.message
    return AssistantMessage(
        content="",
        finish_reason="error",
        error_message="provider stream ended without done/error event",
    )
