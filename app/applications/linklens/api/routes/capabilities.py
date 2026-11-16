import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.applications.linklens.api.dependencies import get_capability_service, get_current_user
from app.applications.linklens.integrations.feishu_client import FeishuClientError
from app.applications.linklens.models import User
from app.applications.linklens.schemas.capability import CapabilityListResponse
from app.applications.linklens.schemas.feishu import FeishuErrorCode
from app.applications.linklens.services.capability_service import CapabilityService


router = APIRouter(prefix="/capabilities", tags=["capabilities"])
_LOGGER = logging.getLogger(__name__)


@router.get("", response_model=CapabilityListResponse)
async def list_capabilities(
    current_user: Annotated[User, Depends(get_current_user)],
    capability_service: Annotated[CapabilityService, Depends(get_capability_service)],
    refresh: bool = False,
) -> CapabilityListResponse:
    """面向已登录用户展示统一共享的能力索引表。"""
    try:
        return await capability_service.list_capabilities(refresh=refresh)
    except FeishuClientError as exc:
        _LOGGER.warning("能力货架读取失败: code=%s", exc.code.value)
        messages = {
            FeishuErrorCode.NOT_CONFIGURED: "能力货架的飞书应用尚未配置",
            FeishuErrorCode.PERMISSION_DENIED: "飞书应用无法读取能力表，请检查应用及表格高级权限",
            FeishuErrorCode.NOT_FOUND: "未找到能力表，请检查数据来源配置",
            FeishuErrorCode.UNSUPPORTED_TYPE: "能力货架来源需要配置为飞书多维表格",
            FeishuErrorCode.INVALID_ARGUMENT: "能力货架数据来源配置无效",
            FeishuErrorCode.TIMEOUT: "读取飞书能力表超时，请稍后重试",
        }
        status_code = 504 if exc.code == FeishuErrorCode.TIMEOUT else 502
        if exc.code == FeishuErrorCode.NOT_CONFIGURED:
            status_code = 503
        raise HTTPException(
            status_code=status_code,
            detail=messages.get(exc.code, "读取飞书能力表失败，请稍后重试"),
        ) from exc
