from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[4]

DEFAULT_CODEX_HOME = PROJECT_ROOT / ".codex-home"
DEFAULT_DATABASE_PATH = PROJECT_ROOT / ".linklens-data" / "linklens.db"
DEFAULT_CODEX_BASE_URL = "https://sw-aimodel.transsion-os.com/v1"
DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

# Codex 自定义 provider 从该环境变量读 Bearer Token（与 Settings 字段对应）。
CODEX_API_KEY_ENV = "LINKLENS_CODEX_API_KEY"


class Settings(BaseSettings):
    """LinkLens 全局配置。所有可变参数从环境变量 / .env 读取，代码里禁止硬编码密钥。"""


    codex_model: str = "openai/gpt-5.6-luna"

    title_model: str = "openai/gpt-5.6-luna"
    # 覆盖 Codex CLI 默认 User-Agent，作为 LinkLens 服务端客户端标识。
    codex_user_agent: str = "LinkLens/0.1"
    codex_reasoning_effort: Literal["low", "medium", "high"] = "high"
    codex_reasoning_summary: Literal[
        "auto", "concise", "detailed", "none"
    ] = "detailed"
    codex_cwd: Path = PROJECT_ROOT
    jadx_executable: Path | None = None
    # 公司网关 Bearer Token，必填。
    codex_api_key: str
    # 公司网关根 URL。填到 /v1 即可，不要带 /chat/completions 或 /responses 后缀。
    codex_base_url: str = DEFAULT_CODEX_BASE_URL
    # 可选的本地兼容入口；上游地址仍由 codex_base_url 指定。
    codex_proxy_base_url: str | None = None
    # 自定义 provider id，不能是 openai / ollama / lmstudio。
    codex_model_provider: str = "transsion"
    # 隔离本机 ~/.codex 里的 ChatGPT 登录，避免请求被劫持到 OpenAI。
    codex_home: Path = DEFAULT_CODEX_HOME
    # LinkLens 用户、登录 Session 和会话归属信息的本地数据库。
    database_path: Path = DEFAULT_DATABASE_PATH
    sso_base_url: str = "https://mi-sso-api.transsion.com"
    sso_client_id: str = ""
    sso_client_secret: SecretStr = SecretStr("")
    sso_redirect_uri: str = "https://linklens.transsion.com/"
    # 默认以工号映射 SSO 身份；首次上线前与 SSO 方确认，不要上线后随意切换。
    sso_subject_field: str = "employeeNo"
    session_days: int = Field(default=30, ge=1)
    auth_cookie_secure: bool = True
    # 开发环境跨域访问需要明确列出 Origin；生产建议前后端同源。
    cors_origins: list[str] = DEFAULT_CORS_ORIGINS

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="LINKLENS_",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        """支持 LINKLENS_CORS_ORIGINS=http://a,http://b 形式。"""

        if value is None or value == "":
            return list(DEFAULT_CORS_ORIGINS)
        if isinstance(value, str):
            origins = [item.strip() for item in value.split(",") if item.strip()]
            return origins or list(DEFAULT_CORS_ORIGINS)
        if isinstance(value, (list, tuple)):
            origins = [str(item).strip() for item in value if str(item).strip()]
            return origins or list(DEFAULT_CORS_ORIGINS)
        raise TypeError("cors_origins 必须是逗号分隔字符串或列表")

    @field_validator("codex_user_agent")
    @classmethod
    def validate_codex_user_agent(cls, value: str) -> str:
        """拒绝空 User-Agent 和可能形成 Header 注入的换行符。"""

        normalized = value.strip()
        if not normalized:
            raise ValueError("codex_user_agent 不能为空")
        if "\r" in normalized or "\n" in normalized:
            raise ValueError("codex_user_agent 不能包含换行符")
        return normalized


settings = Settings()
