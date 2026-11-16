import importlib
from types import SimpleNamespace

import pytest
from openai_codex import ApprovalMode

from app.applications.linklens.infra.config import Settings
from app.applications.linklens.schemas import ExecutionContext, MCPServerConfig, ToolProfile


def _build_config(monkeypatch, tmp_path):
    agent = importlib.import_module("app.applications.linklens.agents.codex_agent")
    monkeypatch.setattr(agent.settings, "codex_api_key", "test-model-key")
    monkeypatch.setattr(agent.settings, "codex_user_agent", "LinkLens/0.1")
    received = []
    monkeypatch.setattr(agent, "Codex", lambda config: received.append(config))

    context = ExecutionContext(
        run_id="test-run",
        workspace_dir=tmp_path / "workspace",
        codex_home=tmp_path / "codex-home",
    )
    profile = ToolProfile(
        mcp_servers=(
            MCPServerConfig(
                name="linklens",
                url="http://127.0.0.1:8766/mcp",
                tool_timeout_sec=180,
                required=True,
            ),
        )
    )

    agent.build_codex(context=context, tool_profile=profile)
    return received[0], context


def test_build_codex_preserves_provider_and_runtime_context(monkeypatch, tmp_path):
    config, context = _build_config(monkeypatch, tmp_path)

    assert config.cwd == str(context.workspace_dir)
    assert config.env["CODEX_HOME"] == str(context.codex_home)
    assert config.env["LINKLENS_CODEX_API_KEY"] == "test-model-key"
    assert any("wire_api=" in item for item in config.config_overrides)
    assert not any("test-model-key" in item for item in config.config_overrides)
    assert (
        'model_providers.transsion.http_headers='
        '{"User-Agent"="LinkLens/0.1"}'
        in config.config_overrides
    )


def test_build_codex_uses_local_proxy_without_changing_upstream(monkeypatch, tmp_path):
    agent = importlib.import_module("app.applications.linklens.agents.codex_agent")
    monkeypatch.setattr(agent.settings, "codex_base_url", "https://upstream.test/v1")
    monkeypatch.setattr(agent.settings, "codex_proxy_base_url", "http://127.0.0.1:8000/internal/codex/v1")
    config, _ = _build_config(monkeypatch, tmp_path)
    assert 'model_providers.transsion.base_url="http://127.0.0.1:8000/internal/codex/v1"' in config.config_overrides
    assert agent.settings.codex_base_url == "https://upstream.test/v1"


@pytest.mark.parametrize(
    "user_agent",
    ["", "   ", "LinkLens/0.1\r\nX-Test: injected"],
)
def test_settings_rejects_invalid_codex_user_agent(user_agent):
    with pytest.raises(ValueError, match="codex_user_agent"):
        Settings(
            codex_api_key="test-model-key",
            codex_user_agent=user_agent,
        )


def test_settings_normalizes_codex_user_agent():
    configured = Settings(
        codex_api_key="test-model-key",
        codex_user_agent="  LinkLens/0.1  ",
    )

    assert configured.codex_user_agent == "LinkLens/0.1"


def test_build_codex_injects_mcp_server_overrides(monkeypatch, tmp_path):
    config, _ = _build_config(monkeypatch, tmp_path)

    assert (
        'mcp_servers.linklens.url="http://127.0.0.1:8766/mcp"'
        in config.config_overrides
    )
    assert "mcp_servers.linklens.tool_timeout_sec=180.0" in config.config_overrides
    assert "mcp_servers.linklens.required=true" in config.config_overrides
    assert not any(
        "enabled_tools=" in item for item in config.config_overrides
    )


def test_build_codex_without_tool_profile_injects_no_mcp(monkeypatch, tmp_path):
    agent = importlib.import_module("app.applications.linklens.agents.codex_agent")
    monkeypatch.setattr(agent.settings, "codex_api_key", "test-model-key")
    received = []
    monkeypatch.setattr(agent, "Codex", lambda config: received.append(config))
    context = ExecutionContext(
        run_id="test-run",
        workspace_dir=tmp_path / "workspace",
        codex_home=tmp_path / "codex-home",
    )

    agent.build_codex(context=context)

    assert not any(
        item.startswith("mcp_servers.")
        for item in received[0].config_overrides
    )


@pytest.mark.parametrize("existing_thread_id", [None, "existing-thread"])
def test_execute_codex_passes_developer_instructions(
    monkeypatch, tmp_path, existing_thread_id
):
    agent = importlib.import_module("app.applications.linklens.agents.codex_agent")
    thread_options = {}

    class FakeStream:
        def close(self):
            pass

    class FakeHandle:
        id = "turn-123"

        def stream(self):
            return FakeStream()

    class FakeThread:
        id = "thread-123"

        def turn(self, prompt, *, output_schema):
            assert prompt == "test prompt"
            assert output_schema == {"type": "object"}
            return FakeHandle()

    class FakeCodex:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def thread_start(self, **kwargs):
            thread_options.update(kwargs)
            return FakeThread()

        def thread_resume(self, thread_id, **kwargs):
            assert thread_id == "existing-thread"
            thread_options.update(kwargs)
            return FakeThread()

    monkeypatch.setattr(agent, "build_codex", lambda **kwargs: FakeCodex())
    monkeypatch.setattr(
        agent,
        "_collect_turn_result",
        lambda stream, *, turn_id: SimpleNamespace(
            error=None,
            final_response="{}",
            status="completed",
        ),
    )

    result = agent.execute_codex(
        prompt="test prompt",
        developer_instructions="test instructions",
        thread_id=existing_thread_id,
        output_schema={"type": "object"},
        tool_profile=None,
        context=ExecutionContext(
            run_id="test-run",
            workspace_dir=tmp_path / "workspace",
            codex_home=tmp_path / "codex-home",
        ),
    )

    assert thread_options["approval_mode"] is ApprovalMode.deny_all
    assert thread_options["developer_instructions"] == "test instructions"
    assert "base_instructions" not in thread_options
    if existing_thread_id is None:
        assert thread_options["config"]["model_reasoning_summary"] == "detailed"
        assert thread_options["config"]["model_supports_reasoning_summaries"] is True
    assert result.thread_id == "thread-123"
    assert result.turn_id == "turn-123"


def test_read_codex_thread_uses_public_thread_read(monkeypatch, tmp_path):
    agent = importlib.import_module("app.applications.linklens.agents.codex_agent")
    resume_arguments = {}
    read_response = SimpleNamespace(thread=SimpleNamespace(turns=[]))

    class FakeThread:
        def read(self, *, include_turns):
            assert include_turns is True
            return read_response

    class FakeCodex:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def thread_resume(self, thread_id, **kwargs):
            resume_arguments["thread_id"] = thread_id
            resume_arguments.update(kwargs)
            return FakeThread()

    context = ExecutionContext(
        run_id="test-run",
        workspace_dir=tmp_path / "workspace",
        codex_home=tmp_path / "codex-home",
    )
    monkeypatch.setattr(agent, "build_codex", lambda **kwargs: FakeCodex())

    result = agent.read_codex_thread(
        context=context,
        thread_id="  thread-123  ",
    )

    assert result is read_response
    assert resume_arguments == {
        "thread_id": "thread-123",
        "approval_mode": ApprovalMode.deny_all,
        "cwd": str(context.workspace_dir),
        "sandbox": agent.Sandbox.full_access,
    }


def test_read_codex_thread_rejects_blank_thread_id(tmp_path):
    agent = importlib.import_module("app.applications.linklens.agents.codex_agent")

    with pytest.raises(ValueError, match="thread_id"):
        agent.read_codex_thread(
            context=ExecutionContext(
                run_id="test-run",
                workspace_dir=tmp_path / "workspace",
                codex_home=tmp_path / "codex-home",
            ),
            thread_id="   ",
        )
