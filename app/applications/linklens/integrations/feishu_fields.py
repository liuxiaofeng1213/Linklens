"""飞书字段的纯转换函数，供任务写回和结果查询复用。"""

from typing import Any
from urllib.parse import urlsplit


def plain_value(value: Any) -> Any:
    """归一读回比较中的文本、链接和关联字段。"""
    if isinstance(value, dict):
        if "link" in value:
            return value["link"]
        if "record_ids" in value:
            return sorted(value["record_ids"])
        return value
    if isinstance(value, list):
        if all(isinstance(part, dict) and "text" in part for part in value):
            return "".join(part["text"] for part in value)
        if all(isinstance(part, str) for part in value):
            return sorted(value)
    return value


def field_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "".join(
            part["text"] for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ).strip()
    return ""


def field_url(value: Any) -> str | None:
    if isinstance(value, list):
        for part in value:
            found = field_url(part)
            if found:
                return found
        return None
    if isinstance(value, dict):
        value = value.get("link") or value.get("url") or value.get("text")
    if isinstance(value, str):
        try:
            parsed = urlsplit(value.strip())
            if parsed.scheme in {"https", "http"} and parsed.hostname:
                return value.strip()
        except ValueError:
            pass
    return None
