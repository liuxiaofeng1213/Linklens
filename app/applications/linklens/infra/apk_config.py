"""APK 工具配置，独立于模型配置加载。"""

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[4]


class APKSettings(BaseSettings):
    """从环境变量和项目 .env 读取 APK 工具配置。

    调用方在启动时实例化本类；导入本模块不会加载配置或创建目录。
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="LINKLENS_APK_",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    archive_mcp_url: str = "http://10.150.97.21:8001/mcp"
    archive_git_url: str = "ssh://git@gitlab.transsion.com:29418/apk-repository/android-packages.git"
    workspace_root: Path = PROJECT_ROOT / "workspace" / "apks"

    max_concurrent: int = Field(default=3, gt=0)
    max_pending: int = Field(default=100, gt=0)
    # 总时限包括排队、请求、重试和文件校验，由下载管理层执行。
    total_timeout: float = Field(default=1800.0, gt=0, allow_inf_nan=False)
    # retries 表示首次请求之外的额外重试次数。
    retries: int = Field(default=2, ge=0)
    retry_delay: float = Field(default=1.0, ge=0, allow_inf_nan=False)
    max_size_bytes: int = Field(default=2 * 1024**3, gt=0)

    # 首版本地服务固定监听回环地址。
    mcp_host: Literal["127.0.0.1"] = "127.0.0.1"
    mcp_port: int = Field(default=8765, ge=1, le=65535)
    # MCP 默认独立启动；此开关仅供旧托管辅助函数使用，API 不再读取。
    mcp_autostart: bool = False

    @field_validator("workspace_root")
    @classmethod
    def resolve_workspace_root(cls, value: Path) -> Path:
        """相对路径统一以项目目录为起点，与启动目录无关。"""

        if not value.is_absolute():
            if value.drive or value.root:
                raise ValueError("缓存目录必须是完整绝对路径或普通相对路径")
            value = PROJECT_ROOT / value
        return value.resolve()
