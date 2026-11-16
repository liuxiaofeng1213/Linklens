from collections.abc import Iterator
from pathlib import Path
from threading import Event
import time
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config

from app.applications.linklens.infra.config import PROJECT_ROOT, settings
from app.applications.linklens.infra.database import Database
from app.applications.linklens.models import Conversation, User
from app.applications.linklens.schemas import CodexExecutionResult
from app.applications.linklens.schemas.conversation import ChatStreamEvent
from app.applications.linklens.services.auth_service import AuthService
from app.applications.linklens.services.chat_service import (
    ChatHistoryReadError,
    ChatService,
    _activity_label,
    _build_item_activity_event,
    _command_category,
)
from app.applications.linklens.services.conversation_service import ConversationService


@pytest.fixture
def chat_setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[User, ConversationService, Conversation, Path]]:
    database_path = tmp_path / "chat-service.db"
    monkeypatch.setattr(settings, "database_path", database_path)

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(alembic_config, "head")

    database = Database(database_path)
    try:
        auth_service = AuthService(database)
        conversation_service = ConversationService(database)
        owner = auth_service.login_sso(
            subject="A001", employee_no="A001",
            display_name="用户 A001",
        ).user
        yield owner, conversation_service, conversation_service.create(owner), tmp_path
    finally:
        database.dispose()


def _result() -> CodexExecutionResult:
    return CodexExecutionResult(
        final_response="完成",
        thread_id="thread-1",
        turn_id="turn-1",
    )


def test_first_message_emits_temporary_and_generated_titles(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    generated_title_emitted = Event()
    events: list[ChatStreamEvent] = []

    class ImmediateTitleService:
        def generate(self, _message: str) -> str:
            return "模型生成标题"

    def on_stream_event(event: ChatStreamEvent) -> None:
        events.append(event)
        if event.title == "模型生成标题":
            generated_title_emitted.set()

    def executor(**_kwargs: object) -> CodexExecutionResult:
        assert generated_title_emitted.wait(timeout=2)
        assert _kwargs["developer_instructions"] == chat_service.developer_instructions
        assert "Skill" in chat_service.developer_instructions
        return _result()

    chat_service = ChatService(
        conversation_service,
        executor=executor,
        title_service=ImmediateTitleService(),  # type: ignore[arg-type]
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    response = chat_service.send_message(
        owner=owner,
        conversation_id=conversation.id,
        message="帮我分析 APK 的 Deeplink 能力",
        on_stream_event=on_stream_event,
    )

    assert response.content == "完成"
    assert [event.type for event in events] == [
        "conversation_updated",
        "conversation_updated",
        "completed",
    ]
    assert events[0].title == "帮我分析 APK 的 Deeplink 能力"
    assert events[1].title == "模型生成标题"
    assert all("thread_id" not in event.model_dump() for event in events)


def test_slow_title_does_not_delay_completed_or_emit_after_stream_end(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    title_started = Event()
    release_title = Event()
    events: list[ChatStreamEvent] = []

    class SlowTitleService:
        def generate(self, _message: str) -> str:
            title_started.set()
            assert release_title.wait(timeout=5)
            return "迟到的模型标题"

    chat_service = ChatService(
        conversation_service,
        executor=lambda **_kwargs: _result(),
        title_service=SlowTitleService(),  # type: ignore[arg-type]
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    chat_service.send_message(
        owner=owner,
        conversation_id=conversation.id,
        message="第一条消息",
        on_stream_event=events.append,
    )

    assert title_started.wait(timeout=2)
    assert [event.type for event in events] == [
        "conversation_updated",
        "completed",
    ]

    release_title.set()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        updated = conversation_service.get_owned(
            conversation_id=conversation.id,
            owner_user_id=owner.id,
        )
        if updated is not None and updated.title == "迟到的模型标题":
            break
        time.sleep(0.01)
    else:
        pytest.fail("后台标题未在预期时间内写入数据库")

    assert [event.type for event in events] == [
        "conversation_updated",
        "completed",
    ]


def test_title_failure_keeps_temporary_title(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    generation_attempted = Event()
    events: list[ChatStreamEvent] = []

    class FailingTitleService:
        def generate(self, _message: str) -> str:
            generation_attempted.set()
            raise RuntimeError("title failed")

    chat_service = ChatService(
        conversation_service,
        executor=lambda **_kwargs: _result(),
        title_service=FailingTitleService(),  # type: ignore[arg-type]
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    chat_service.send_message(
        owner=owner,
        conversation_id=conversation.id,
        message="保留这个临时标题",
        on_stream_event=events.append,
    )

    assert generation_attempted.wait(timeout=2)
    stored = conversation_service.get_owned(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
    )
    assert stored is not None
    assert stored.title == "保留这个临时标题"
    assert [event.type for event in events] == [
        "conversation_updated",
        "completed",
    ]


def test_stream_reasoning_deltas_are_emitted_and_kept_out_of_text(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    events: list[ChatStreamEvent] = []

    def executor(**kwargs: object) -> CodexExecutionResult:
        on_event = kwargs["on_event"]
        assert callable(on_event)
        # 触发 turn/started 以完成 thread 绑定
        on_event(
            SimpleNamespace(
                method="turn/started",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn=SimpleNamespace(id="turn-1"),
                ),
            )
        )
        # 第一段 reasoning summary
        on_event(
            SimpleNamespace(
                method="item/reasoning/summaryTextDelta",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn_id="turn-1",
                    item_id="reasoning-1",
                    summary_index=0,
                    delta="先分析问题",
                ),
            )
        )
        # 开始新的 summary 段，前端应看到分段
        on_event(
            SimpleNamespace(
                method="item/reasoning/summaryPartAdded",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn_id="turn-1",
                    item_id="reasoning-1",
                    summary_index=1,
                ),
            )
        )
        on_event(
            SimpleNamespace(
                method="item/reasoning/summaryTextDelta",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn_id="turn-1",
                    item_id="reasoning-1",
                    summary_index=1,
                    delta="再总结",
                ),
            )
        )
        # 正文 delta，不得包含 reasoning
        on_event(
            SimpleNamespace(
                method="item/agentMessage/delta",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn_id="turn-1",
                    delta="**答案**",
                ),
            )
        )
        return CodexExecutionResult(
            final_response="**答案**",
            thread_id="thread-1",
            turn_id="turn-1",
        )

    chat_service = ChatService(
        conversation_service,
        executor=executor,
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    chat_service.send_message(
        owner=owner,
        conversation_id=conversation.id,
        message="hi",
        on_stream_event=events.append,
    )

    stream_types = [
        event.type
        for event in events
        if event.type != "conversation_updated"
    ]
    assert stream_types == [
        "started",
        "reasoning_delta",
        "reasoning_delta",
        "reasoning_delta",
        "text_delta",
        "completed",
    ]

    reasoning_events = [event for event in events if event.type == "reasoning_delta"]
    assert [event.delta for event in reasoning_events] == [
        "先分析问题",
        "\n\n",
        "再总结",
    ]

    text_events = [event for event in events if event.type == "text_delta"]
    assert [event.delta for event in text_events] == ["**答案**"]
    # 硬约束：思考文本不得混入 text_delta
    assert not any(
        (event.delta or "").find("先分析问题") >= 0
        or (event.delta or "").find("再总结") >= 0
        for event in text_events
    )


def test_stream_reasoning_summary_part_added_ignores_index_zero(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    events: list[ChatStreamEvent] = []

    def executor(**kwargs: object) -> CodexExecutionResult:
        on_event = kwargs["on_event"]
        on_event(
            SimpleNamespace(
                method="turn/started",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn=SimpleNamespace(id="turn-1"),
                ),
            )
        )
        # index=0 时不应产生分段事件
        on_event(
            SimpleNamespace(
                method="item/reasoning/summaryPartAdded",
                payload=SimpleNamespace(
                    thread_id="thread-1",
                    turn_id="turn-1",
                    item_id="reasoning-1",
                    summary_index=0,
                ),
            )
        )
        return CodexExecutionResult(
            final_response="ok",
            thread_id="thread-1",
            turn_id="turn-1",
        )

    chat_service = ChatService(
        conversation_service,
        executor=executor,
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )
    chat_service.send_message(
        owner=owner,
        conversation_id=conversation.id,
        message="hi",
        on_stream_event=events.append,
    )

    assert [
        event.type
        for event in events
        if event.type != "conversation_updated"
    ] == ["started", "completed"]


def test_read_messages_returns_empty_history_without_codex_thread(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup

    def unexpected_reader(**_kwargs: object) -> object:
        raise AssertionError("空会话不应启动 Codex 历史读取")

    chat_service = ChatService(
        conversation_service,
        thread_reader=unexpected_reader,
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    result = chat_service.read_messages(
        owner=owner,
        conversation_id=conversation.id,
    )

    assert result.conversation_id == conversation.id
    assert result.messages == []


def test_read_messages_filters_internal_codex_items(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    conversation_service.bind_thread(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
        thread_id="thread-1",
    )

    history = SimpleNamespace(
        thread=SimpleNamespace(
            turns=[
                SimpleNamespace(
                    id="turn-1",
                    items=[
                        _thread_item(
                            type="userMessage",
                            id="user-1",
                            content=[
                                _thread_item(
                                    type="text",
                                    text="用户问题",
                                ),
                                _thread_item(
                                    type="skill",
                                    name="private-skill",
                                ),
                            ],
                        ),
                        _thread_item(
                            type="reasoning",
                            id="reasoning-1",
                            summary=["先梳理问题", "再检查资料"],
                            content=None,
                        ),
                        _thread_item(
                            type="agentMessage",
                            id="assistant-commentary",
                            phase="commentary",
                            text="内部分析过程",
                        ),
                        _thread_item(
                            type="commandExecution",
                            id="command-1",
                            command="secret-command --token private",
                            aggregated_output="private output",
                        ),
                        _thread_item(
                            type="mcpToolCall",
                            id="tool-1",
                            arguments={"secret": "private"},
                        ),
                        _thread_item(
                            type="agentMessage",
                            id="assistant-final",
                            phase="final_answer",
                            text="最终回答",
                        ),
                    ],
                ),
                SimpleNamespace(
                    id="turn-legacy",
                    items=[
                        _thread_item(
                            type="agentMessage",
                            id="legacy-first",
                            phase=None,
                            text="旧版中间消息",
                        ),
                        _thread_item(
                            type="agentMessage",
                            id="legacy-last",
                            phase=None,
                            text="旧版最终消息",
                        ),
                    ],
                ),
            ]
        )
    )
    received: dict[str, object] = {}

    def thread_reader(**kwargs: object) -> object:
        received.update(kwargs)
        return history

    chat_service = ChatService(
        conversation_service,
        thread_reader=thread_reader,
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    result = chat_service.read_messages(
        owner=owner,
        conversation_id=conversation.id,
    )

    assert received["thread_id"] == "thread-1"
    assert [message.model_dump() for message in result.messages] == [
        {
            "id": "user-1",
            "turn_id": "turn-1",
            "role": "user",
            "content": "用户问题",
            "reasoning": None,
            "message_parts": [],
        },
        {
            "id": "assistant-final",
            "turn_id": "turn-1",
            "role": "assistant",
            "content": "最终回答",
            "reasoning": "先梳理问题\n\n再检查资料",
            "message_parts": [
                {"id": "assistant-commentary", "text": "内部分析过程", "phase": "commentary"},
                {"id": "assistant-final", "text": "最终回答", "phase": "final_answer"},
            ],
        },
        {
            "id": "legacy-last",
            "turn_id": "turn-legacy",
            "role": "assistant",
            "content": "旧版最终消息",
            "reasoning": None,
            "message_parts": [
                {"id": "legacy-first", "text": "旧版中间消息", "phase": None},
                {"id": "legacy-last", "text": "旧版最终消息", "phase": None},
            ],
        },
    ]
    serialized = result.model_dump_json()
    assert "secret-command" not in serialized
    assert "private output" not in serialized
    assert "private-skill" not in serialized
    assert "内部分析过程" not in result.messages[1].content
    assert "thread-1" not in serialized


def test_read_messages_rejects_other_owner(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    _owner, conversation_service, conversation, tmp_path = chat_setup
    other_user = SimpleNamespace(id="other-user")
    chat_service = ChatService(
        conversation_service,
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    with pytest.raises(LookupError):
        chat_service.read_messages(
            owner=other_user,  # type: ignore[arg-type]
            conversation_id=conversation.id,
        )


def test_read_messages_wraps_invalid_sdk_history(
    chat_setup: tuple[User, ConversationService, Conversation, Path],
) -> None:
    owner, conversation_service, conversation, tmp_path = chat_setup
    conversation_service.bind_thread(
        conversation_id=conversation.id,
        owner_user_id=owner.id,
        thread_id="thread-1",
    )
    chat_service = ChatService(
        conversation_service,
        thread_reader=lambda **_kwargs: SimpleNamespace(thread=None),
        codex_home_root=tmp_path / "codex-home",
        workspace_root=tmp_path / "workspaces",
    )

    with pytest.raises(ChatHistoryReadError):
        chat_service.read_messages(
            owner=owner,
            conversation_id=conversation.id,
        )


def _thread_item(**attributes: object) -> SimpleNamespace:
    return SimpleNamespace(root=SimpleNamespace(**attributes))


@pytest.mark.parametrize(
    ("command", "category"),
    [
        ("jadx -d out app.apk", "jadx"),
        ("python .agents/skills/apk-static-analysis/scripts/decompile_apk.py app.apk", "jadx"),
        ("rg -n MainActivity .", "search"),
        ("Get-Content README.md", "read_file"),
        ("cat src/main.py", "read_file"),
        ("Get-ChildItem -Recurse .", "list_dir"),
        ("ls -la workspace", "list_dir"),
        ("python scripts/analyze.py --apk app.apk", "script"),
        ("pytest tests/test_foo.py", "script"),
        ("git status", "git"),
        ("secret-command --token private", "shell"),
        ("", "shell"),
        (None, "shell"),
    ],
)
def test_command_category(command: object, category: str) -> None:
    assert _command_category(command) == category


@pytest.mark.parametrize(
    ("category", "status", "label"),
    [
        ("jadx", "running", "正在反编译 APK"),
        ("search", "completed", "本地代码搜索完成"),
        ("read_file", "failed", "本地文件读取失败"),
        ("list_dir", "declined", "本地目录浏览未执行"),
        ("script", "running", "正在运行本地脚本"),
        ("git", "completed", "版本信息查询完成"),
        ("shell", "running", "正在执行本地命令"),
        ("unknown", "running", "正在执行本地命令"),
    ],
)
def test_command_activity_label(category: str, status: str, label: str) -> None:
    assert (
        _activity_label(
            activity_kind="command",
            activity_name=category,
            status=status,
        )
        == label
    )


def test_build_item_activity_event_classifies_command_without_leaking_it() -> None:
    payload = SimpleNamespace(
        thread_id="thread-1",
        turn_id="turn-1",
        item=_thread_item(
            type="commandExecution",
            id="command-1",
            command="jadx -d out secret-token.apk",
            exit_code=0,
            status="completed",
            duration_ms=1200,
        ),
    )

    event = _build_item_activity_event(
        payload=payload,
        conversation_id="conv-1",
        completed=True,
    )

    assert event is not None
    assert event.activity_kind == "command"
    assert event.activity_name == "jadx"
    assert event.activity_label == "APK 反编译完成"
    assert event.detail == "退出码 0"
    serialized = event.model_dump_json()
    assert "jadx -d" not in serialized
    assert "secret-token" not in serialized
