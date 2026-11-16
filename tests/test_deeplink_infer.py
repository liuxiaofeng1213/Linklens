from datetime import datetime, timezone

from app.applications.linklens.schemas.deeplink import DeeplinkEntry, DeeplinkResponse
from app.applications.linklens.schemas.deeplink_infer import (
    infer_destination,
    is_placeholder_destination,
    should_replace_destination,
)


def _infer(path: str, host: str = "easypaisa.com.pk") -> str:
    return infer_destination(path_pattern=path, host=host, component=None)


def test_translates_easypaisa_paths_into_chinese_meaning():
    cases = {
        "/miniapp-food/": "外卖点餐小程序",
        "/qr": "扫码",
        "/ep-gift-money": "礼金",
        "/goto/pinreset": "PIN",
        "/approvals": "审批",
        "/miniapp-bookme/": "预约",
        "/telenor-bundles/": "套餐",
        "/goto/tutorials": "教程",
        "/ep-nanoloan": "贷款",
        "/bill-payments/": "缴费",
        "/electricity/": "电费",
        "/internet/": "网费",
        "/telephone/": "电话费",
        "/gas/": "燃气",
        "/goals": "储蓄",
        "/top-ups/": "充值",
        "/gsm-bundle": "套餐",
        "/invite-and-earn": "邀请",
        "/linkdebitcard": "借记卡",
        "/money-transfer/": "转账",
        "/create-savings-account": "储蓄",
        "/goto/taxcertificate": "完税",
        "/goto/estatement": "对账单",
        "/goto/search": "搜索",
        "/easyload": "充值",
        "/jazz/": "Jazz",
        "/tickets": "购票",
        "/": "首页",
    }
    for path, needle in cases.items():
        result = _infer(path)
        assert needle in result, f"{path} -> {result}"
        assert "相关页面" not in result
        assert "据路径推断" not in result
        slug = path.strip("/").replace("-", " ").lower()
        if slug and needle != "Jazz":
            assert slug not in result.lower(), f"{path} parroted in {result}"


def test_does_not_parrot_english_slug():
    result = _infer("/miniapp-food/")
    assert "miniapp" not in result.lower()
    assert "food" not in result.lower()
    assert "外卖" in result
    assert "小程序" in result
    assert result.endswith("（推测）")


def test_qr_means_scan_pay():
    result = _infer("/qr")
    assert "扫码" in result


def test_campaign_code_not_echoed():
    result = _infer("/cw4d")
    assert "cw4d" not in result.lower()
    assert "活动" in result


def test_assetlinks_is_not_a_business_page():
    result = _infer("/.well-known/assetlinks.json")
    assert "App Links" in result
    assert "非业务页" in result


def test_placeholder_detection():
    assert is_placeholder_destination(None)
    assert is_placeholder_destination("")
    assert is_placeholder_destination(
        "推测：miniapp food 相关页面（据路径推断，待确认）"
    )
    assert not is_placeholder_destination("外卖点餐小程序页（推测）")


def test_entry_replaces_mechanical_fallback():
    entry = DeeplinkEntry(
        scheme="https",
        host="easypaisa.com.pk",
        path_pattern="/miniapp-food/",
        inferred_destination="推测：miniapp food 相关页面（据路径推断，待确认）",
    )
    assert "外卖" in (entry.inferred_destination or "")
    assert "相关页面" not in (entry.inferred_destination or "")


def test_response_refreshes_old_mechanical_text():
    now = datetime.now(timezone.utc)
    row = DeeplinkResponse(
        id="1",
        package_name="pk.com.telenor.phoenix",
        app_label="easypaisa",
        scheme="https",
        host="www.easypaisa.com.pk",
        path_pattern="/ep-gift-money",
        component=None,
        exported=True,
        enabled=None,
        permission=None,
        intent_conditions=None,
        params=None,
        target_action=None,
        inferred_destination="推测：ep gift money 相关页面（据路径推断，待确认）",
        note=None,
        source_type="static_manifest",
        confidence="confirmed",
        analysis_depth="discovered",
        first_seen_conversation_id=None,
        created_at=now,
        updated_at=now,
    )
    assert "礼金" in (row.inferred_destination or "")
    assert "相关页面" not in (row.inferred_destination or "")


def test_merge_does_not_clobber_ai_text_with_rule():
    path = "/miniapp-food/"
    rule = infer_destination(path_pattern=path, host="easypaisa.com.pk")
    assert not should_replace_destination(
        existing="Easypaisa 外卖点餐小程序首页（推测，结合钱包业务）",
        incoming=rule,
        path_pattern=path,
        host="easypaisa.com.pk",
    )
    assert should_replace_destination(
        existing="推测：miniapp food 相关页面（据路径推断，待确认）",
        incoming=rule,
        path_pattern=path,
        host="easypaisa.com.pk",
    )
