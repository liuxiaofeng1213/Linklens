from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.applications.linklens.agents.tool_profile import build_linklens_tool_profile
from app.applications.linklens.api.router import api_router
from app.applications.linklens.api.routes.codex_proxy import router as codex_proxy_router
from app.applications.linklens.infra.apk_config import APKSettings
from app.applications.linklens.infra.config import settings
from app.applications.linklens.infra.database import Database
from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.services.auth_service import AuthService
from app.applications.linklens.services.capability_service import CapabilityService
from app.applications.linklens.services.chat_service import ChatService
from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.services.bitable_result_service import BitableResultService
from app.applications.linklens.services.conversation_service import ConversationService
from app.applications.linklens.services.title_service import ConversationTitleService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """初始化 LinkLens 的进程级共享资源；MCP 服务独立启动。"""

    database = Database(settings.database_path)

    auth_service = AuthService(database, session_ttl=timedelta(days=settings.session_days))
    conversation_service = ConversationService(database)
    feishu_settings = FeishuSettings()
    research_settings = ResearchTaskSettings()
    deeplink_service = BitableResultService("deeplink", feishu_settings, research_settings)
    competitor_intel_service = BitableResultService("competitor", feishu_settings, research_settings)
    capability_service = CapabilityService(feishu_settings)
    title_service = ConversationTitleService()
    apk_settings = APKSettings()
    chat_service = ChatService(
        conversation_service,
        tool_profile=build_linklens_tool_profile(apk_settings),
        title_service=title_service,
    )

    app.state.database = database
    app.state.auth_service = auth_service
    app.state.conversation_service = conversation_service
    app.state.deeplink_service = deeplink_service
    app.state.competitor_intel_service = competitor_intel_service
    app.state.capability_service = capability_service
    app.state.chat_service = chat_service

    try:
        yield
    finally:
        database.dispose()


app = FastAPI(
    title="LinkLens API",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type", "X-LinkLens-Request"],
)
app.include_router(api_router)
app.include_router(codex_proxy_router)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """供本地启动和部署探活使用。"""

    return {"status": "ok"}
