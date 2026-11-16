"""由 LinkLens API 进程托管的 MCP 子进程生命周期。"""

from __future__ import annotations

import logging
import socket
import subprocess
import sys
import time
from dataclasses import dataclass

from app.applications.linklens.infra.apk_config import PROJECT_ROOT, APKSettings


_LOGGER = logging.getLogger(__name__)
_READY_TIMEOUT_SECONDS = 15.0
_READY_POLL_INTERVAL_SECONDS = 0.1
_STOP_TIMEOUT_SECONDS = 8.0


@dataclass
class ManagedMcpProcess:
    """跟踪本进程拉起的 MCP 子进程；未拉起时 process 为 None。"""

    process: subprocess.Popen[str] | None
    host: str
    port: int

    def stop(self) -> None:
        process = self.process
        self.process = None
        if process is None or process.poll() is not None:
            return

        _LOGGER.info(
            "正在停止 MCP 子进程: pid=%s host=%s port=%s",
            process.pid,
            self.host,
            self.port,
        )
        process.terminate()
        try:
            process.wait(timeout=_STOP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            _LOGGER.warning(
                "MCP 子进程未及时退出，强制结束: pid=%s",
                process.pid,
            )
            process.kill()
            process.wait(timeout=_STOP_TIMEOUT_SECONDS)


def start_managed_mcp(
    settings: APKSettings | None = None,
) -> ManagedMcpProcess | None:
    """按配置启动 MCP；端口已被占用或未开启 autostart 时返回 None。"""

    config = settings if settings is not None else APKSettings()
    if not config.mcp_autostart:
        _LOGGER.info("已跳过 MCP 子进程自动启动（mcp_autostart=false）")
        return None

    host = config.mcp_host
    port = config.mcp_port

    if _port_open(host, port):
        _LOGGER.warning(
            "MCP 端口已被占用，跳过自动启动: %s:%s",
            host,
            port,
        )
        return None

    command = [sys.executable, "-m", "app.applications.linklens.tools.mcp_server"]
    _LOGGER.info(
        "正在启动 MCP 子进程: %s（cwd=%s）",
        " ".join(command),
        PROJECT_ROOT,
    )
    process = subprocess.Popen(
        command,
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.DEVNULL,
        # 继承父进程 stderr，保留诊断日志，避免无人消费的 PIPE 写满后阻塞。
        stderr=None,
        text=True,
    )

    managed = ManagedMcpProcess(process=process, host=host, port=port)
    try:
        _wait_until_ready(host, port, process)
    except Exception:
        managed.stop()
        raise

    _LOGGER.info(
        "MCP 子进程已就绪: pid=%s url=http://%s:%s/mcp",
        process.pid,
        host,
        port,
    )
    return managed


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def _wait_until_ready(
    host: str,
    port: int,
    process: subprocess.Popen[str],
) -> None:
    deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                "MCP 子进程在就绪前已退出: "
                f"returncode={process.returncode}"
            )
        if _port_open(host, port):
            return
        time.sleep(_READY_POLL_INTERVAL_SECONDS)

    raise TimeoutError(
        f"等待 MCP 就绪超时（{host}:{port}，"
        f"{_READY_TIMEOUT_SECONDS:g}s）"
    )
