from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.applications.linklens.api.dependencies import get_competitor_intel_service, get_current_user
from app.applications.linklens.models import User
from app.applications.linklens.schemas.competitor_intel import (
    CompetitorIntelAppsResponse,
    CompetitorIntelListResponse,
)
from app.applications.linklens.services.bitable_result_service import BitableResultService
from app.applications.linklens.api.bitable_errors import result_read_errors


router = APIRouter(prefix="/competitor-intel", tags=["competitor-intel"])


@router.get("", response_model=CompetitorIntelListResponse)
async def list_competitor_intel(
    current_user: Annotated[User, Depends(get_current_user)],
    competitor_intel_service: Annotated[
        BitableResultService,
        Depends(get_competitor_intel_service),
    ],
    package: Annotated[str | None, Query(max_length=255)] = None,
    vendor: Annotated[str | None, Query(max_length=255)] = None,
    capability: Annotated[str | None, Query(max_length=255)] = None,
    keyword: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    refresh: bool = False,
) -> CompetitorIntelListResponse:
    """按 App / 友商 / 能力 / 关键词分页返回已收集的友商情报。"""

    with result_read_errors():
        return await competitor_intel_service.list(
            refresh=refresh,
            package_name=package,
            vendor=vendor,
            capability=capability,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )


@router.get("/apps", response_model=CompetitorIntelAppsResponse)
async def list_competitor_intel_apps(
    current_user: Annotated[User, Depends(get_current_user)],
    competitor_intel_service: Annotated[
        BitableResultService,
        Depends(get_competitor_intel_service),
    ],
    refresh: bool = False,
) -> CompetitorIntelAppsResponse:
    """返回友商情报库的 App 维度汇总，供筛选器与概览统计使用。"""

    with result_read_errors():
        return await competitor_intel_service.list_apps(refresh=refresh)
