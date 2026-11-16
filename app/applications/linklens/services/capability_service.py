"""从飞书能力索引表读取货架内容，并在当前服务进程中短时缓存。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient, FeishuClientError
from app.applications.linklens.schemas.capability import CapabilityListResponse, CapabilityResponse
from app.applications.linklens.schemas.feishu import FeishuErrorCode


class CapabilityService:
    def __init__(
        self, settings: FeishuSettings, *, client: FeishuClient | None = None
    ) -> None:
        self.settings = settings
        self._client = client
        self._cached: CapabilityListResponse | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def list_capabilities(
        self, *, refresh: bool = False
    ) -> CapabilityListResponse:
        cached = self._cached
        if not refresh and cached is not None and monotonic() < self._expires_at:
            return cached.model_copy(deep=True)

        async with self._lock:
            # 并发刷新合并到等待期间完成的同一次读取。
            if self._cached is not None and (
                (refresh and self._cached is not cached)
                or (not refresh and monotonic() < self._expires_at)
            ):
                return self._cached.model_copy(deep=True)
            if self._client is None:
                if not self.settings.is_configured:
                    raise FeishuClientError(
                        FeishuErrorCode.NOT_CONFIGURED, "飞书应用未配置"
                    )
                self._client = FeishuClient(self.settings)

            records = await self._client.list_bitable_records(
                self.settings.capability_wiki_url,
                table_id=self.settings.capability_table_id,
            )
            items = []
            for record in records:
                item = _to_capability(record)
                if item is not None:
                    items.append(item)
            result = CapabilityListResponse(
                items=items,
                total=len(items),
                source_url=self.settings.capability_wiki_url,
                synced_at=datetime.now(timezone.utc),
            )
            self._cached = result
            self._expires_at = monotonic() + self.settings.capability_cache_ttl_seconds
            return result.model_copy(deep=True)


def _text(value: Any) -> str:
    """保留文本和提及的显示文字，不把人员或富文本对象直接字符串化。"""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "".join(
            part["text"]
            for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ).strip()
    return ""


def _document_url(value: Any) -> str | None:
    candidates = [value] if isinstance(value, str) else []
    if isinstance(value, list):
        candidates = [
            part.get("link") or part.get("url") or part.get("text")
            for part in value
            if isinstance(part, dict)
        ]
    elif isinstance(value, dict):
        candidates = [value.get("link") or value.get("url")]
    for candidate in candidates:
        if not isinstance(candidate, str):
            continue
        cleaned = candidate.strip()
        try:
            parsed = urlsplit(cleaned)
            if parsed.scheme in {"https", "http"} and parsed.hostname:
                return cleaned
        except ValueError:
            continue
    return None


def _to_capability(record: dict[str, Any]) -> CapabilityResponse | None:
    fields = record.get("fields") or {}
    name = _text(fields.get("能力名称"))
    if not name:
        return None
    record_id = record.get("record_id")
    if not record_id:
        raise FeishuClientError(
            FeishuErrorCode.SERVICE_UNAVAILABLE, "飞书能力记录缺少 record_id"
        )
    owners = []
    people = fields.get("领域负责人")
    if isinstance(people, list):
        for person in people:
            if isinstance(person, dict):
                owner = _text(person.get("name"))
                if owner and owner not in owners:
                    owners.append(owner)
    updated_at = None
    timestamp = record.get("last_modified_time")
    if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
        try:
            updated_at = datetime.fromtimestamp(timestamp / 1000, timezone.utc)
        except (ValueError, OverflowError, OSError):
            pass
    return CapabilityResponse(
        id=str(record_id),
        name=name,
        alias=_text(fields.get("别名")),
        description=_text(fields.get("简要")),
        domain=_text(fields.get("领域")) or "未分类",
        status=_text(fields.get("状态")) or None,
        scenarios=_text(fields.get("适用场景")),
        opening_time=_text(fields.get("开放时间")) or None,
        owners=owners,
        document_url=_document_url(fields.get("文档链接")),
        updated_at=updated_at,
    )
