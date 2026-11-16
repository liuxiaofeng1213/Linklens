"""将飞书读取异常映射为结果页面可以明确显示的 API 错误。"""

import logging
from contextlib import contextmanager

from fastapi import HTTPException

from app.applications.linklens.integrations.feishu_client import FeishuClientError
from app.applications.linklens.schemas.feishu import FeishuErrorCode


@contextmanager
def result_read_errors():
    try:
        yield
    except FeishuClientError as exc:
        logging.getLogger(__name__).warning("飞书结果读取失败: code=%s", exc.code.value)
        messages = {
            FeishuErrorCode.NOT_CONFIGURED: "飞书应用尚未配置",
            FeishuErrorCode.PERMISSION_DENIED: "飞书应用无法读取结果表，请检查应用及表格权限",
            FeishuErrorCode.NOT_FOUND: "未找到飞书结果表，请检查数据来源配置",
            FeishuErrorCode.TIMEOUT: "读取飞书结果表超时，请稍后刷新",
            FeishuErrorCode.INVALID_ARGUMENT: exc.message,
        }
        status = 504 if exc.code == FeishuErrorCode.TIMEOUT else 502
        if exc.code == FeishuErrorCode.NOT_CONFIGURED:
            status = 503
        raise HTTPException(status_code=status, detail=messages.get(exc.code, "读取飞书结果表失败，请稍后刷新")) from exc
