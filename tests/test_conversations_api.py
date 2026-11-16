from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.applications.linklens.infra.config import PROJECT_ROOT, settings
from app.applications.linklens.main import app
from app.applications.linklens.schemas.conversation import (
    ChatResponse,
    ChatStreamEvent,
    ConversationMessageResponse,
    ConversationMessagesResponse,
)
from app.applications.linklens.services.chat_service import ChatHistoryReadError


@pytest.fixture
def api_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    database_path = tmp_path / "linklens-test.db"
    monkeypatch.setattr(settings, "database_path", database_path)

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(alembic_config, "head")

    with TestClient(app) as client:
        yield client


def _login(
    client: TestClient,
    *,
    employee_no: str,
) -> str:
    return client.app.state.auth_service.login_sso(
        subject=employee_no, employee_no=employee_no, display_name=f"用户 {employee_no}",
    ).session_token


def _authorization(access_token: str) -> dict[str, str]:
    return {"Cookie": f"linklens_session={access_token}", "X-LinkLens-Request": "1"}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/conversations"),
        ("GET", "/api/conversations"),
        ("GET", "/api/conversations/missing/messages"),
        ("DELETE", "/api/conversations/missing"),
    ],
)
def test_conversation_routes_require_authentication(
    api_client: TestClient,
    method: str,
    path: str,
) -> None:
    response = api_client.request(method, path)

    assert response.status_code == 401


def test_create_and_list_conversations(
    api_client: TestClient,
) -> None:
    access_token = _login(api_client, employee_no="A001")
    headers = _authorization(access_token)

    first_response = api_client.post("/api/conversations", headers=headers)
    second_response = api_client.post("/api/conversations", headers=headers)

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first_conversation = first_response.json()
    second_conversation = second_response.json()
    assert first_conversation["title"] is None
    assert "codex_thread_id" not in first_conversation

    list_response = api_client.get("/api/conversations", headers=headers)

    assert list_response.status_code == 200
    conversations = list_response.json()
    assert [item["id"] for item in conversations] == [
        second_conversation["id"],
        first_conversation["id"],
    ]
    assert all("codex_thread_id" not in item for item in conversations)


def test_conversation_ownership_isolation_on_list_and_delete(
    api_client: TestClient,
) -> None:
    owner_token = _login(api_client, employee_no="A001")
    other_token = _login(api_client, employee_no="B001")
    owner_headers = _authorization(owner_token)
    other_headers = _authorization(other_token)

    create_response = api_client.post(
        "/api/conversations",
        headers=owner_headers,
    )
    assert create_response.status_code == 201
    conversation_id = create_response.json()["id"]

    other_list_response = api_client.get(
        "/api/conversations",
        headers=other_headers,
    )
    assert other_list_response.status_code == 200
    assert other_list_response.json() == []

    forbidden_delete_response = api_client.delete(
        f"/api/conversations/{conversation_id}",
        headers=other_headers,
    )
    assert forbidden_delete_response.status_code == 404

    owner_list_response = api_client.get(
        "/api/conversations",
        headers=owner_headers,
    )
    assert [item["id"] for item in owner_list_response.json()] == [
        conversation_id
    ]

    owner_delete_response = api_client.delete(
        f"/api/conversations/{conversation_id}",
        headers=owner_headers,
    )
    assert owner_delete_response.status_code == 204
    assert owner_delete_response.content == b""

    repeated_delete_response = api_client.delete(
        f"/api/conversations/{conversation_id}",
        headers=owner_headers,
    )
    assert repeated_delete_response.status_code == 404


def test_list_messages_returns_empty_history_for_new_conversation(
    api_client: TestClient,
) -> None:
    access_token = _login(api_client, employee_no="A001")
    headers = _authorization(access_token)
    create_response = api_client.post("/api/conversations", headers=headers)
    conversation_id = create_response.json()["id"]

    response = api_client.get(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json() == {
        "conversation_id": conversation_id,
        "messages": [],
    }


def test_list_messages_hides_other_users_conversation(
    api_client: TestClient,
) -> None:
    owner_token = _login(api_client, employee_no="A001")
    other_token = _login(api_client, employee_no="B001")
    create_response = api_client.post(
        "/api/conversations",
        headers=_authorization(owner_token),
    )
    conversation_id = create_response.json()["id"]

    response = api_client.get(
        f"/api/conversations/{conversation_id}/messages",
        headers=_authorization(other_token),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "会话不存在"}


def test_list_messages_returns_sanitized_chat_history(
    api_client: TestClient,
) -> None:
    access_token = _login(api_client, employee_no="A001")
    headers = _authorization(access_token)
    create_response = api_client.post("/api/conversations", headers=headers)
    conversation_id = create_response.json()["id"]

    class StubChatService:
        def read_messages(self, **kwargs: object) -> ConversationMessagesResponse:
            owner = kwargs["owner"]
            assert getattr(owner, "id")
            assert kwargs["conversation_id"] == conversation_id
            return ConversationMessagesResponse(
                conversation_id=conversation_id,
                messages=[
                    ConversationMessageResponse(
                        id="message-1",
                        turn_id="turn-1",
                        role="assistant",
                        content="最终回答",
                    )
                ],
            )

    api_client.app.state.chat_service = StubChatService()
    response = api_client.get(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["messages"] == [
        {
            "id": "message-1",
            "turn_id": "turn-1",
            "role": "assistant",
            "content": "最终回答",
            "reasoning": None,
            "message_parts": [],
        }
    ]
    assert "codex_thread_id" not in response.text


def test_list_messages_maps_codex_read_failure_to_bad_gateway(
    api_client: TestClient,
) -> None:
    access_token = _login(api_client, employee_no="A001")
    headers = _authorization(access_token)
    create_response = api_client.post("/api/conversations", headers=headers)
    conversation_id = create_response.json()["id"]

    class FailingChatService:
        def read_messages(self, **_kwargs: object) -> ConversationMessagesResponse:
            raise ChatHistoryReadError("read failed")

    api_client.app.state.chat_service = FailingChatService()
    response = api_client.get(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "会话历史暂时无法读取"}


def test_stream_message_returns_sse_events_without_thread_id(
    api_client: TestClient,
) -> None:
    access_token = _login(api_client, employee_no="A001")
    headers = _authorization(access_token)
    create_response = api_client.post("/api/conversations", headers=headers)
    conversation_id = create_response.json()["id"]

    class StubChatService:
        def send_message(self, **kwargs: object) -> ChatResponse:
            on_stream_event = kwargs["on_stream_event"]
            assert callable(on_stream_event)
            on_stream_event(
                ChatStreamEvent(
                    type="conversation_updated",
                    conversation_id=conversation_id,
                    title="测试标题",
                )
            )
            on_stream_event(
                ChatStreamEvent(
                    type="started",
                    conversation_id=conversation_id,
                    turn_id="turn-1",
                )
            )
            on_stream_event(
                ChatStreamEvent(
                    type="text_delta",
                    conversation_id=conversation_id,
                    turn_id="turn-1",
                    delta="你好",
                )
            )
            on_stream_event(
                ChatStreamEvent(
                    type="completed",
                    conversation_id=conversation_id,
                    turn_id="turn-1",
                )
            )
            return ChatResponse(
                conversation_id=conversation_id,
                turn_id="turn-1",
                content="你好",
            )

    api_client.app.state.chat_service = StubChatService()
    response = api_client.post(
        f"/api/conversations/{conversation_id}/messages/stream",
        headers=headers,
        json={"message": "测试消息"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert "event: conversation_updated\n" in response.text
    assert '"title":"测试标题"' in response.text
    assert "event: text_delta\n" in response.text
    assert '"delta":"你好"' in response.text
    assert "event: completed\n" in response.text
    assert "thread_id" not in response.text


def test_stream_message_hides_other_users_conversation(
    api_client: TestClient,
) -> None:
    owner_token = _login(api_client, employee_no="A001")
    other_token = _login(api_client, employee_no="B001")
    create_response = api_client.post(
        "/api/conversations",
        headers=_authorization(owner_token),
    )
    conversation_id = create_response.json()["id"]

    response = api_client.post(
        f"/api/conversations/{conversation_id}/messages/stream",
        headers=_authorization(other_token),
        json={"message": "不允许访问"},
    )

    assert response.status_code == 404


def test_stream_message_emits_error_when_worker_fails_early(
    api_client: TestClient,
) -> None:
    access_token = _login(api_client, employee_no="A001")
    headers = _authorization(access_token)
    create_response = api_client.post("/api/conversations", headers=headers)
    conversation_id = create_response.json()["id"]

    class FailingChatService:
        def send_message(self, **_kwargs: object) -> ChatResponse:
            raise RuntimeError("failed before emitting an event")

    api_client.app.state.chat_service = FailingChatService()
    response = api_client.post(
        f"/api/conversations/{conversation_id}/messages/stream",
        headers=headers,
        json={"message": "测试消息"},
    )

    assert response.status_code == 200
    assert response.text.count("event: error\n") == 1
    assert '"message":"聊天执行失败"' in response.text
