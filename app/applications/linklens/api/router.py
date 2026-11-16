from fastapi import APIRouter

from app.applications.linklens.api.routes.auth import router as auth_router
from app.applications.linklens.api.routes.capabilities import router as capabilities_router
from app.applications.linklens.api.routes.conversations import router as conversations_router
from app.applications.linklens.api.routes.competitor_intel import router as competitor_intel_router
from app.applications.linklens.api.routes.deeplinks import router as deeplinks_router


api_router = APIRouter(prefix="/api")
api_router.include_router(auth_router)
api_router.include_router(capabilities_router)
api_router.include_router(conversations_router)
api_router.include_router(deeplinks_router)
api_router.include_router(competitor_intel_router)
