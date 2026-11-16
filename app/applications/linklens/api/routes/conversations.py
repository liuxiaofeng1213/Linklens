import logging
from collections.abc import Iterator
from queue import Queue
from threading import Event, Thread
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse

from app.applications.linklens.api.dependencies import (
    get_chat_service,
    get_conversation_service,
    get_current_user,
)
from app.applications.linklens.models import User
from app.applications.linklens.schemas.conversation import (
    ChatStreamEvent,
    ConversationMessagesResponse,
    ConversationResponse,
    SendMessageRequest,
)
from app.applications.linklens.services.chat_service import ChatHistoryReadError, ChatService
from app.applications.linklens.services.conversation_service import (
    ConversationNotFoundError,
    ConversationService,
)


router = APIRouter(prefix="/conversations", tags=["conversations"])
_LOGGER = logging.getLogger(__name__)


@router.post(
    "",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    current_user: Annotated[User, Depends(get_current_user)],
    conversation_service: Annotated[
        ConversationService,
        Depends(get_conversation_service),
    ],
) -> ConversationResponse:
    """为当前用户创建一个尚未绑定 Codex Thread 的会话。"""

    conversation = conversation_service.create(current_user)
    return ConversationResponse.model_validate(conversation)


@router.get("", response_model=list[ConversationResponse])
def list_conversations(
    current_user: Annotated[User, Depends(get_current_user)],
    conversation_service: Annotated[
        ConversationService,
        Depends(get_conversation_service),
    ],
) -> list[ConversationResponse]:
    """按最近更新时间返回当前用户拥有的会话。"""

    conversations = conversation_service.list_owned(current_user.id)
    return [
        ConversationResponse.model_validate(conversation)
        for conversation in conversations
    ]


@router.get(
    "/{conversation_id}/messages",
    response_model=ConversationMessagesResponse,
)
def list_conversation_messages(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> ConversationMessagesResponse:
    """返回当前用户会话中允许前端展示的消息历史。"""

    try:
        return chat_service.read_messages(
            owner=current_user,
            conversation_id=conversation_id,
        )
    except ConversationNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="会话不存在",
        ) from error
    except ChatHistoryReadError as error:
        _LOGGER.warning(
            "会话历史读取失败: conversation_id=%s",
            conversation_id,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="会话历史暂时无法读取",
        ) from error


@router.post(
    "/{conversation_id}/messages/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
def stream_message(
    conversation_id: str,
    payload: SendMessageRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    conversation_service: Annotated[
        ConversationService,
        Depends(get_conversation_service),
    ],
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> StreamingResponse:
    """向当前用户的会话发送消息，并以 SSE 返回聊天事件。"""

    conversation = conversation_service.get_owned(
        conversation_id=conversation_id,
        owner_user_id=current_user.id,
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="会话不存在",
        )

    event_queue: Queue[ChatStreamEvent | None] = Queue()
    stream_active = Event()
    terminal_event_sent = Event()
    stream_active.set()

    def enqueue_event(event: ChatStreamEvent) -> None:
        if not stream_active.is_set():
            return
        if event.type in {"completed", "cancelled", "error"}:
            terminal_event_sent.set()
        event_queue.put(event)

    def run_chat() -> None:
        try:
            chat_service.send_message(
                owner=current_user,
                conversation_id=conversation_id,
                message=payload.message,
                on_stream_event=enqueue_event,
            )
        except Exception:
            _LOGGER.exception(
                "聊天流执行失败: conversation_id=%s",
                conversation_id,
            )
            if not terminal_event_sent.is_set():
                enqueue_event(
                    ChatStreamEvent(
                        type="error",
                        conversation_id=conversation_id,
                        message="聊天执行失败",
                    )
                )
        finally:
            event_queue.put(None)

    def event_stream() -> Iterator[str]:
        worker = Thread(
            target=run_chat,
            name=f"conversation-stream-{conversation_id[:8]}",
            daemon=True,
        )
        worker.start()

        try:
            while True:
                event = event_queue.get()
                if event is None:
                    break
                yield _encode_sse(event)
        finally:
            stream_active.clear()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/{conversation_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        204: {"description": "当前会话没有正在执行的任务"},
        404: {"description": "会话不存在"},
        502: {"description": "停止请求未能送达 Codex"},
    },
)
def cancel_conversation_turn(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
) -> Response:
    """请求停止当前用户会话中正在执行的 Turn。"""

    try:
        requested = chat_service.stop_active_turn(
            owner=current_user,
            conversation_id=conversation_id,
        )
    except ConversationNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="会话不存在",
        ) from error
    except Exception as error:
        _LOGGER.exception(
            "停止聊天任务失败: conversation_id=%s",
            conversation_id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="停止请求未能送达",
        ) from error

    return Response(
        status_code=(
            status.HTTP_202_ACCEPTED
            if requested
            else status.HTTP_204_NO_CONTENT
        )
    )


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_conversation(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    conversation_service: Annotated[
        ConversationService,
        Depends(get_conversation_service),
    ],
) -> Response:
    """删除当前用户拥有的会话。"""

    deleted = conversation_service.delete_owned(
        conversation_id=conversation_id,
        owner_user_id=current_user.id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="会话不存在",
        )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _encode_sse(event: ChatStreamEvent) -> str:
    return (
        f"event: {event.type}\n"
        f"data: {event.model_dump_json(exclude_none=True)}\n\n"
    )
