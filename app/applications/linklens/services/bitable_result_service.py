"""查询飞书结果表；完整快照统一支撑列表、筛选和统计，不写本地业务库。"""

import asyncio
import json
from collections import Counter
from datetime import datetime, timezone
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import TypeAdapter, ValidationError

from app.applications.linklens.infra.feishu_config import FeishuSettings
from app.applications.linklens.infra.research_task_config import ResearchTaskSettings
from app.applications.linklens.integrations.feishu_client import FeishuClient, FeishuClientError
from app.applications.linklens.integrations.feishu_fields import field_text, field_url
from app.applications.linklens.schemas.bitable import TaskRecordLink
from app.applications.linklens.schemas.competitor_intel import (
    CompetitorIntelAppsResponse, CompetitorIntelListResponse, CompetitorIntelResponse,
)
from app.applications.linklens.schemas.deeplink import (
    DeeplinkAppsResponse, DeeplinkListResponse, DeeplinkParam, DeeplinkResponse,
)
from app.applications.linklens.schemas.feishu import FeishuErrorCode


_CONFIDENCE = {"已确认": "confirmed", "推测": "inferred"}
_DEPTH = {"已发现": "discovered", "已展开参数": "expanded"}
_DL_SOURCE = {"Manifest声明": "static_manifest", "代码线索": "static_code", "实机验证": "verified"}
_CI_SOURCE = {"公开资料": "public_info", "代码线索": "static_code", "已验证": "verified"}
_STATUS = {"传闻": "rumored", "合作中": "in_progress", "已接入": "integrated", "已上线": "launched", "已下线": "deprecated"}
_PARAMS = TypeAdapter(list[DeeplinkParam])


def _url(base, table_id, record_id=None):
    parts = urlsplit(base)
    query = dict(parse_qsl(parts.query))
    query["table"] = table_id
    query.pop("record", None)
    if record_id:
        query["record"] = record_id
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value / 1000, timezone.utc)
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _option(value, options):
    text = field_text(value)
    if not text:
        return None
    if text not in options:
        raise ValueError("未知的单选字段值")
    return options[text]


def _array(value):
    text = field_text(value)
    if not text:
        return None
    parsed = json.loads(text)
    if not isinstance(parsed, list) or any(not isinstance(x, dict) for x in parsed):
        raise ValueError("需要 JSON 对象数组")
    return parsed


def _task_links(value, config):
    links = {}

    def visit(part, label=None):
        if isinstance(part, str) and part.startswith("rec"):
            links[part] = TaskRecordLink(
                id=part, label=label, url=_url(config.wiki_url, config.task_table_id, part),
            )
        elif isinstance(part, list):
            for child in part:
                visit(child, label)
        elif isinstance(part, dict):
            for key in ("record_ids", "link_record_ids"):
                if key in part:
                    visit(part[key], part.get("text") or label)

    visit(value)
    return list(links.values())


def _common(record, table_id, config):
    fields = record["fields"]
    record_id = record["record_id"]
    if not record_id:
        raise ValueError("记录缺少 ID")
    return dict(
        id=record_id,
        app_label=field_text(fields.get("APP名")) or None,
        package_name=field_text(fields.get("包名")),
        note=field_text(fields.get("备注")) or None,
        confidence=_option(fields.get("结论可信性"), _CONFIDENCE),
        first_seen_conversation_id=None,
        created_at=_timestamp(record.get("created_time")),
        updated_at=_timestamp(record.get("last_modified_time")),
        record_url=_url(config.wiki_url, table_id, record_id),
        task_records=_task_links(fields.get("所属任务"), config),
    )


def _deeplink(record, config):
    fields = record["fields"]
    data = _common(record, config.deeplink_table_id, config)
    data["uri"] = field_text(fields.get("deeplink")) or None
    for key, name in {
        "scheme": "Scheme", "host": "Host", "path_pattern": "Path匹配规则",
    }.items():
        data[key] = field_text(fields.get(name))
    for key, name in {
        "component": "对应组件", "permission": "所需权限",
        "target_action": "目标动作", "inferred_destination": "推测跳转页面",
    }.items():
        data[key] = field_text(fields.get(name)) or None
    for key, name in {"exported": "是否导出", "enabled": "是否启用"}.items():
        data[key] = _option(fields.get(name), {"是": True, "否": False, "未知": None})
    params = _array(fields.get("参数明细"))
    data.update(
        params=None if params is None else [p.model_dump() for p in _PARAMS.validate_python(params)],
        intent_conditions=_array(fields.get("Intent匹配条件")),
        source_type=_option(fields.get("证据类型"), _DL_SOURCE),
        analysis_depth=_option(fields.get("分析深度"), _DEPTH),
    )
    return DeeplinkResponse(**data)


def _competitor(record, config):
    fields = record["fields"]
    data = _common(record, config.competitor_intel_table_id, config)
    return CompetitorIntelResponse(
        **data,
        vendor=field_text(fields.get("友商/OEM")),
        capability=field_text(fields.get("合作能力")),
        description=field_text(fields.get("合作内容")) or None,
        status=_option(fields.get("合作状态"), _STATUS),
        source_type=_option(fields.get("证据类型"), _CI_SOURCE),
        source_url=field_url(fields.get("来源链接")),
    )


class BitableResultService:
    """一个实例对应一张结果表，缓存仅含成功读取并转换的完整快照。"""

    def __init__(self, kind, settings: FeishuSettings, config: ResearchTaskSettings, *, client=None):
        if kind not in {"deeplink", "competitor"}:
            raise ValueError("不支持的结果表类型")
        self.kind, self.settings, self.config = kind, settings, config
        self.table_id = config.deeplink_table_id if kind == "deeplink" else config.competitor_intel_table_id
        self.source_url = _url(config.wiki_url, self.table_id)
        self._client = client
        self._snapshot = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def _read(self, refresh=False):
        previous = self._snapshot
        if not refresh and previous is not None and monotonic() < self._expires_at:
            return previous
        async with self._lock:
            if self._snapshot is not None and (
                (refresh and self._snapshot is not previous)
                or (not refresh and monotonic() < self._expires_at)
            ):
                return self._snapshot
            if self._client is None:
                if not self.settings.is_configured:
                    raise FeishuClientError(FeishuErrorCode.NOT_CONFIGURED, "飞书应用尚未配置")
                self._client = FeishuClient(self.settings)
            self._expires_at = 0  # 刷新失败后，下次请求仍重试，不把旧快照标为成功。
            records = await self._client.list_bitable_records(self.config.wiki_url, table_id=self.table_id)
            convert = _deeplink if self.kind == "deeplink" else _competitor
            items = []
            for record in records:
                # 只跳过整行空白，不按业务键去重，不丢弃人工填写的未完成记录。
                if not any(record.get("fields", {}).values()):
                    continue
                try:
                    items.append(convert(record, self.config))
                except (ValueError, TypeError, KeyError, ValidationError) as exc:
                    self._expires_at = 0
                    raise FeishuClientError(
                        FeishuErrorCode.INVALID_ARGUMENT,
                        f"结果表记录 {record.get('record_id', '未知')} 字段格式有误，请检查 JSON 和单选值",
                    ) from exc
            items.sort(key=lambda item: (item.updated_at.timestamp() if item.updated_at else 0, item.id), reverse=True)
            self._snapshot = (items, datetime.now(timezone.utc))
            self._expires_at = monotonic() + self.settings.result_cache_ttl_seconds
            return self._snapshot

    def _overview(self, items, synced_at):
        counts = Counter(item.package_name for item in items)
        labels = {item.package_name: item.app_label for item in reversed(items) if item.app_label}
        count_field = "deeplink_count" if self.kind == "deeplink" else "intel_count"
        apps = [dict(package_name=pkg, app_label=labels.get(pkg), **{count_field: count})
                for pkg, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]
        common = dict(apps=apps, total_apps=len(apps), source_url=self.source_url, synced_at=synced_at)
        if self.kind == "deeplink":
            return DeeplinkAppsResponse(**common, total_deeplinks=len(items), schemes=sorted({i.scheme for i in items if i.scheme}))
        vendors = sorted({i.vendor for i in items if i.vendor})
        return CompetitorIntelAppsResponse(
            **common, total_intel=len(items), total_vendors=len(vendors), vendors=vendors,
            capabilities=sorted({i.capability for i in items if i.capability}),
        )

    async def list_apps(self, *, refresh=False):
        items, synced_at = await self._read(refresh)
        return self._overview(items, synced_at)

    async def list(self, *, package_name=None, scheme=None, vendor=None, capability=None,
                   keyword=None, page=1, page_size=50, refresh=False):
        items, synced_at = await self._read(refresh)
        overview = self._overview(items, synced_at)
        filters = {"package_name": package_name, "scheme": scheme, "vendor": vendor, "capability": capability}
        selected = [item for item in items if all(
            value is None or getattr(item, key, None) == value.strip()
            for key, value in filters.items()
        )]
        if keyword and keyword.strip():
            needle = keyword.strip().casefold()
            keys = ("package_name", "app_label", "uri", "scheme", "host", "path_pattern", "component",
                    "target_action", "inferred_destination", "vendor", "capability", "description", "note")
            selected = [item for item in selected if any(needle in (getattr(item, key, None) or "").casefold() for key in keys)]
        page, page_size = max(1, page), min(200, max(1, page_size))
        cls = DeeplinkListResponse if self.kind == "deeplink" else CompetitorIntelListResponse
        return cls(
            total=len(selected), page=page, page_size=page_size,
            items=[i.model_copy(deep=True) for i in selected[(page - 1) * page_size:page * page_size]],
            overview=overview, source_url=self.source_url, synced_at=synced_at,
        )
