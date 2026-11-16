from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from app.applications.linklens.infra.database import Database
from app.applications.linklens.models import CompetitorIntel
from app.applications.linklens.schemas.competitor_intel import (
    SOURCE_TYPE_RANK,
    CompetitorIntelAppFacet,
    CompetitorIntelAppsResponse,
    CompetitorIntelArtifact,
    CompetitorIntelEntry,
    CompetitorIntelListResponse,
    CompetitorIntelResponse,
)


_MAX_PAGE_SIZE = 200
_DEFAULT_PAGE_SIZE = 50


class CompetitorIntelService:
    """维护按包名归集的全局友商/OEM 合作情报库。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    def upsert_many(
        self,
        *,
        artifact: CompetitorIntelArtifact,
        owner_user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> int:
        """把一次采集产物合并进库；返回新增或更新的条目数。"""

        if not artifact.entries:
            return 0

        changed = 0
        with self.database.session() as session:
            for entry in artifact.entries:
                vendor = entry.vendor.strip()
                capability = entry.capability.strip()
                # vendor 与 capability 全空的记录不足以定位一条合作，跳过。
                if not vendor and not capability:
                    continue

                existing = session.scalar(
                    select(CompetitorIntel).where(
                        CompetitorIntel.package_name == artifact.package_name,
                        CompetitorIntel.vendor == vendor,
                        CompetitorIntel.capability == capability,
                    )
                )

                if existing is None:
                    session.add(
                        _new_intel(
                            artifact=artifact,
                            entry=entry,
                            vendor=vendor,
                            capability=capability,
                            owner_user_id=owner_user_id,
                            conversation_id=conversation_id,
                        )
                    )
                    session.flush()
                    changed += 1
                    continue

                if _merge_into(existing, artifact=artifact, entry=entry):
                    existing.updated_at = _utc_now()
                    changed += 1

        return changed

    def list(
        self,
        *,
        package_name: str | None = None,
        vendor: str | None = None,
        capability: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = _DEFAULT_PAGE_SIZE,
    ) -> CompetitorIntelListResponse:
        """按条件分页返回友商情报，默认按最近更新排序。"""

        page = max(page, 1)
        page_size = min(max(page_size, 1), _MAX_PAGE_SIZE)

        conditions = []
        if package_name:
            conditions.append(CompetitorIntel.package_name == package_name.strip())
        if vendor:
            conditions.append(CompetitorIntel.vendor == vendor.strip())
        if capability:
            conditions.append(CompetitorIntel.capability == capability.strip())
        if keyword:
            like = f"%{keyword.strip()}%"
            conditions.append(
                or_(
                    CompetitorIntel.package_name.ilike(like),
                    CompetitorIntel.app_label.ilike(like),
                    CompetitorIntel.vendor.ilike(like),
                    CompetitorIntel.capability.ilike(like),
                    CompetitorIntel.description.ilike(like),
                    CompetitorIntel.note.ilike(like),
                )
            )

        with self.database.session() as session:
            total = session.scalar(
                select(func.count())
                .select_from(CompetitorIntel)
                .where(*conditions)
            ) or 0

            rows = session.scalars(
                select(CompetitorIntel)
                .where(*conditions)
                .order_by(CompetitorIntel.updated_at.desc(), CompetitorIntel.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()

            items = [
                CompetitorIntelResponse.model_validate(row) for row in rows
            ]

        return CompetitorIntelListResponse(
            total=total,
            page=page,
            page_size=page_size,
            items=items,
        )

    def list_apps(self) -> CompetitorIntelAppsResponse:
        """按 App（包名）聚合统计，供筛选器与概览使用。"""

        with self.database.session() as session:
            rows = session.execute(
                select(
                    CompetitorIntel.package_name,
                    func.max(CompetitorIntel.app_label),
                    func.count(),
                )
                .group_by(CompetitorIntel.package_name)
                .order_by(func.count().desc(), CompetitorIntel.package_name)
            ).all()

            total_vendors = session.scalar(
                select(func.count(func.distinct(CompetitorIntel.vendor))).where(
                    CompetitorIntel.vendor != ""
                )
            ) or 0

        apps = [
            CompetitorIntelAppFacet(
                package_name=package_name,
                app_label=app_label,
                intel_count=count,
            )
            for package_name, app_label, count in rows
        ]
        return CompetitorIntelAppsResponse(
            total_intel=sum(app.intel_count for app in apps),
            total_apps=len(apps),
            total_vendors=total_vendors,
            apps=apps,
        )


def _new_intel(
    *,
    artifact: CompetitorIntelArtifact,
    entry: CompetitorIntelEntry,
    vendor: str,
    capability: str,
    owner_user_id: str | None,
    conversation_id: str | None,
) -> CompetitorIntel:
    return CompetitorIntel(
        package_name=artifact.package_name,
        app_label=artifact.app_label,
        vendor=vendor,
        capability=capability,
        description=entry.description,
        status=entry.status,
        source_type=entry.source_type,
        confidence=entry.confidence,
        source_url=entry.source_url,
        note=entry.note,
        first_seen_owner_user_id=owner_user_id,
        first_seen_conversation_id=conversation_id,
    )


def _merge_into(
    existing: CompetitorIntel,
    *,
    artifact: CompetitorIntelArtifact,
    entry: CompetitorIntelEntry,
) -> bool:
    """把新采集结果合并进已有条目；返回是否发生变化。"""

    changed = False

    # 证据强度就高合并。
    if SOURCE_TYPE_RANK.get(entry.source_type, 0) > SOURCE_TYPE_RANK.get(
        existing.source_type, 0
    ):
        existing.source_type = entry.source_type
        changed = True

    # confirmed 优先于 inferred / 空。
    if entry.confidence == "confirmed" and existing.confidence != "confirmed":
        existing.confidence = "confirmed"
        changed = True
    elif existing.confidence is None and entry.confidence is not None:
        existing.confidence = entry.confidence
        changed = True

    # 非空标量字段填补 / 覆盖为更新值。
    scalar_updates = {
        "app_label": artifact.app_label,
        "description": entry.description,
        "status": entry.status,
        "source_url": entry.source_url,
        "note": entry.note,
    }
    for field, value in scalar_updates.items():
        if value is None:
            continue
        if getattr(existing, field) != value:
            setattr(existing, field, value)
            changed = True

    return changed


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
