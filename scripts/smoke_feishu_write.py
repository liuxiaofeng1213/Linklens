"""飞书写文档冒烟测试：绕过 MCP/Agent，直接跑 FeishuClient。

- 覆盖典型大表（12x3 行超限、2x12 列超限），触发 _fill_converted_table 扩容路径。
- 写完后拉 raw_content 校验所有关键字段都进入正文，不合格直接非零退出。
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

# 允许通过 `python scripts/smoke_feishu_write.py` 直接跑（脚本目录不在 sys.path）。
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.applications.linklens.infra.feishu_config import FeishuSettings  # noqa: E402
from app.applications.linklens.integrations.feishu_client import (  # noqa: E402
    FeishuClient,
    FeishuClientError,
    RawContentDocumentRequest,
)


TITLE = "LinkLens 飞书写入冒烟测试"
CONTENT = """# LinkLens 飞书写入冒烟测试

## 一、目的

用一份包含**行超限表**和**列超限表**的 Markdown，验证 `create_wiki_doc_from_text`
能不能写完整。

## 二、行超限表（12x3）

| Deeplink | 用途 | 关键参数 |
|---|---|---|
| ovo://scan | 扫码页 | 无 |
| ovo://checkout | Checkout | checkout_id |
| ovo://checkout?encoded_data=... | 匿名支付 | encoded_data |
| ovo://transfer | 转账 | 无 |
| ovo://paybill | 账单 | 无 |
| ovo://topup | 充值 | 无 |
| ovo://topup_instant | 快速充值 | 无 |
| ovo://withdrawal | 提现 | 无 |
| ovo://indomaret | Indomaret 支付 | 无 |
| ovo://card | 卡片 | 无 |
| ovo://paylater/homepage | PayLater 首页 | 无 |
| ovo://deals | Deals 首页 | 无 |

## 三、列超限表（2x12）

| A | B | C | D | E | F | G | H | I | J | K | L |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a1 | b1 | c1 | d1 | e1 | f1 | g1 | h1 | i1 | j1 | k1 | l1 |

## 四、结论

- 上面两张表都必须在飞书文档里出现完整正文。
- 尾部标记：SMOKE_END_MARK
"""

# 写完后必须能在 raw_content 里找到的关键字。
REQUIRED_TOKENS = [
    "行超限表（12x3）",
    "ovo://scan",
    "ovo://deals",  # 12x3 表最后一行
    "列超限表（2x12）",
    "a1",
    "l1",  # 2x12 表最右列
    "SMOKE_END_MARK",
]


async def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        force=True,
    )
    log = logging.getLogger("smoke")

    settings = FeishuSettings()
    if not settings.is_configured:
        log.error("飞书 APP_ID/APP_SECRET 未配置，无法运行冒烟测试")
        return 2

    client = FeishuClient(settings)
    try:
        created = await client.create_wiki_doc_from_text(
            parent_node_token=settings.cooperation_report_parent_node_token,
            title=TITLE,
            content=CONTENT,
        )
    except FeishuClientError as exc:
        log.error(
            "飞书写文档抛错: code=%s message=%s retryable=%s",
            exc.code,
            exc.message,
            exc.retryable,
        )
        return 3

    log.info("飞书写文档返回: %s", created)

    # 再拉一次 raw_content，检查所有关键字段是否都进了正文。
    raw = await client._client.docx.v1.document.araw_content(
        RawContentDocumentRequest.builder()
        .document_id(created["document_id"])
        .build()
    )
    if not raw.success():
        log.error(
            "raw_content 拉取失败: code=%s msg=%s",
            getattr(raw, "code", None),
            getattr(raw, "msg", None),
        )
        return 4
    body = getattr(raw.data, "content", None) or ""
    log.info("正文字符数=%s", len(body))

    missing = [tok for tok in REQUIRED_TOKENS if tok not in body]
    if missing:
        log.error("正文校验失败，缺失字段: %s", missing)
        log.error("--- 正文预览（前 800 字符）---\n%s", body[:800])
        log.error("--- 正文预览（后 800 字符）---\n%s", body[-800:])
        log.error("文档链接: %s", created["url"])
        return 5

    log.info("冒烟测试通过 ✅ 链接: %s", created["url"])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
