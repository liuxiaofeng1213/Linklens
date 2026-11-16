from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app.applications.linklens.api.routes.auth import router, get_sso_client
from app.applications.linklens.infra.config import PROJECT_ROOT, settings
from app.applications.linklens.infra.database import Database
from app.applications.linklens.integrations.sso_client import SSOClient, SSOProfile
from app.applications.linklens.models import User, UserSession
from app.applications.linklens.services.auth_service import AuthService
from app.applications.linklens.services.conversation_service import ConversationService


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_path", tmp_path / "sso.db")
    monkeypatch.setattr(settings, "sso_client_id", "test-client")
    monkeypatch.setattr(settings, "sso_client_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "sso_redirect_uri", "https://testserver/")
    monkeypatch.setattr(settings, "session_days", 30)
    monkeypatch.setattr(settings, "auth_cookie_secure", True)
    migration = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(migration, "0007_research_task_notices")
    db = Database(settings.database_path)
    # Seed the old schema, then prove the upgrade preserves both owner and session.
    with db.session() as session:
        legacy = User(auth_provider="local-dev", external_subject="1001",
                      employee_no="1001", display_name="旧用户")
        session.add(legacy)
        session.flush()
        legacy_id = legacy.id
        session.add(UserSession(user_id=legacy_id, token_hash=sha256(b"old-token").hexdigest(),
                               expires_at=datetime.now(timezone.utc) + timedelta(days=30)))
    conversation = ConversationService(db).create(legacy)
    command.upgrade(migration, "head")
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.auth_service = AuthService(db)
    with TestClient(app, base_url="https://testserver") as client:
        yield client, app.state.auth_service, db, legacy_id, conversation.id
    db.dispose()


def begin(client):
    response = client.get("/api/auth/sso/login", follow_redirects=False)
    assert response.status_code == 302
    params = parse_qs(urlsplit(response.headers["location"]).query)
    assert params["redirect_uri"] == ["https://testserver/"]
    assert params["scope"] == ["user:email read:org"]
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "Secure" in response.headers["set-cookie"]
    assert "test-secret" not in response.headers["location"]
    return params["state"][0]


def complete(client, state):
    return client.post("/api/auth/sso/callback", json={"code": "one-use-code", "state": state},
                       headers={"X-LinkLens-Request": "1"})


def test_callback_cookie_identity_and_legacy_isolation(setup, monkeypatch):
    client, auth, db, legacy_id, conversation_id = setup
    async def profile(self, code):
        assert code == "one-use-code"
        return "1001", SSOProfile(employeeNo="1001", first_name="SSO 用户")
    monkeypatch.setattr(SSOClient, "profile", profile)
    state = begin(client)
    response = complete(client, state)
    assert response.status_code == 200
    user_id = response.json()["id"]
    assert user_id != legacy_id
    assert "access_token" not in response.json()
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "Max-Age=2592000" in response.headers["set-cookie"]
    assert client.get("/api/auth/me").json()["id"] == user_id
    assert complete(client, state).status_code == 400  # state cookie consumed
    assert auth.authenticate("old-token") is None
    conversations = ConversationService(db)
    assert conversations.list_owned(user_id) == []
    assert conversations.list_owned(legacy_id)[0].id == conversation_id
    assert complete(client, begin(client)).json()["id"] == user_id
    assert client.post("/api/auth/dev-login").status_code == 404
    assert client.post("/api/auth/logout").status_code == 404


def test_invalid_state_never_calls_upstream(setup, monkeypatch):
    client, *_ = setup
    async def profile(*args):
        pytest.fail("must not exchange code on invalid state")
    monkeypatch.setattr(SSOClient, "profile", profile)
    assert complete(client, "forged").status_code == 400
    begin(client)
    assert complete(client, "forged").status_code == 400


def test_callback_requires_browser_header(setup):
    client, *_ = setup
    state = begin(client)
    assert client.post("/api/auth/sso/callback", json={"code": "x", "state": state}).status_code == 403


def test_upstream_error_is_redacted(setup, monkeypatch):
    client, *_ = setup
    async def profile(*args):
        raise httpx.ConnectError("private-upstream-token")
    monkeypatch.setattr(SSOClient, "profile", profile)
    response = complete(client, begin(client))
    assert response.status_code == 502
    assert "private-upstream-token" not in response.text
    assert client.get("/api/auth/me").status_code == 401


def test_missing_config(setup, monkeypatch):
    client, *_ = setup
    monkeypatch.setattr(settings, "sso_client_secret", SecretStr(""))
    assert client.get("/api/auth/sso/login", follow_redirects=False).status_code == 503


def test_session_renews_on_use_but_expired_and_revoked_sessions_fail(setup, monkeypatch):
    _, auth, db, *_ = setup
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("app.applications.linklens.services.auth_service._utc_now", lambda: now)
    login = auth.login_sso(subject="A", employee_no="A", display_name="A")
    now += timedelta(days=29)
    assert auth.authenticate(login.session_token).id == login.user.id
    now += timedelta(days=29)
    assert auth.authenticate(login.session_token).id == login.user.id
    with db.session() as session:
        saved = session.scalar(select(UserSession).where(UserSession.user_id == login.user.id))
        saved.revoked_at = now
    assert auth.authenticate(login.session_token) is None
    other = auth.login_sso(subject="B", employee_no="B", display_name="B")
    now += timedelta(days=31)
    assert auth.authenticate(other.session_token) is None


@pytest.mark.anyio
async def test_http_exchange_uses_form_body_and_same_redirect(setup, monkeypatch):
    real_client = httpx.AsyncClient
    calls = []
    def handle(request):
        calls.append(request)
        form = parse_qs(request.content.decode())
        assert not request.url.query
        if request.url.path.endswith("accessToken"):
            assert form["client_secret"] == ["test-secret"]
            assert form["redirect_uri"] == ["https://testserver/"]
            return httpx.Response(200, json={"access_token": "upstream-token"})
        assert form == {"access_token": ["upstream-token"]}
        return httpx.Response(200, json={"employeeNo": "1001", "first_name": "Test"})
    monkeypatch.setattr("app.applications.linklens.integrations.sso_client.httpx.AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw))
    subject, profile = await SSOClient(settings).profile("one-use-code")
    assert subject == "1001" and profile.first_name == "Test"
    assert len(calls) == 2
