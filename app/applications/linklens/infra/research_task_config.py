"""按钮提交的研究任务配置，独立于聊天和飞书应用凭据。"""

from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.applications.linklens.infra.apk_config import PROJECT_ROOT


class ResearchTaskSettings(BaseSettings):
    """实例化时读取环境变量和 .env；不创建目录或访问外部服务。"""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="LINKLENS_RESEARCH_TASK_",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )
    
    # 任务表
    wiki_url: str = (
        "https://transsioner.feishu.cn/wiki/I3Jtw2PUQiGdurkrvJmcmPFEnkc"
    )
    
    # 飞书多维表格的id，在对应链接上能看到id名
    task_table_id: str = Field(
        default="tblr5CHhxsxa42b9", pattern=r"^tbl[A-Za-z0-9_-]+$"
    )
    deeplink_table_id: str = Field(
        default="tblNx2v5iU6cmgoz", pattern=r"^tbl[A-Za-z0-9_-]+$"
    )
    competitor_intel_table_id: str = Field(
        default="tblyw4l4aJlGIBeq", pattern=r"^tbl[A-Za-z0-9_-]+$"
    )

    # 内网按钮接收：官方 SDK 长连接；默认关闭，完成飞书配置后启用。
    event_intake_enabled: bool = False
    submission_field: str = Field(default="提交状态", min_length=1)
    intake_interval_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    reconcile_interval_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # 任务目录
    workspace_root: Path = PROJECT_ROOT / "workspace" / "research-tasks"

    # 只检查本地已提交队列，不扫描飞书表自动发起任务。
    poll_interval_seconds: float = Field(
        default=2.0, gt=0, allow_inf_nan=False
    )
    heartbeat_interval_seconds: float = Field(
        default=10.0, gt=0, allow_inf_nan=False
    )
    # 领取有效期通过心跳续期，不是分析任务的执行时限。
    lease_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # 首次写回之外的额外重试次数。
    writeback_retries: int = Field(default=2, ge=0)
    writeback_retry_delay_seconds: float = Field(
        default=5.0, ge=0, allow_inf_nan=False
    )

    @field_validator("wiki_url")
    @classmethod
    def validate_wiki_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        cleaned = value.strip()
        parsed = urlsplit(cleaned)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("任务来源必须是完整 HTTPS 地址")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("任务来源地址不能包含凭据")
        return cleaned

    @field_validator("workspace_root")
    @classmethod
    def resolve_workspace_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            if value.drive or value.root:
                raise ValueError("任务目录必须是完整绝对路径或普通相对路径")
            value = PROJECT_ROOT / value
        return value.resolve()

    @model_validator(mode="after")
    def validate_lease(self) -> "ResearchTaskSettings":
        if self.lease_seconds <= self.heartbeat_interval_seconds:
            raise ValueError("领取有效期必须大于心跳间隔")
        return self
