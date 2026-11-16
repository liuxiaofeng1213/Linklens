from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request, Response, status

from app.applications.linklens.models import User
from app.applications.linklens.infra.auth_cookie import SESSION_COOKIE, require_browser_request, set_session_cookie
from app.applications.linklens.services.auth_service import AuthService
from app.applications.linklens.services.capability_service import CapabilityService
from app.applications.linklens.services.chat_service import ChatService
from app.applications.linklens.services.conversation_service import ConversationService
from app.applications.linklens.services.bitable_result_service import BitableResultService


def get_auth_service(request: Request) -> AuthService:
    """返回由应用生命周期创建的认证 Service。"""

    return cast(AuthService, request.app.state.auth_service)


def get_conversation_service(request: Request) -> ConversationService:
    """返回由应用生命周期创建的会话 Service。"""

    return cast(ConversationService, request.app.state.conversation_service)


def get_chat_service(request: Request) -> ChatService:
    """返回由应用生命周期创建的聊天 Service。"""

    return cast(ChatService, request.app.state.chat_service)


def get_deeplink_service(request: Request) -> BitableResultService:
    """返回由应用生命周期创建的 Deeplink 库 Service。"""

    return cast(BitableResultService, request.app.state.deeplink_service)


def get_competitor_intel_service(request: Request) -> BitableResultService:
    """返回由应用生命周期创建的友商情报库 Service。"""

    return cast(BitableResultService, request.app.state.competitor_intel_service)


def get_capability_service(request: Request) -> CapabilityService:
    """返回由应用生命周期创建的能力货架 Service。"""

    return cast(CapabilityService, request.app.state.capability_service)


def get_session_token(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise _unauthorized()
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_browser_request(request)
    return token


def get_current_user(
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    session_token: Annotated[str, Depends(get_session_token)],
) -> User:
    user = auth_service.authenticate(session_token)
    if user is None:
        raise _unauthorized()
    set_session_cookie(response, session_token)
    return user


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="登录状态无效或已过期",
    )
