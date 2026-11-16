from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from app.applications.linklens.infra.database import Database
from app.applications.linklens.models import Deeplink
from app.applications.linklens.schemas.deeplink import (
    SOURCE_TYPE_RANK,
    DeeplinkAppFacet,
    DeeplinkAppsResponse,
    DeeplinkArtifact,
    DeeplinkEntry,
    DeeplinkListResponse,
    DeeplinkResponse,
)
from app.applications.linklens.schemas.deeplink_infer import should_replace_destination


_MAX_PAGE_SIZE = 200
_DEFAULT_PAGE_SIZE = 50


class DeeplinkService:
    """维护按包名归集的全局 Deeplink 库。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    def upsert_many(
        self,
        *,
        artifact: DeeplinkArtifact,
        owner_user_id: str | None = None,
        conversation_id: str | None = None,
    ) -> int:
        """把一次采集产物合并进库；返回新增或更新的条目数。"""

        if not artifact.entries:
            return 0

        changed = 0
        with self.database.session() as session:
            for entry in artifact.entries:
                host = entry.host.strip()
                path_pattern = entry.path_pattern.strip()
                scheme = entry.scheme.strip()
                if not scheme:
                    continue

                existing = session.scalar(
                    select(Deeplink).where(
                        Deeplink.package_name == artifact.package_name,
                        Deeplink.scheme == scheme,
                        Deeplink.host == host,
                        Deeplink.path_pattern == path_pattern,
                    )
                )

                if existing is None:
                    session.add(
                        _new_deeplink(
                            artifact=artifact,
                            entry=entry,
                            scheme=scheme,
                            host=host,
                            path_pattern=path_pattern,
                            owner_user_id=owner_user_id,
                            conversation_id=conversation_id,
                        )
                    )
                    # 同批产物可能含重复 URI；flush 后后续条目才能命中 existing 并合并，
                    # 否则会在 commit 时触发 UNIQUE 约束，整批回滚。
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
        scheme: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = _DEFAULT_PAGE_SIZE,
    ) -> DeeplinkListResponse:
        """按条件分页返回 Deeplink，默认按最近更新排序。"""

        page = max(page, 1)
        page_size = min(max(page_size, 1), _MAX_PAGE_SIZE)

        conditions = []
        if package_name:
            conditions.append(Deeplink.package_name == package_name.strip())
        if scheme:
            conditions.append(Deeplink.scheme == scheme.strip())
        if keyword:
            like = f"%{keyword.strip()}%"
            conditions.append(
                or_(
                    Deeplink.package_name.ilike(like),
                    Deeplink.app_label.ilike(like),
                    Deeplink.scheme.ilike(like),
                    Deeplink.host.ilike(like),
                    Deeplink.path_pattern.ilike(like),
                    Deeplink.component.ilike(like),
                    Deeplink.target_action.ilike(like),
                    Deeplink.inferred_destination.ilike(like),
                )
            )

        with self.database.session() as session:
            total = session.scalar(
                select(func.count())
                .select_from(Deeplink)
                .where(*conditions)
            ) or 0

            rows = session.scalars(
                select(Deeplink)
                .where(*conditions)
                .order_by(Deeplink.updated_at.desc(), Deeplink.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()

            items = [
                DeeplinkResponse.model_validate(row) for row in rows
            ]

        return DeeplinkListResponse(
            total=total,
            page=page,
            page_size=page_size,
            items=items,
        )

    def list_apps(self) -> DeeplinkAppsResponse:
        """按 App（包名）聚合统计，供筛选器与概览使用。"""

        with self.database.session() as session:
            rows = session.execute(
                select(
                    Deeplink.package_name,
                    func.max(Deeplink.app_label),
                    func.count(),
                )
                .group_by(Deeplink.package_name)
                .order_by(func.count().desc(), Deeplink.package_name)
            ).all()

        apps = [
            DeeplinkAppFacet(
                package_name=package_name,
                app_label=app_label,
                deeplink_count=count,
            )
            for package_name, app_label, count in rows
        ]
        return DeeplinkAppsResponse(
            total_deeplinks=sum(app.deeplink_count for app in apps),
            total_apps=len(apps),
            apps=apps,
        )


def _new_deeplink(
    *,
    artifact: DeeplinkArtifact,
    entry: DeeplinkEntry,
    scheme: str,
    host: str,
    path_pattern: str,
    owner_user_id: str | None,
    conversation_id: str | None,
) -> Deeplink:
    return Deeplink(
        package_name=artifact.package_name,
        app_label=artifact.app_label,
        scheme=scheme,
        host=host,
        path_pattern=path_pattern,
        component=entry.component,
        exported=entry.exported,
        enabled=entry.enabled,
        permission=entry.permission,
        intent_conditions=entry.intent_conditions,
        params=[param.model_dump() for param in entry.params] or None,
        target_action=entry.target_action,
        inferred_destination=entry.inferred_destination,
        note=entry.note,
        source_type=entry.source_type,
        confidence=entry.confidence,
        analysis_depth=entry.analysis_depth,
        first_seen_owner_user_id=owner_user_id,
        first_seen_conversation_id=conversation_id,
    )


def _merge_into(
    existing: Deeplink,
    *,
    artifact: DeeplinkArtifact,
    entry: DeeplinkEntry,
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

    # expanded 优先于 discovered / 空。
    if entry.analysis_depth == "expanded" and existing.analysis_depth != "expanded":
        existing.analysis_depth = "expanded"
        changed = True
    elif existing.analysis_depth is None and entry.analysis_depth is not None:
        existing.analysis_depth = entry.analysis_depth
        changed = True

    # 非空标量字段填补 / 覆盖为更新值。
    # inferred_destination 单独处理：不要用规则兜底盖掉 AI 写的中文含义。
    scalar_updates = {
        "app_label": artifact.app_label,
        "component": entry.component,
        "exported": entry.exported,
        "enabled": entry.enabled,
        "permission": entry.permission,
        "intent_conditions": entry.intent_conditions,
        "target_action": entry.target_action,
        "note": entry.note,
    }
    for field, value in scalar_updates.items():
        if value is None:
            continue
        if getattr(existing, field) != value:
            setattr(existing, field, value)
            changed = True

    if should_replace_destination(
        existing=existing.inferred_destination,
        incoming=entry.inferred_destination,
        path_pattern=existing.path_pattern,
        host=existing.host,
        component=entry.component or existing.component,
    ):
        existing.inferred_destination = entry.inferred_destination
        changed = True

    # 参数按名字并集合并，新结果补齐缺失字段。
    merged_params = _merge_params(
        existing.params or [],
        [param.model_dump() for param in entry.params],
    )
    if merged_params != (existing.params or []):
        existing.params = merged_params or None
        changed = True

    return changed


def _merge_params(
    existing: list[dict],
    incoming: list[dict],
) -> list[dict]:
    """按参数名合并两份参数列表，保留既有顺序，补齐缺失字段。"""

    ordered: list[str] = []
    by_name: dict[str, dict] = {}

    for param in existing:
        name = param.get("name")
        if not name:
            continue
        if name not in by_name:
            ordered.append(name)
            by_name[name] = dict(param)

    for param in incoming:
        name = param.get("name")
        if not name:
            continue
        if name not in by_name:
            ordered.append(name)
            by_name[name] = dict(param)
            continue
        current = by_name[name]
        for key, value in param.items():
            if value in (None, ""):
                continue
            if current.get(key) in (None, ""):
                current[key] = value

    return [by_name[name] for name in ordered]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
