from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.applications.linklens.api.dependencies import get_current_user, get_deeplink_service
from app.applications.linklens.models import User
from app.applications.linklens.schemas.deeplink import (
    DeeplinkAppsResponse,
    DeeplinkListResponse,
)
from app.applications.linklens.services.bitable_result_service import BitableResultService
from app.applications.linklens.api.bitable_errors import result_read_errors


router = APIRouter(prefix="/deeplinks", tags=["deeplinks"])


@router.get("", response_model=DeeplinkListResponse)
async def list_deeplinks(
    current_user: Annotated[User, Depends(get_current_user)],
    deeplink_service: Annotated[
        BitableResultService,
        Depends(get_deeplink_service),
    ],
    package: Annotated[str | None, Query(max_length=255)] = None,
    scheme: Annotated[str | None, Query(max_length=255)] = None,
    keyword: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    refresh: bool = False,
) -> DeeplinkListResponse:
    """按 App / scheme / 关键词分页返回已收集的 Deeplink。"""

    with result_read_errors():
        return await deeplink_service.list(
            refresh=refresh,
            package_name=package,
            scheme=scheme,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )


@router.get("/apps", response_model=DeeplinkAppsResponse)
async def list_deeplink_apps(
    current_user: Annotated[User, Depends(get_current_user)],
    deeplink_service: Annotated[
        BitableResultService,
        Depends(get_deeplink_service),
    ],
    refresh: bool = False,
) -> DeeplinkAppsResponse:
    """返回 Deeplink 库的 App 维度汇总，供筛选器与概览统计使用。"""

    with result_read_errors():
        return await deeplink_service.list_apps(refresh=refresh)
