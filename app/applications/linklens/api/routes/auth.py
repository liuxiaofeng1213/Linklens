from secrets import compare_digest, token_urlsafe
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.applications.linklens.api.dependencies import get_auth_service, get_current_user
from app.applications.linklens.infra.auth_cookie import STATE_COOKIE, require_browser_request, set_session_cookie
from app.applications.linklens.infra.config import settings
from app.applications.linklens.integrations.sso_client import SSOClient
from app.applications.linklens.models import User
from app.applications.linklens.schemas.auth import CurrentUserResponse
from app.applications.linklens.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


class SSOCallback(BaseModel):
    code: str = Field(min_length=1, max_length=4096)
    state: str = Field(min_length=1, max_length=256)


def get_sso_client() -> SSOClient:
    if not settings.sso_client_id or not settings.sso_client_secret.get_secret_value():
        raise HTTPException(503, "SSO 尚未配置，请联系管理员")
    return SSOClient(settings)


@router.get("/sso/login")
def sso_login(client: Annotated[SSOClient, Depends(get_sso_client)]) -> RedirectResponse:
    state = token_urlsafe(32)
    response = RedirectResponse(client.authorize_url(state), status_code=302)
    response.set_cookie(
        STATE_COOKIE, state, max_age=600, httponly=True,
        secure=settings.auth_cookie_secure, samesite="lax", path="/api/auth/sso",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/sso/callback", response_model=CurrentUserResponse,
             dependencies=[Depends(require_browser_request)])
async def sso_callback(
    payload: SSOCallback, request: Request, response: Response,
    client: Annotated[SSOClient, Depends(get_sso_client)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> CurrentUserResponse:
    expected = request.cookies.get(STATE_COOKIE, "")
    if not expected or not compare_digest(expected.encode(), payload.state.encode()):
        raise HTTPException(400, "登录请求已失效，请重新连接 SSO")
    try:
        subject, profile = await client.profile(payload.code)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "SSO 身份验证失败，请重试；持续失败请联系管理员") from None
    result = auth.login_sso(
        subject=subject, employee_no=profile.employeeNo,
        display_name=profile.first_name, email=profile.email,
    )
    set_session_cookie(response, result.session_token)
    response.delete_cookie(STATE_COOKIE, path="/api/auth/sso",
                           secure=settings.auth_cookie_secure, httponly=True, samesite="lax")
    return CurrentUserResponse.model_validate(result.user)


@router.get("/me", response_model=CurrentUserResponse)
def get_me(current_user: Annotated[User, Depends(get_current_user)]) -> CurrentUserResponse:
    return CurrentUserResponse.model_validate(current_user)
