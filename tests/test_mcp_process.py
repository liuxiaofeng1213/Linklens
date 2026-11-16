from types import SimpleNamespace

import pytest

from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.tools import mcp_process


def test_start_managed_mcp_respects_autostart_false():
    settings = APKSettings(
        _env_file=None,
        mcp_autostart=False,
        workspace_root="workspace/apks",
    )
    assert mcp_process.start_managed_mcp(settings) is None


def test_start_managed_mcp_skips_when_port_busy(monkeypatch):
    settings = APKSettings(
        _env_file=None,
        mcp_autostart=True,
        mcp_port=8765,
        workspace_root="workspace/apks",
    )
    monkeypatch.setattr(mcp_process, "_port_open", lambda host, port: True)
    assert mcp_process.start_managed_mcp(settings) is None


def test_managed_mcp_stop_terminates_process():
    calls: list[str] = []

    class FakeProcess:
        def __init__(self) -> None:
            self.pid = 123
            self._alive = True

        def poll(self):
            return None if self._alive else 0

        def terminate(self) -> None:
            calls.append("terminate")
            self._alive = False

        def kill(self) -> None:
            calls.append("kill")
            self._alive = False

        def wait(self, timeout=None):
            calls.append(f"wait:{timeout}")
            return 0

    managed = mcp_process.ManagedMcpProcess(
        process=FakeProcess(),  # type: ignore[arg-type]
        host="127.0.0.1",
        port=8765,
    )
    managed.stop()
    assert calls == ["terminate", "wait:8.0"]
    assert managed.process is None


def test_managed_child_can_finish_after_large_stderr_output(monkeypatch, capfd):
    """真实子进程写出超过管道容量的日志后仍能退出，无需父进程读 stderr。"""
    settings = APKSettings(_env_file=None, mcp_autostart=True)
    real_popen = mcp_process.subprocess.Popen
    children = []
    output_size = 512 * 1024

    def spawn_log_writer(command, **kwargs):
        child = real_popen(
            [
                mcp_process.sys.executable,
                "-c",
                f"import sys; sys.stderr.write('x' * {output_size}); sys.stderr.flush()",
            ],
            **kwargs,
        )
        children.append(child)
        return child

    def wait_for_writer(host, port, process):
        assert process.wait(timeout=5) == 0

    monkeypatch.setattr(mcp_process, "_port_open", lambda host, port: False)
    monkeypatch.setattr(mcp_process.subprocess, "Popen", spawn_log_writer)
    monkeypatch.setattr(mcp_process, "_wait_until_ready", wait_for_writer)
    try:
        managed = mcp_process.start_managed_mcp(settings)
        assert managed is not None
        assert managed.process.stderr is None
        assert capfd.readouterr().err.count("x") >= output_size
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize("already_exited", [False, True])
def test_start_failure_cleans_up_without_reading_stderr(monkeypatch, already_exited):
    settings = APKSettings(_env_file=None, mcp_autostart=True)
    calls = []

    def read_stderr():
        calls.append("read")
        raise AssertionError("Must not wait for EOF during startup failure")

    process = SimpleNamespace(
        pid=123,
        stderr=SimpleNamespace(read=read_stderr),
        poll=lambda: 1 if already_exited else None,
        terminate=lambda: calls.append("terminate"),
        wait=lambda timeout: calls.append(("wait", timeout)),
    )
    failure = RuntimeError("child exited") if already_exited else TimeoutError("not ready")

    def fail_readiness(host, port, child):
        raise failure

    monkeypatch.setattr(mcp_process, "_port_open", lambda host, port: False)
    monkeypatch.setattr(mcp_process.subprocess, "Popen", lambda *a, **kw: process)
    monkeypatch.setattr(mcp_process, "_wait_until_ready", fail_readiness)
    with pytest.raises(type(failure)) as caught:
        mcp_process.start_managed_mcp(settings)
    assert caught.value is failure
    assert calls == ([] if already_exited else ["terminate", ("wait", 8.0)])
