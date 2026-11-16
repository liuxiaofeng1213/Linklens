from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.schemas import MCPServerConfig, ToolProfile


def build_linklens_tool_profile(
    apk_settings: APKSettings | None = None,
) -> ToolProfile:
    """构造聊天和研究共用的 LinkLens MCP 工具配置。"""

    config = apk_settings if apk_settings is not None else APKSettings()

    return ToolProfile(
        mcp_servers=(
            MCPServerConfig(
                name="linklens",
                url=(
                    f"http://{config.mcp_host}:"
                    f"{config.mcp_port}/mcp"
                ),
                tool_timeout_sec=config.total_timeout + 60,
                required=True,
            ),
        ),
    )
