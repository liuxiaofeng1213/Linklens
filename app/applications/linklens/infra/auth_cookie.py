from fastapi import HTTPException, Request, Response

from app.applications.linklens.infra.config import settings

SESSION_COOKIE = "linklens_session"
STATE_COOKIE = "linklens_sso_state"


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=settings.session_days * 86400,
        httponly=True, secure=settings.auth_cookie_secure, samesite="lax", path="/api",
    )
    response.headers["Cache-Control"] = "no-store"


def require_browser_request(request: Request) -> None:
    # Cross-origin pages cannot send this header without an allowed CORS preflight.
    if request.headers.get("X-LinkLens-Request") != "1":
        raise HTTPException(403, "请通过 LinkLens 页面发起请求")
