"""Deeplink 跳转界面的中文语义推断。

把 path / host / 组件名里的英文 slug 翻译成用户能看懂的业务含义，
而不是复述「miniapp food 相关页面」。仅基于路径字面做确定性推断，
带「（推测）」标记；有代码证据时仍应由 AI 写成更准确的描述来覆盖。
"""

from __future__ import annotations

import re

# 整段 path（去首尾 /、小写）优先命中，覆盖常见超级 App / 钱包路径。
_PATH_PHRASES: dict[str, str] = {
    "miniapp-food": "外卖点餐小程序",
    "miniapp-bookme": "Bookme 预约订票小程序",
    "miniapp": "小程序",
    "ep-gift-money": "礼金转账",
    "gift-money": "礼金转账",
    "ep-nanoloan": "小额贷款",
    "nanoloan": "小额贷款",
    "nano-loan": "小额贷款",
    "pinreset": "PIN 码重置",
    "pin-reset": "PIN 码重置",
    "bill-payment": "账单缴费",
    "bill-payments": "账单缴费",
    "cash-points": "现金网点",
    "easypaisa-cash-points": "现金网点",
    "products-promotions": "产品优惠",
    "internet-device-packages": "上网设备套餐",
    "gsm-bundle": "GSM 话费套餐",
    "mobile-packages": "手机套餐",
    "jazz-bundles": "Jazz 话费套餐",
    "ufone-bundles": "Ufone 话费套餐",
    "zong-bundles": "Zong 话费套餐",
    "telenor-bundles": "Telenor 话费套餐",
    "ticketing-solution": "票务服务",
    "re-one-game": "一卢比游戏",
    "one-rupee-game": "一卢比游戏",
    "invite-and-earn": "邀请有礼",
    "linkdebitcard": "绑定借记卡",
    "link-debit-card": "绑定借记卡",
    "money-transfer": "转账汇款",
    "create-savings-account": "开通储蓄账户",
    "taxcertificate": "完税证明",
    "tax-certificate": "完税证明",
    "estatement": "电子对账单",
    "e-statement": "电子对账单",
    "easyload": "话费充值",
    "top-ups": "充值",
    "topup": "充值",
    "top-up": "充值",
    "goto/pinreset": "PIN 码重置",
    "goto/tutorials": "新手教程",
    "goto/estatement": "电子对账单",
    "goto/taxcertificate": "完税证明",
    "goto/search": "搜索",
    "goto/usecase": "业务场景",
}

# 多词短语（token 用 - 拼接后查找），最长优先。
_TOKEN_PHRASES: dict[str, str] = {
    "gift-money": "礼金转账",
    "nano-loan": "小额贷款",
    "pin-reset": "PIN 码重置",
    "bill-payment": "账单缴费",
    "bill-payments": "账单缴费",
    "cash-points": "现金网点",
    "money-transfer": "转账汇款",
    "debit-card": "借记卡",
    "savings-account": "储蓄账户",
    "tax-certificate": "完税证明",
    "e-statement": "电子对账单",
    "top-up": "充值",
    "top-ups": "充值",
    "one-rupee": "一卢比",
    "one-game": "一卢比游戏",
    "asset-links": "App Links 校验",
    "invite-earn": "邀请有礼",
}

# 单词 / 缩写 → 中文业务含义。不要把英文原样吐回去。
_TOKENS: dict[str, str] = {
    "qr": "扫码收付款",
    "scan": "扫码",
    "barcode": "扫码",
    "nfc": "NFC 碰一碰",
    "food": "外卖点餐",
    "grocery": "生鲜杂货",
    "miniapp": "小程序",
    "miniprogram": "小程序",
    "bookme": "预约订票",
    "gift": "礼金",
    "money": "资金",
    "nano": "小额",
    "loan": "贷款",
    "credit": "信贷",
    "pin": "PIN 码",
    "reset": "重置",
    "otp": "验证码",
    "kyc": "实名认证",
    "bill": "账单",
    "payment": "支付",
    "payments": "缴费",
    "pay": "支付",
    "checkout": "收银台",
    "wallet": "钱包",
    "electricity": "电费缴纳",
    "internet": "网费缴纳",
    "telephone": "电话费缴纳",
    "gas": "燃气费缴纳",
    "water": "水费缴纳",
    "goals": "储蓄目标",
    "savings": "储蓄",
    "account": "账户",
    "bundle": "套餐",
    "bundles": "套餐",
    "package": "套餐",
    "packages": "套餐",
    "gsm": "GSM",
    "mobile": "手机",
    "device": "设备",
    "products": "产品",
    "product": "产品",
    "promotions": "优惠",
    "promotion": "优惠",
    "promo": "优惠",
    "coupon": "优惠券",
    "voucher": "代金券",
    "cash": "现金",
    "points": "积分",
    "tickets": "购票",
    "ticket": "购票",
    "ticketing": "票务",
    "booking": "预订",
    "book": "预订",
    "approvals": "审批确认",
    "approval": "审批确认",
    "authorize": "授权",
    "tutorials": "新手教程",
    "tutorial": "新手教程",
    "onboarding": "新手引导",
    "usecase": "业务场景",
    "search": "搜索",
    "invite": "邀请",
    "earn": "奖励",
    "referral": "邀请奖励",
    "reward": "奖励",
    "link": "绑定",
    "debit": "借记卡",
    "card": "银行卡",
    "cards": "银行卡",
    "bank": "银行",
    "transfer": "转账",
    "remit": "汇款",
    "send": "转账",
    "withdraw": "提现",
    "deposit": "充值",
    "cashout": "提现",
    "cashin": "充值",
    "top": "充值",
    "topup": "充值",
    "topups": "充值",
    "recharge": "充值",
    "load": "充值",
    "easyload": "话费充值",
    "create": "开通",
    "tax": "税务",
    "certificate": "证明",
    "statement": "对账单",
    "estatement": "电子对账单",
    "history": "交易记录",
    "transaction": "交易",
    "transactions": "交易记录",
    "refund": "退款",
    "order": "订单",
    "orders": "订单",
    "cart": "购物车",
    "shop": "商城",
    "store": "商城",
    "merchant": "商户",
    "login": "登录",
    "signin": "登录",
    "signup": "注册",
    "register": "注册",
    "profile": "个人资料",
    "settings": "设置",
    "home": "首页",
    "help": "帮助",
    "faq": "常见问题",
    "support": "客服",
    "chat": "在线客服",
    "feedback": "反馈",
    "notification": "通知",
    "notifications": "通知",
    "message": "消息",
    "inbox": "收件箱",
    "share": "分享",
    "map": "地图",
    "location": "定位",
    "address": "地址",
    "ride": "出行",
    "taxi": "打车",
    "hotel": "酒店预订",
    "flight": "机票",
    "bus": "汽车票",
    "movie": "电影票",
    "pharmacy": "买药",
    "doctor": "问诊",
    "insurance": "保险",
    "invest": "理财",
    "investment": "理财",
    "game": "游戏",
    "games": "游戏",
    "rupee": "卢比",
    "solution": "服务",
    "h5": "H5 页面",
    "webview": "内置网页",
    "jazz": "Jazz",
    "ufone": "Ufone",
    "zong": "Zong",
    "telenor": "Telenor",
    "easypaisa": "Easypaisa",
    "jazzcash": "JazzCash",
}

# 路径里的路由前缀 / 品牌缩写，对「跳到什么界面」没有独立含义。
_NOISE = {
    "goto",
    "ep",
    "www",
    "http",
    "https",
    "app",
    "apps",
    "page",
    "pages",
    "view",
    "views",
    "html",
    "index",
    "main",
    "open",
    "start",
    "launch",
    "deeplink",
    "deep",
    "link",
    "links",
    "dl",
    "v1",
    "v2",
    "v3",
    "api",
    "and",
    "the",
    "of",
    "to",
    "for",
    "well",
    "known",
    "json",
    "activity",
    "alias",
    "fragment",
    "listener",
    "receiver",
    "service",
    "application",
    "rewamp",
    "revamp",
    "phoenix",
}

_OPERATOR_BRANDS = {"Jazz", "Ufone", "Zong", "Telenor"}

_PLACEHOLDER_MARKERS = (
    "据路径推断",
    "相关页面",
    "信息不足，待确认",
)

_CAMEL_SPLIT = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")
# 短小写字母+数字混排，常见于投放短链（cw4d、abc12），不当成业务页名复述。
_CAMPAIGN_CODE = re.compile(r"^(?=.*[a-z])(?=.*\d)[a-z0-9]{3,8}$")
_UUIDISH = re.compile(r"^[0-9a-f]{8,}$")


def is_placeholder_destination(text: str | None) -> bool:
    """旧版机械复述（把英文路径原样拼进「相关页面」）视为占位，应被覆盖。"""

    if text is None:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    return any(marker in stripped for marker in _PLACEHOLDER_MARKERS)


def infer_destination(
    *,
    path_pattern: str,
    host: str = "",
    component: str | None = None,
) -> str:
    """根据 path / host / 组件名给出中文业务含义，而不是复述英文 slug。"""

    path = (path_pattern or "").strip()
    special = _special_path(path, host)
    if special:
        return _with_guess(special)

    normalized = _normalize_path(path)
    if normalized:
        if normalized in _PATH_PHRASES:
            return _with_guess(_PATH_PHRASES[normalized])
        parts = _translate_path(normalized)
        if parts:
            return _with_guess(_compose(parts))
        if _looks_like_campaign(normalized):
            return _with_guess("营销活动落地")
        return "应用内功能页（推测，路径含义不明确）"

    host_parts = _translate_host(host)
    if host_parts:
        return _with_guess(_compose(host_parts))

    component_parts = _translate_component(component)
    if component_parts:
        return _with_guess(_compose(component_parts))

    return "应用内功能页（推测，路径含义不明确）"


def should_replace_destination(
    *,
    existing: str | None,
    incoming: str | None,
    path_pattern: str,
    host: str = "",
    component: str | None = None,
) -> bool:
    """合并时：占位可被覆盖；人工/AI 写的中文不要被规则兜底覆盖。"""

    if not incoming or not incoming.strip():
        return False
    if is_placeholder_destination(existing):
        return incoming.strip() != (existing or "").strip()

    rule = infer_destination(
        path_pattern=path_pattern,
        host=host,
        component=component,
    )
    existing_text = existing.strip() if existing else ""
    incoming_text = incoming.strip()
    if existing_text == rule:
        return incoming_text != existing_text
    if incoming_text == rule:
        return False
    return incoming_text != existing_text


def _with_guess(label: str) -> str:
    text = label.strip()
    if text.endswith("（推测）") or text.endswith("(推测)"):
        return text
    if "非业务页" in text or "含义不明确" in text:
        return text if text.endswith("）") else f"{text}（推测）"
    if not text.endswith(("页", "界面", "文件", "落地")):
        text = f"{text}页"
    return f"{text}（推测）"


def _special_path(path: str, host: str) -> str | None:
    lowered = path.lower()
    if "assetlinks.json" in lowered or "well-known" in lowered:
        return "Android App Links 校验文件（非业务页）"
    if "onelink" in lowered or "appsflyer" in lowered:
        return "AppsFlyer 深度链接分发"
    if "<" in path or "*" in path or "%s" in lowered:
        return "动态路径落地"

    host_l = (host or "").lower()
    blank_path = _normalize_path(path) in {"", "/"}
    if blank_path:
        if "onelink.me" in host_l or "appsflyer" in host_l:
            return "AppsFlyer OneLink 落地"
        if host_l:
            return "应用首页"
    return None


def _normalize_path(path: str) -> str:
    text = (path or "").strip().lower()
    text = text.split("?", 1)[0].split("#", 1)[0]
    return text.strip("/")


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    split_camel = _CAMEL_SPLIT.sub(" ", text)
    cleaned = _NON_ALNUM.sub(" ", split_camel)
    tokens = [tok.lower() for tok in cleaned.split() if tok]
    out: list[str] = []
    for tok in tokens:
        if tok.isdigit() or _UUIDISH.match(tok):
            continue
        out.append(tok)
    return out


def _translate_tokens(tokens: list[str]) -> list[str]:
    i = 0
    translated: list[str] = []
    while i < len(tokens):
        matched: str | None = None
        consumed = 1
        for length in range(min(4, len(tokens) - i), 0, -1):
            phrase = "-".join(tokens[i : i + length])
            if phrase in _PATH_PHRASES:
                matched = _PATH_PHRASES[phrase]
                consumed = length
                break
            if phrase in _TOKEN_PHRASES:
                matched = _TOKEN_PHRASES[phrase]
                consumed = length
                break
            if length == 1:
                tok = tokens[i]
                if tok in _NOISE:
                    matched = ""
                    break
                if tok in _TOKENS:
                    matched = _TOKENS[tok]
                    break
        if matched:
            translated.append(matched)
        i += consumed
    return translated


def _translate_path(normalized: str) -> list[str]:
    if not normalized:
        return []
    segments = [seg for seg in normalized.split("/") if seg]
    parts: list[str] = []
    for seg in segments:
        if seg in _PATH_PHRASES:
            parts.append(_PATH_PHRASES[seg])
            continue
        tokens = _tokenize(seg)
        parts.extend(_translate_tokens(tokens))
    if len(parts) == 1 and parts[0] in _OPERATOR_BRANDS:
        return [f"{parts[0]} 话费充值"]
    return parts


def _translate_host(host: str) -> list[str]:
    if not host:
        return []
    lowered = host.lower().removeprefix("www.")
    if "onelink.me" in lowered or "appsflyer" in lowered:
        return ["AppsFlyer OneLink 落地"]
    head = lowered.split(".")[0]
    tokens = _tokenize(head)
    return _translate_tokens(tokens)


def _translate_component(component: str | None) -> list[str]:
    if not component:
        return []
    short = component.split(".")[-1]
    short = re.sub(
        r"(Activity|Alias|Fragment|Listener|Receiver|Service|Application)$",
        "",
        short,
    )
    tokens = _tokenize(short)
    return _translate_tokens(tokens)


def _looks_like_campaign(normalized: str) -> bool:
    if not normalized or "/" in normalized:
        return False
    token = normalized.replace("-", "")
    return bool(_CAMPAIGN_CODE.match(token))


def _compose(parts: list[str]) -> str:
    unique: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if part not in seen:
            unique.append(part)
            seen.add(part)
    if "小程序" in unique and len(unique) > 1:
        unique = [p for p in unique if p != "小程序"] + ["小程序"]
    return _join_mixed(unique)


def _join_mixed(parts: list[str]) -> str:
    if not parts:
        return ""
    result = parts[0]
    for part in parts[1:]:
        if not part:
            continue
        if not result:
            result = part
            continue
        left_ascii = result[-1].isascii() and result[-1].isalnum()
        right_ascii = part[0].isascii() and part[0].isalnum()
        if left_ascii or right_ascii:
            if not result.endswith(" ") and not part.startswith(" "):
                result += " "
            result += part
        else:
            result += part
    return result
