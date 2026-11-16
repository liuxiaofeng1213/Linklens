from __future__ import annotations

import logging
from _thread import LockType
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from threading import Event, Lock, Thread

from app.applications.linklens.agents.codex_agent import (
    CodexTurnInterrupted,
    TurnControl,
    execute_codex,
    read_codex_thread,
)
from app.applications.linklens.infra.config import settings
from app.applications.linklens.models import Conversation, User
from app.applications.linklens.schemas import CodexExecutionResult, ExecutionContext, ToolProfile
from app.applications.linklens.schemas.conversation import (
    AssistantMessagePart,
    ChatResponse,
    ChatStreamEvent,
    ConversationMessageResponse,
    ConversationMessagesResponse,
)
from app.applications.linklens.services.conversation_service import (
    ConversationNotFoundError,
    ConversationService,
    ConversationThreadConflictError,
)
from app.applications.linklens.services.title_service import ConversationTitleService


CodexExecutor = Callable[..., CodexExecutionResult]
CodexThreadReader = Callable[..., object]
ChatStreamCallback = Callable[[ChatStreamEvent], None]

_LOGGER = logging.getLogger(__name__)
_TEMPORARY_TITLE_LENGTH = 40


class ChatHistoryReadError(RuntimeError):
    """Codex Thread 历史读取失败或返回了无效结构。"""

_ACTIVITY_KINDS = {
    "mcpToolCall": "mcp_tool",
    "commandExecution": "command",
    "webSearch": "web_search",
    "fileChange": "file_change",
    "dynamicToolCall": "dynamic_tool",
    "collabAgentToolCall": "subagent",
    "subAgentActivity": "subagent",
}

_DOWNLOAD_APK_LABELS = {
    "running": "正在获取 APK",
    "completed": "APK 获取完成",
    "failed": "APK 获取失败",
    "declined": "APK 获取未执行",
}

_FEISHU_TOOL_LABELS = {
    "search_feishu_docs": {
        "running": "正在搜索飞书文档",
        "completed": "飞书文档搜索完成",
        "failed": "飞书文档搜索失败",
        "declined": "飞书文档搜索未执行",
    },
    "list_feishu_wiki_children": {
        "running": "正在浏览飞书知识库目录",
        "completed": "飞书知识库目录读取完成",
        "failed": "飞书知识库目录读取失败",
        "declined": "飞书知识库目录读取未执行",
    },
    "fetch_feishu_doc": {
        "running": "正在读取飞书文档正文",
        "completed": "飞书文档正文读取完成",
        "failed": "飞书文档正文读取失败",
        "declined": "飞书文档正文读取未执行",
    },
    "fetch_feishu_slides": {
        "running": "正在读取飞书幻灯片",
        "completed": "飞书幻灯片读取完成",
        "failed": "飞书幻灯片读取失败",
        "declined": "飞书幻灯片读取未执行",
    },
    "list_feishu_bitable_tables": {
        "running": "正在列出飞书多维表格",
        "completed": "飞书多维表格列表读取完成",
        "failed": "飞书多维表格列表读取失败",
        "declined": "飞书多维表格列表读取未执行",
    },
    "list_feishu_bitable_records": {
        "running": "正在读取飞书多维表格记录",
        "completed": "飞书多维表格记录读取完成",
        "failed": "飞书多维表格记录读取失败",
        "declined": "飞书多维表格记录读取未执行",
    },
    "create_feishu_cooperation_report": {
        "running": "正在写入飞书合作情报文档",
        "completed": "飞书合作情报文档已创建",
        "failed": "飞书合作情报文档写入失败",
        "declined": "飞书合作情报文档写入未执行",
    },
}

# commandExecution 按命令内容细分；只用于文案，不把原始 command 回传前端。
_COMMAND_CATEGORY_LABELS: dict[str, dict[str, str]] = {
    "jadx": {
        "running": "正在反编译 APK",
        "completed": "APK 反编译完成",
        "failed": "APK 反编译失败",
        "declined": "APK 反编译未执行",
    },
    "search": {
        "running": "正在搜索本地代码",
        "completed": "本地代码搜索完成",
        "failed": "本地代码搜索失败",
        "declined": "本地代码搜索未执行",
    },
    "read_file": {
        "running": "正在读取本地文件",
        "completed": "本地文件读取完成",
        "failed": "本地文件读取失败",
        "declined": "本地文件读取未执行",
    },
    "list_dir": {
        "running": "正在浏览本地目录",
        "completed": "本地目录浏览完成",
        "failed": "本地目录浏览失败",
        "declined": "本地目录浏览未执行",
    },
    "script": {
        "running": "正在运行本地脚本",
        "completed": "本地脚本执行完成",
        "failed": "本地脚本执行失败",
        "declined": "本地脚本执行未执行",
    },
    "git": {
        "running": "正在查询版本信息",
        "completed": "版本信息查询完成",
        "failed": "版本信息查询失败",
        "declined": "版本信息查询未执行",
    },
    "shell": {
        "running": "正在执行本地命令",
        "completed": "本地命令执行完成",
        "failed": "本地命令执行失败",
        "declined": "本地命令执行未执行",
    },
}

# (category, 命中子串)；按优先级从上到下匹配。command 会两侧补空格并转小写后再比。
_COMMAND_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("jadx", ("jadx", "decompile_apk.py")),
    ("search", (" rg ", " rg.exe", " grep ", " findstr", " select-string")),
    (
        "read_file",
        (
            " get-content",
            " cat ",
            " type ",
            " head ",
            " tail ",
            " read-file",
            " get-itemcontent",
        ),
    ),
    (
        "list_dir",
        (" get-childitem", " dir ", " ls ", " tree ", " tree.exe"),
    ),
    (
        "script",
        (
            " python ",
            " python.exe",
            " py ",
            " pytest",
            ".py ",
            ".py\"",
            ".py'",
            ".ps1",
            " bash ",
            " sh ",
        ),
    ),
    ("git", (" git ", " git.exe")),
)


@dataclass
class _LockEntry:
    lock: LockType
    users: int = 0


class ChatService:
    """执行普通聊天，并维护 LinkLens 会话与 Codex Thread 的绑定。"""

    def __init__(
        self,
        conversation_service: ConversationService,
        *,
        tool_profile: ToolProfile | None = None,
        codex_home_root: Path | None = None,
        workspace_root: Path | None = None,
        executor: CodexExecutor = execute_codex,
        thread_reader: CodexThreadReader = read_codex_thread,
        title_service: ConversationTitleService | None = None,
    ) -> None:
        self.conversation_service = conversation_service
        self.tool_profile = tool_profile
        self.codex_home_root = codex_home_root or settings.codex_home
        self.workspace_root = (
            workspace_root
            or settings.codex_cwd / ".linklens-data" / "workspaces"
        )
        self.executor = executor
        self.thread_reader = thread_reader
        self.title_service = title_service
        self.developer_instructions = files("app.applications.linklens.agents").joinpath(
            "system_prompt.md"
        ).read_text(encoding="utf-8").strip()
        if not self.developer_instructions:
            raise ValueError("Linklens system prompt 不能为空")

        self._lock_entries: dict[str, _LockEntry] = {}
        self._lock_entries_guard = Lock()
        self._active_turns: dict[str, TurnControl] = {}
        self._active_turns_guard = Lock()

    def send_message(
        self,
        *,
        owner: User,
        conversation_id: str,
        message: str,
        on_stream_event: ChatStreamCallback | None = None,
    ) -> ChatResponse | None:
        """向一个属于当前用户的会话发送消息。"""

        if not message.strip():
            raise ValueError("message 不能只包含空白字符")

        with (
            self._conversation_lock(conversation_id),
            self._active_turn(owner, conversation_id) as active,
        ):
            conversation, control = active

            if not self.conversation_service.touch_owned(
                conversation_id=conversation.id,
                owner_user_id=owner.id,
            ):
                raise ConversationNotFoundError(conversation_id)

            context = self._build_context(
                owner_user_id=owner.id,
                conversation_id=conversation.id,
            )

            bound_thread_id = conversation.codex_thread_id
            active_turn_id: str | None = None
            activity_metadata: dict[str, tuple[str, str]] = {}
            message_phases: dict[str, str | None] = {}
            stream_active = Event()
            stream_active.set()

            def emit(event: ChatStreamEvent) -> None:
                if on_stream_event is not None:
                    on_stream_event(event)

            def emit_title_if_stream_active(title: str) -> None:
                if stream_active.is_set():
                    emit(
                        ChatStreamEvent(
                            type="conversation_updated",
                            conversation_id=conversation.id,
                            title=title,
                        )
                    )

            if conversation.title is None:
                temporary_title = _temporary_title(message)
                title_created = self.conversation_service.set_initial_title(
                    conversation_id=conversation.id,
                    owner_user_id=owner.id,
                    title=temporary_title,
                )
                if title_created:
                    emit_title_if_stream_active(temporary_title)
                    self._start_title_generation(
                        conversation_id=conversation.id,
                        owner_user_id=owner.id,
                        message=message,
                        temporary_title=temporary_title,
                        on_title_updated=emit_title_if_stream_active,
                    )

            def ensure_thread_binding(thread_id: str) -> None:
                nonlocal bound_thread_id

                if bound_thread_id is None:
                    self.conversation_service.bind_thread(
                        conversation_id=conversation.id,
                        owner_user_id=owner.id,
                        thread_id=thread_id,
                    )
                    bound_thread_id = thread_id
                    return

                if bound_thread_id != thread_id:
                    raise ConversationThreadConflictError(
                        "Codex 返回了与当前会话不一致的 Thread ID"
                    )

            def handle_codex_event(notification: object) -> None:
                nonlocal active_turn_id

                method = getattr(notification, "method", None)
                payload = getattr(notification, "payload", None)

                if method == "turn/started":
                    thread_id = getattr(payload, "thread_id", None)
                    turn = getattr(payload, "turn", None)
                    turn_id = getattr(turn, "id", None)

                    if not isinstance(thread_id, str):
                        raise RuntimeError(
                            "Codex turn/started 事件缺少 thread_id"
                        )
                    if not isinstance(turn_id, str):
                        raise RuntimeError(
                            "Codex turn/started 事件缺少 turn_id"
                        )

                    ensure_thread_binding(thread_id)
                    active_turn_id = turn_id
                    emit(
                        ChatStreamEvent(
                            type="started",
                            conversation_id=conversation.id,
                            turn_id=turn_id,
                        )
                    )
                    return

                if method in {"item/started", "item/completed"}:
                    item = getattr(payload, "item", None)
                    root = getattr(item, "root", item)
                    if getattr(root, "type", None) == "agentMessage":
                        item_id = getattr(root, "id", None)
                        if not isinstance(item_id, str):
                            return
                        phase = _message_phase(root)
                        message_phases[item_id] = phase
                        # Completed carries authoritative text/phase and repairs
                        # missing deltas or classification only known at the end.
                        emit(ChatStreamEvent(
                            type="message_updated",
                            conversation_id=conversation.id,
                            turn_id=getattr(payload, "turn_id", active_turn_id),
                            message_id=item_id,
                            phase=phase,
                            text=getattr(root, "text", ""),
                        ))
                        return
                    activity = _build_item_activity_event(
                        payload=payload,
                        conversation_id=conversation.id,
                        completed=method == "item/completed",
                    )
                    if activity is None:
                        return

                    if activity.activity_status == "running":
                        activity_metadata[activity.activity_id] = (
                            activity.activity_kind,
                            activity.activity_name,
                        )
                    else:
                        activity_metadata.pop(activity.activity_id, None)

                    emit(activity)
                    return

                if method == "item/mcpToolCall/progress":
                    activity_id = getattr(payload, "item_id", None)
                    metadata = activity_metadata.get(activity_id)
                    if metadata is None:
                        return

                    thread_id = getattr(payload, "thread_id", None)
                    turn_id = getattr(payload, "turn_id", None)
                    message = _sanitize_activity_detail(
                        getattr(payload, "message", None)
                    )
                    if not isinstance(thread_id, str):
                        return
                    if not isinstance(turn_id, str):
                        return

                    activity_kind, activity_name = metadata
                    emit(
                        ChatStreamEvent(
                            type="activity",
                            conversation_id=conversation.id,
                            turn_id=turn_id,
                            activity_id=activity_id,
                            activity_kind=activity_kind,
                            activity_name=activity_name,
                            activity_label=_activity_label(
                                activity_kind=activity_kind,
                                activity_name=activity_name,
                                status="running",
                            ),
                            activity_status="running",
                            detail=message,
                        )
                    )
                    return

                if method in {
                    "item/reasoning/summaryTextDelta",
                    "item/reasoning/textDelta",
                }:
                    thread_id = getattr(payload, "thread_id", None)
                    turn_id = getattr(payload, "turn_id", None)
                    delta = getattr(payload, "delta", None)

                    if not isinstance(thread_id, str):
                        raise RuntimeError(
                            "Codex reasoning 增量事件缺少 thread_id"
                        )
                    if not isinstance(turn_id, str):
                        raise RuntimeError(
                            "Codex reasoning 增量事件缺少 turn_id"
                        )
                    if not isinstance(delta, str) or not delta:
                        return

                    emit(
                        ChatStreamEvent(
                            type="reasoning_delta",
                            conversation_id=conversation.id,
                            turn_id=turn_id,
                            delta=delta,
                        )
                    )
                    return

                if method == "item/reasoning/summaryPartAdded":
                    # 新 summary 段落开始，除首段外插入分段。
                    thread_id = getattr(payload, "thread_id", None)
                    turn_id = getattr(payload, "turn_id", None)
                    summary_index = getattr(payload, "summary_index", None)

                    if not isinstance(thread_id, str):
                        return
                    if not isinstance(turn_id, str):
                        return
                    if not isinstance(summary_index, int) or summary_index <= 0:
                        return

                    emit(
                        ChatStreamEvent(
                            type="reasoning_delta",
                            conversation_id=conversation.id,
                            turn_id=turn_id,
                            delta="\n\n",
                        )
                    )
                    return

                if method == "item/agentMessage/delta":
                    thread_id = getattr(payload, "thread_id", None)
                    turn_id = getattr(payload, "turn_id", None)
                    delta = getattr(payload, "delta", None)

                    if not isinstance(thread_id, str):
                        raise RuntimeError(
                            "Codex 文本增量事件缺少 thread_id"
                        )
                    if not isinstance(turn_id, str):
                        raise RuntimeError(
                            "Codex 文本增量事件缺少 turn_id"
                        )
                    if not isinstance(delta, str):
                        raise RuntimeError(
                            "Codex 文本增量事件缺少 delta"
                        )

                    if delta:
                        emit(
                            ChatStreamEvent(
                                type="text_delta",
                                conversation_id=conversation.id,
                                turn_id=turn_id,
                                delta=delta,
                                message_id=getattr(payload, "item_id", None),
                                phase=message_phases.get(getattr(payload, "item_id", None)),
                            )
                        )

            try:
                result = self.executor(
                    prompt=message,
                    context=context,
                    developer_instructions=self.developer_instructions,
                    thread_id=conversation.codex_thread_id,
                    output_schema=None,
                    tool_profile=self.tool_profile,
                    on_event=handle_codex_event,
                    control=control,
                )

                # 兼容测试执行器，或未产生 turn/started 的异常情况。
                ensure_thread_binding(result.thread_id)
                stream_active.clear()
                emit(
                    ChatStreamEvent(
                        type="completed",
                        conversation_id=conversation.id,
                        turn_id=result.turn_id,
                    )
                )
            except CodexTurnInterrupted as interrupted:
                if interrupted.thread_id is not None:
                    ensure_thread_binding(interrupted.thread_id)
                stream_active.clear()
                emit(
                    ChatStreamEvent(
                        type="cancelled",
                        conversation_id=conversation.id,
                        turn_id=interrupted.turn_id or active_turn_id,
                    )
                )
                return None
            except Exception:
                stream_active.clear()
                emit(
                    ChatStreamEvent(
                        type="error",
                        conversation_id=conversation.id,
                        turn_id=active_turn_id,
                        message="聊天执行失败",
                    )
                )
                raise

            return ChatResponse(
                conversation_id=conversation.id,
                turn_id=result.turn_id,
                content=result.final_response,
            )

    def stop_active_turn(self, *, owner: User, conversation_id: str) -> bool:
        """请求停止当前用户会话正在执行的 Turn；无活动任务时返回 False。"""

        conversation = self.conversation_service.get_owned(
            conversation_id=conversation_id,
            owner_user_id=owner.id,
        )
        if conversation is None:
            raise ConversationNotFoundError(conversation_id)

        with self._active_turns_guard:
            control = self._active_turns.get(conversation_id)
        return control.request_stop() if control is not None else False

    def read_messages(
        self,
        *,
        owner: User,
        conversation_id: str,
    ) -> ConversationMessagesResponse:
        """读取当前用户会话中允许前端展示的消息历史。"""

        with self._conversation_lock(conversation_id):
            conversation = self.conversation_service.get_owned(
                conversation_id=conversation_id,
                owner_user_id=owner.id,
            )
            if conversation is None:
                raise ConversationNotFoundError(conversation_id)

            if conversation.codex_thread_id is None:
                return ConversationMessagesResponse(
                    conversation_id=conversation.id,
                    messages=[],
                )

            context = self._build_context(
                owner_user_id=owner.id,
                conversation_id=conversation.id,
            )
            try:
                history = self.thread_reader(
                    context=context,
                    thread_id=conversation.codex_thread_id,
                )
                messages = _build_visible_messages(history)
            except Exception as error:
                raise ChatHistoryReadError(
                    "Codex Thread 历史读取失败"
                ) from error

            return ConversationMessagesResponse(
                conversation_id=conversation.id,
                messages=messages,
            )

    def _start_title_generation(
        self,
        *,
        conversation_id: str,
        owner_user_id: str,
        message: str,
        temporary_title: str,
        on_title_updated: Callable[[str], None],
    ) -> None:
        """启动不阻塞聊天流的标题生成任务。"""

        if self.title_service is None:
            return

        def generate_title() -> None:
            try:
                generated_title = self.title_service.generate(message)
                updated = (
                    self.conversation_service.replace_title_if_current(
                        conversation_id=conversation_id,
                        owner_user_id=owner_user_id,
                        current_title=temporary_title,
                        new_title=generated_title,
                    )
                )
                if updated is not None and updated.title is not None:
                    on_title_updated(updated.title)
            except Exception:
                _LOGGER.warning(
                    "会话标题后台生成失败: conversation_id=%s",
                    conversation_id,
                    exc_info=True,
                )

        Thread(
            target=generate_title,
            name=f"conversation-title-{conversation_id[:8]}",
            daemon=True,
        ).start()

    def _build_context(
        self,
        *,
        owner_user_id: str,
        conversation_id: str,
    ) -> ExecutionContext:
        workspace_dir = (
            self.workspace_root / owner_user_id / conversation_id
        )
        workspace_dir.mkdir(parents=True, exist_ok=True)

        return ExecutionContext(
            run_id=conversation_id,
            codex_home=self.codex_home_root / "users" / owner_user_id,
            workspace_dir=workspace_dir,
        )

    @contextmanager
    def _active_turn(
        self,
        owner: User,
        conversation_id: str,
    ) -> Iterator[tuple[Conversation, TurnControl]]:
        """校验所有权并登记本次执行，离开时清除停止入口。"""

        conversation = self.conversation_service.get_owned(
            conversation_id=conversation_id,
            owner_user_id=owner.id,
        )
        if conversation is None:
            raise ConversationNotFoundError(conversation_id)

        control = TurnControl()
        with self._active_turns_guard:
            self._active_turns[conversation_id] = control
        try:
            yield conversation, control
        finally:
            control.finish()
            with self._active_turns_guard:
                if self._active_turns.get(conversation_id) is control:
                    self._active_turns.pop(conversation_id)

    @contextmanager
    def _conversation_lock(self, conversation_id: str) -> Iterator[None]:
        """在当前 Python 进程内串行执行同一会话的 Turn。"""

        with self._lock_entries_guard:
            entry = self._lock_entries.get(conversation_id)
            if entry is None:
                entry = _LockEntry(lock=Lock())
                self._lock_entries[conversation_id] = entry
            entry.users += 1

        entry.lock.acquire()
        try:
            yield
        finally:
            entry.lock.release()
            with self._lock_entries_guard:
                entry.users -= 1
                if entry.users == 0:
                    self._lock_entries.pop(conversation_id, None)


def _build_item_activity_event(
    *,
    payload: object,
    conversation_id: str,
    completed: bool,
) -> ChatStreamEvent | None:
    """将 Codex Item 生命周期事件转换成前端活动事件。"""

    item = getattr(payload, "item", None)
    root = getattr(item, "root", None)
    item_type = getattr(root, "type", None)
    activity_kind = _ACTIVITY_KINDS.get(item_type)
    activity_id = getattr(root, "id", None)
    thread_id = getattr(payload, "thread_id", None)
    turn_id = getattr(payload, "turn_id", None)

    if activity_kind is None:
        return None
    if not isinstance(activity_id, str):
        return None
    if not isinstance(thread_id, str):
        return None
    if not isinstance(turn_id, str):
        return None

    activity_name = _activity_name(root, item_type)
    status = _activity_status(root, completed=completed)
    duration_ms = getattr(root, "duration_ms", None)
    if not isinstance(duration_ms, int) or duration_ms < 0:
        duration_ms = None

    detail = None
    if item_type == "commandExecution" and completed:
        exit_code = getattr(root, "exit_code", None)
        if isinstance(exit_code, int):
            detail = f"退出码 {exit_code}"

    return ChatStreamEvent(
        type="activity",
        conversation_id=conversation_id,
        turn_id=turn_id,
        activity_id=activity_id,
        activity_kind=activity_kind,
        activity_name=activity_name,
        activity_label=_activity_label(
            activity_kind=activity_kind,
            activity_name=activity_name,
            status=status,
        ),
        activity_status=status,
        detail=detail,
        duration_ms=duration_ms,
    )


def _activity_name(root: object, item_type: object) -> str:
    if item_type in {"mcpToolCall", "dynamicToolCall"}:
        tool = getattr(root, "tool", None)
        if isinstance(tool, str) and tool:
            return tool

    if item_type == "collabAgentToolCall":
        tool = getattr(root, "tool", None)
        value = getattr(tool, "value", tool)
        if isinstance(value, str) and value:
            return value

    if item_type == "commandExecution":
        return _command_category(getattr(root, "command", None))

    return {
        "webSearch": "web_search",
        "fileChange": "file_change",
        "subAgentActivity": "subagent",
    }.get(item_type, "activity")


def _command_category(command: object) -> str:
    """将 shell 命令粗分为前端可展示的类别名；未知命令回落为 shell。"""

    if not isinstance(command, str) or not command.strip():
        return "shell"

    haystack = f" {command.lower()} "
    for category, needles in _COMMAND_CATEGORY_RULES:
        if any(needle in haystack for needle in needles):
            return category
    return "shell"


def _activity_status(root: object, *, completed: bool) -> str:
    if not completed:
        return "running"

    status = getattr(root, "status", None)
    value = getattr(status, "value", status)
    return {
        "inProgress": "running",
        "completed": "completed",
        "failed": "failed",
        "declined": "declined",
    }.get(value, "completed")


def _activity_label(
    *,
    activity_kind: str,
    activity_name: str,
    status: str,
) -> str:
    if activity_kind == "mcp_tool" and activity_name == "download_apk":
        return _DOWNLOAD_APK_LABELS[status]
    if activity_kind == "mcp_tool" and activity_name in _FEISHU_TOOL_LABELS:
        return _FEISHU_TOOL_LABELS[activity_name][status]
    if activity_kind == "command":
        labels = _COMMAND_CATEGORY_LABELS.get(
            activity_name,
            _COMMAND_CATEGORY_LABELS["shell"],
        )
        return labels[status]

    labels = {
        "mcp_tool": {
            "running": f"正在调用工具：{activity_name}",
            "completed": f"工具执行完成：{activity_name}",
            "failed": f"工具执行失败：{activity_name}",
            "declined": f"工具未执行：{activity_name}",
        },
        "web_search": {
            "running": "正在搜索公开资料",
            "completed": "公开资料搜索完成",
            "failed": "公开资料搜索失败",
            "declined": "公开资料搜索未执行",
        },
        "file_change": {
            "running": "正在更新分析文件",
            "completed": "分析文件更新完成",
            "failed": "分析文件更新失败",
            "declined": "分析文件更新未执行",
        },
        "dynamic_tool": {
            "running": f"正在调用扩展工具：{activity_name}",
            "completed": f"扩展工具执行完成：{activity_name}",
            "failed": f"扩展工具执行失败：{activity_name}",
            "declined": f"扩展工具未执行：{activity_name}",
        },
        "subagent": {
            "running": "正在执行并行分析",
            "completed": "并行分析完成",
            "failed": "并行分析失败",
            "declined": "并行分析未执行",
        },
    }
    return labels[activity_kind][status]


def _sanitize_activity_detail(value: object) -> str | None:
    if not isinstance(value, str):
        return None

    printable = "".join(
        character
        for character in value
        if character.isprintable() or character in "\n\t"
    )
    normalized = " ".join(printable.split())
    if not normalized:
        return None
    return normalized[:256]


def _temporary_title(message: str) -> str:
    normalized_message = " ".join(message.split())
    if len(normalized_message) <= _TEMPORARY_TITLE_LENGTH:
        return normalized_message
    return normalized_message[: _TEMPORARY_TITLE_LENGTH - 1].rstrip() + "…"


def _message_phase(item: object) -> str | None:
    phase = getattr(item, "phase", None)
    value = getattr(phase, "value", phase)
    return value if value in {"commentary", "final_answer"} else None


def _build_visible_messages(
    history: object,
) -> list[ConversationMessageResponse]:
    thread = getattr(history, "thread", None)
    turns = getattr(thread, "turns", None)
    if not isinstance(turns, list):
        raise ValueError("Thread 历史缺少 turns")

    messages: list[ConversationMessageResponse] = []
    for turn in turns:
        turn_id = getattr(turn, "id", None)
        items = getattr(turn, "items", None)
        if not isinstance(turn_id, str) or not isinstance(items, list):
            raise ValueError("Thread Turn 结构不合法")

        assistant_messages: list[AssistantMessagePart] = []
        turn_reasoning: str | None = None

        for item in items:
            root = getattr(item, "root", None)
            item_type = getattr(root, "type", None)

            if item_type == "userMessage":
                message = _build_user_message(root, turn_id=turn_id)
                if message is not None:
                    messages.append(message)
                continue

            if item_type == "reasoning":
                reasoning_text = _extract_reasoning_text(root)
                if reasoning_text:
                    turn_reasoning = (
                        f"{turn_reasoning}\n\n{reasoning_text}"
                        if turn_reasoning
                        else reasoning_text
                    )
                continue

            if item_type == "agentMessage":
                message = _build_assistant_message(
                    root,
                    turn_id=turn_id,
                    reasoning=turn_reasoning,
                )
                if message is None:
                    continue
                assistant_messages.append(
                    AssistantMessagePart(id=message.id, text=message.content, phase=_message_phase(root))
                )

        final_messages = [
            message
            for message in assistant_messages
            if message.phase == "final_answer"
        ]
        unknown_messages = [message for message in assistant_messages if message.phase is None]
        answers = final_messages or unknown_messages[-1:]
        if assistant_messages:
            messages.append(ConversationMessageResponse(
                id=(answers or assistant_messages)[-1].id,
                turn_id=turn_id,
                role="assistant",
                content="\n\n".join(message.text for message in answers),
                reasoning=turn_reasoning,
                message_parts=assistant_messages,
            ))

    return messages


def _build_user_message(
    item: object,
    *,
    turn_id: str,
) -> ConversationMessageResponse | None:
    item_id = getattr(item, "id", None)
    content_items = getattr(item, "content", None)
    if not isinstance(item_id, str) or not isinstance(content_items, list):
        raise ValueError("UserMessage 结构不合法")

    texts: list[str] = []
    for content in content_items:
        root = getattr(content, "root", None)
        if getattr(root, "type", None) != "text":
            continue
        text = getattr(root, "text", None)
        if isinstance(text, str) and text.strip():
            texts.append(text.strip())

    if not texts:
        return None
    return ConversationMessageResponse(
        id=item_id,
        turn_id=turn_id,
        role="user",
        content="\n".join(texts),
    )


def _build_assistant_message(
    item: object,
    *,
    turn_id: str,
    reasoning: str | None = None,
) -> ConversationMessageResponse | None:
    item_id = getattr(item, "id", None)
    text = getattr(item, "text", None)
    if not isinstance(item_id, str) or not isinstance(text, str):
        raise ValueError("AgentMessage 结构不合法")
    if not text.strip():
        return None
    normalized_reasoning = reasoning.strip() if reasoning else None
    return ConversationMessageResponse(
        id=item_id,
        turn_id=turn_id,
        role="assistant",
        content=text.strip(),
        reasoning=normalized_reasoning or None,
    )


def _extract_reasoning_text(item: object) -> str | None:
    """从持久化的 ReasoningThreadItem 中提取可展示的思考摘要文本。"""

    summary = getattr(item, "summary", None)
    content = getattr(item, "content", None)

    parts: list[str] = []
    for source in (summary, content):
        if not isinstance(source, list):
            continue
        for entry in source:
            if isinstance(entry, str):
                stripped = entry.strip()
                if stripped:
                    parts.append(stripped)

    if not parts:
        return None
    return "\n\n".join(parts)
