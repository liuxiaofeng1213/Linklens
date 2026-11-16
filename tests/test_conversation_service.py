from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.applications.linklens.infra.config import PROJECT_ROOT, settings
from app.applications.linklens.infra.database import Database
from app.applications.linklens.services.auth_service import AuthService
from app.applications.linklens.services.conversation_service import ConversationService


@pytest.fixture
def services(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[AuthService, ConversationService]]:
    database_path = tmp_path / "conversation-service.db"
    monkeypatch.setattr(settings, "database_path", database_path)

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(alembic_config, "head")

    database = Database(database_path)
    try:
        yield AuthService(database), ConversationService(database)
    finally:
        database.dispose()


def _create_user(auth_service: AuthService, employee_no: str):
    return auth_service.login_sso(
        subject=employee_no, employee_no=employee_no,
        display_name=f"用户 {employee_no}",
    ).user


def test_touch_owned_updates_recency_and_list_order(
    services: tuple[AuthService, ConversationService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_service, conversation_service = services
    owner = _create_user(auth_service, "A001")
    first = conversation_service.create(owner)
    second = conversation_service.create(owner)

    touched_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(
        "app.applications.linklens.services.conversation_service._utc_now",
        lambda: touched_at,
    )

    assert conversation_service.touch_owned(
        conversation_id=first.id,
        owner_user_id=owner.id,
    )

    conversations = conversation_service.list_owned(owner.id)
    assert [conversation.id for conversation in conversations] == [
        first.id,
        second.id,
    ]
    assert conversations[0].updated_at.year == 2030


def test_touch_owned_rejects_other_owner(
    services: tuple[AuthService, ConversationService],
) -> None:
    auth_service, conversation_service = services
    owner = _create_user(auth_service, "A001")
    other = _create_user(auth_service, "B001")
    conversation = conversation_service.create(owner)
    original_updated_at = conversation.updated_at

    assert not conversation_service.touch_owned(
        conversation_id=conversation.id,
        owner_user_id=other.id,
    )

    unchanged = conversation_service.get_owned(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
    )
    assert unchanged is not None
    assert unchanged.updated_at.replace(tzinfo=None) == (
        original_updated_at.replace(tzinfo=None)
    )


def test_title_compare_and_swap_preserves_newer_title(
    services: tuple[AuthService, ConversationService],
) -> None:
    auth_service, conversation_service = services
    owner = _create_user(auth_service, "A001")
    conversation = conversation_service.create(owner)

    assert conversation_service.set_initial_title(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
        title="临时标题",
    )
    assert not conversation_service.set_initial_title(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
        title="另一个临时标题",
    )
    assert conversation_service.replace_title_if_current(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
        current_title="错误的旧标题",
        new_title="不应写入",
    ) is None

    updated = conversation_service.replace_title_if_current(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
        current_title="临时标题",
        new_title="模型生成标题",
    )
    assert updated is not None
    assert updated.title == "模型生成标题"
