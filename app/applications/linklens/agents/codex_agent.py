from collections.abc import Callable, Iterator
from threading import Lock
from typing import TYPE_CHECKING

from openai_codex import ApprovalMode, Codex, CodexConfig, Sandbox, TurnHandle

from openai_codex.api import _collect_turn_result
from openai_codex.types import TurnStatus

from app.applications.linklens.infra.config import CODEX_API_KEY_ENV, settings
from app.applications.linklens.schemas import (
    CodexExecutionResult,
    ExecutionContext,
    MCPServerConfig,
    ToolProfile,
)


if TYPE_CHECKING:
    from openai_codex.generated.v2_all import ThreadReadResponse


EventCallback = Callable[[object], None]


class CodexAgentError(RuntimeError):
    """Codex 执行未成功，或者没有返回最终响应。"""


class CodexTurnInterrupted(Exception):
    """本次 Turn 已停止；可能在 Turn 创建前就收到停止请求。"""

    def __init__(self, *, thread_id: str | None, turn_id: str | None) -> None:
        self.thread_id = thread_id
        self.turn_id = turn_id
        super().__init__("Codex turn 已停止")


class TurnControl:
    """在请求线程和 Codex 执行线程之间传递一次停止请求。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._stop_requested = False
        self._interrupt_sent = False
        self._finished = False
        self._handle: TurnHandle | None = None

    @property
    def stop_requested(self) -> bool:
        with self._lock:
            return self._stop_requested

    def request_stop(self) -> bool:
        """请求停止；Turn 尚未创建时由 attach 在创建后执行中断。"""

        with self._lock:
            if self._finished:
                return False
            self._stop_requested = True
            if self._handle is not None and not self._interrupt_sent:
                self._handle.interrupt()
                self._interrupt_sent = True
            return True

    def attach(self, handle: TurnHandle) -> None:
        """登记当前 Turn，补发早于句柄创建的停止请求。"""

        with self._lock:
            if self._finished:
                raise RuntimeError("不能登记已结束的 Turn")
            self._handle = handle
            if self._stop_requested and not self._interrupt_sent:
                handle.interrupt()
                self._interrupt_sent = True

    def finish(self) -> None:
        """Turn 结束后撤销句柄，避免对已关闭的客户端发中断。"""

        with self._lock:
            self._finished = True
            self._handle = None


def build_codex(
    *,
    context: ExecutionContext,
    tool_profile: ToolProfile | None = None,
) -> Codex:
    """根据运行环境和工具配置创建 Codex 客户端。"""

    context.codex_home.mkdir(parents=True, exist_ok=True)

    provider = settings.codex_model_provider
    runtime_env = {
        CODEX_API_KEY_ENV: settings.codex_api_key,
        "CODEX_HOME": str(context.codex_home),
        "LINKLENS_JADX_EXECUTABLE": (
            str(settings.jadx_executable)
            if settings.jadx_executable is not None
            else ""
        ),
    }

    config_overrides = [
        f"model_provider={_toml_str(provider)}",
        (
            f"model_providers.{provider}.name="
            f"{_toml_str('Transsion SW AI')}"
        ),
        (
            f"model_providers.{provider}.base_url="
            f"{_toml_str(settings.codex_proxy_base_url or settings.codex_base_url)}"
        ),
        (
            f"model_providers.{provider}.env_key="
            f"{_toml_str(CODEX_API_KEY_ENV)}"
        ),
        (
            f"model_providers.{provider}.wire_api="
            f"{_toml_str('responses')}"
        ),
        f"model_providers.{provider}.requires_openai_auth=false",
        (
            f"model_providers.{provider}.http_headers="
            f'{{"User-Agent"={_toml_str(settings.codex_user_agent)}}}'
        ),
    ]

    if tool_profile is not None:
        for server in tool_profile.mcp_servers:
            config_overrides.extend(_mcp_config_overrides(server))

    return Codex(
        CodexConfig(
            cwd=str(context.workspace_dir),
            env=runtime_env,
            config_overrides=tuple(config_overrides),
        )
    )


def execute_codex(
    *,
    prompt: str,
    context: ExecutionContext,
    developer_instructions: str | None = None,
    thread_id: str | None = None,
    output_schema: dict[str, object] | None = None,
    tool_profile: ToolProfile | None = None,
    on_event: EventCallback | None = None,
    control: TurnControl | None = None,
) -> CodexExecutionResult:
    """
    每次调用独立启动并关闭一个 Codex 进程，根据 thread_id 创建或恢复
    会话，再执行一个 Turn。
    """

    if thread_id is not None and not thread_id.strip():
        raise ValueError("thread_id 不能是空字符串或只有空格")
    if control is not None and control.stop_requested:
        control.finish()
        raise CodexTurnInterrupted(thread_id=thread_id, turn_id=None)

    current_instructions = developer_instructions
    if control is not None and control.stop_requested:
        control.finish()
        raise CodexTurnInterrupted(thread_id=thread_id, turn_id=None)

    with build_codex(
        context=context,
        tool_profile=tool_profile,
    ) as codex:
        if thread_id is None:
            thread = codex.thread_start(
                approval_mode=ApprovalMode.deny_all,
                model=settings.codex_model,
                model_provider=settings.codex_model_provider,
                developer_instructions=current_instructions,
                ephemeral=False,
                cwd=str(context.workspace_dir),
                sandbox=Sandbox.full_access,
                config={
                    "model_reasoning_effort": settings.codex_reasoning_effort,
                    "model_reasoning_summary": settings.codex_reasoning_summary,
                    "model_supports_reasoning_summaries": True,
                },
            )
        else:
            resume_options = {}
            if current_instructions is not None:
                resume_options["developer_instructions"] = current_instructions
            thread = codex.thread_resume(
                thread_id,
                approval_mode=ApprovalMode.deny_all,
                cwd=str(context.workspace_dir),
                sandbox=Sandbox.full_access,
                **resume_options,
            )

        if control is not None and control.stop_requested:
            control.finish()
            raise CodexTurnInterrupted(thread_id=thread.id, turn_id=None)

        handle = thread.turn(
            prompt,
            output_schema=output_schema,
        )
        stream = handle.stream()

        try:
            if control is not None:
                control.attach(handle)
            turn_result = _collect_turn_result(
                _tap(stream, on_event, control),
                turn_id=handle.id,
            )
        finally:
            if control is not None:
                control.finish()
            stream.close()

    status = getattr(turn_result.status, "value", turn_result.status)
    if status == TurnStatus.interrupted.value:
        raise CodexTurnInterrupted(thread_id=thread.id, turn_id=handle.id)

    if (
        status != TurnStatus.completed.value
        or turn_result.error is not None
        or turn_result.final_response is None
    ):
        raise CodexAgentError(
            "Codex turn 未成功: "
            f"status={turn_result.status!r}, "
            f"error={turn_result.error!r}"
        )

    return CodexExecutionResult(
        final_response=turn_result.final_response,
        thread_id=thread.id,
        turn_id=handle.id,
    )


def read_codex_thread(
    *,
    context: ExecutionContext,
    thread_id: str,
) -> "ThreadReadResponse":
    """读取一个已持久化 Codex Thread 的完整 Turn 历史。"""

    normalized_thread_id = thread_id.strip()
    if not normalized_thread_id:
        raise ValueError("thread_id 不能是空字符串或只有空格")

    with build_codex(context=context) as codex:
        thread = codex.thread_resume(
            normalized_thread_id,
            approval_mode=ApprovalMode.deny_all,
            cwd=str(context.workspace_dir),
            sandbox=Sandbox.full_access,
        )
        return thread.read(include_turns=True)


def _mcp_config_overrides(
    server: MCPServerConfig,
) -> tuple[str, ...]:
    """将一个 MCP 服务转换为 Codex TOML overrides。"""

    prefix = f"mcp_servers.{server.name}"
    return (
        f"{prefix}.url={_toml_str(server.url)}",
        f"{prefix}.tool_timeout_sec={server.tool_timeout_sec}",
        f"{prefix}.required={_toml_bool(server.required)}",
    )


def _tap(
    stream: Iterator[object],
    on_event: EventCallback | None,
    control: TurnControl | None = None,
) -> Iterator[object]:
    """转发流事件，同时保持事件原样进入 SDK collector。"""

    for notification in stream:
        if (
            control is not None
            and getattr(notification, "method", None) == "turn/completed"
        ):
            control.finish()
        if on_event is not None:
            on_event(notification)
        yield notification


def _toml_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _toml_bool(value: bool) -> str:
    return "true" if value else "false"
