from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class ExecutionContext(BaseModel):
    """一次 Codex 执行使用的运行环境。

    目录差异只用于状态和工作空间划分，不代表安全隔离。
    """

    model_config = ConfigDict(frozen=True)

    run_id: str = Field(min_length=1)
    workspace_dir: Path
    codex_home: Path


class MCPServerConfig(BaseModel):
    """一个由应用程序组装的 MCP 服务配置。"""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_-]+$")
    url: str = Field(min_length=1)
    tool_timeout_sec: float = Field(gt=0)
    required: bool = False


class ToolProfile(BaseModel):
    """本次 Codex 执行允许使用的工具集合。"""

    model_config = ConfigDict(frozen=True)

    mcp_servers: tuple[MCPServerConfig, ...] = ()


class CodexExecutionResult(BaseModel):
    """ Codex 执行结果 """

    model_config = ConfigDict(frozen=True)

    final_response: str
    thread_id: str = Field(min_length=1)
    turn_id: str = Field(min_length=1)
