"""飞书文档工具配置，独立于模型与 APK 配置加载。"""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.applications.linklens.infra.apk_config import PROJECT_ROOT


class FeishuSettings(BaseSettings):
    """从环境变量和项目 .env 读取飞书应用配置。

    调用方在启动时实例化本类；导入本模块不会发起网络请求。
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="LINKLENS_FEISHU_",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_id: str = ""
    app_secret: str = Field(default="", repr=False)
    # 国内飞书默认 open.feishu.cn；国际版可改为 open.larksuite.com。
    base_url: str = "https://open.feishu.cn"
    # 合作情报报告固定创建在该 Wiki 节点下；部署时可覆盖此配置。
    cooperation_report_parent_node_token: str = "XHeLwH5zpiI26rkOS0bc1RJKnSe"
    # 能力货架数据来源；部署时可以通过环境变量覆盖。
    capability_wiki_url: str = (
        "https://transsioner.feishu.cn/wiki/EM1MwHDPMiHB98kSSN3c660JnZb"
    )
    capability_table_id: str = "tblQX76mL5zTAOnx"
    capability_cache_ttl_seconds: int = Field(default=60, ge=0)
    result_cache_ttl_seconds: int = Field(default=10, ge=0)
    # 单次返回给 Agent 的正文上限，避免撑爆上下文。
    max_content_chars: int = Field(default=80_000, gt=0)
    request_timeout: float = Field(default=30.0, gt=0, allow_inf_nan=False)

    @field_validator("base_url")
    @classmethod
    def normalize_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith("https://"):
            raise ValueError("base_url 必须是 https:// 开头的地址")
        return cleaned

    @property
    def is_configured(self) -> bool:
        return bool(self.app_id.strip() and self.app_secret.strip())
