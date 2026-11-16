from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from uuid import uuid4
from sqlalchemy.orm import joinedload

from app.applications.linklens.infra.database import Database
from app.applications.linklens.models import User, UserSession


SSO_AUTH_PROVIDER = "mi-sso"
DEFAULT_SESSION_TTL = timedelta(days=30)


@dataclass(frozen=True)
class LoginResult:
    """一次成功登录产生的用户和客户端 Session 信息。"""

    user: User
    session_token: str
    expires_at: datetime


class AuthService:
    """管理 SSO 用户和应用 Session。"""

    def __init__(
        self,
        database: Database,
        *,
        session_ttl: timedelta = DEFAULT_SESSION_TTL,
    ) -> None:
        if session_ttl <= timedelta(0):
            raise ValueError("session_ttl 必须大于 0")

        self.database = database
        self.session_ttl = session_ttl

    def login_sso(
        self, *, subject: str, employee_no: str, display_name: str,
        email: str | None = None,
    ) -> LoginResult:
        """仅接收已验证的 SSO 信息；不按工号认领旧账号。"""
        now = _utc_now()
        expires_at = now + self.session_ttl
        session_token = token_urlsafe(32)
        with self.database.session() as database_session:
            values = dict(employee_no=employee_no, display_name=display_name, email=email)
            database_session.execute(
                insert(User).values(
                    id=str(uuid4()), auth_provider=SSO_AUTH_PROVIDER,
                    external_subject=subject, **values,
                ).on_conflict_do_update(
                    index_elements=["auth_provider", "external_subject"],
                    set_={**values, "updated_at": now},
                )
            )
            user = database_session.scalar(select(User).where(
                User.auth_provider == SSO_AUTH_PROVIDER,
                User.external_subject == subject,
            ))
            database_session.add(UserSession(
                user=user, token_hash=_hash_token(session_token),
                expires_at=expires_at, last_seen_at=now,
            ))
            database_session.flush()
            return LoginResult(user=user, session_token=session_token, expires_at=expires_at)

    def authenticate(self, session_token: str) -> User | None:
        """校验 Session Token，并返回其对应用户。"""

        if not session_token:
            return None

        now = _utc_now()

        with self.database.session() as database_session:
            user_session = database_session.scalar(
                select(UserSession)
                .options(joinedload(UserSession.user))
                .where(
                    UserSession.token_hash == _hash_token(session_token),
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > now,
                )
            )

            if user_session is None or user_session.user.auth_provider != SSO_AUTH_PROVIDER:
                return None

            user_session.last_seen_at = now
            user_session.expires_at = now + self.session_ttl
            return user_session.user


def _hash_token(session_token: str) -> str:
    return sha256(session_token.encode("utf-8")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
