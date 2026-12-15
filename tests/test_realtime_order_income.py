import pytest
from scripts.realtime_order_income import (
    apply_account_out_platform_rules,
    apply_closed_store_rules,
    build_api_record,
    build_dom_record,
    build_payload,
    load_eleme_rank_request,
    meituan_all_stores_active,
    meituan_realtime_active,
    meituan_realtime_switch_diagnostics,
    merge_records,
    parse_meituan_dom_across_scroll,
    page_requires_login,
    realtime_validation_errors,
    save_eleme_rank_request,
)


def test_eleme_scope_rejects_company_even_with_data_visible():
    from unittest.mock import Mock
    from scripts import realtime_order_income as collector
    page = Mock(url="https://melody.shop.ele.me/app/unit/stats__center", frames=[])
    page.evaluate.return_value = ""
    page.locator.return_value.all_inner_texts.return_value = ["成都熊小小餐饮管理有限公司"]
    with pytest.raises(RuntimeError, match="未确认全国"):
        collector.require_eleme_nationwide_context(page)


def test_eleme_scope_requires_both_nationwide_label_and_brand_route():
    from unittest.mock import Mock
    from scripts import realtime_order_income as collector
    page = Mock(url=collector.ELEME_URL, frames=[])
    page.evaluate.return_value = ""
    page.locator.return_value.all_inner_texts.return_value = ["熊小小牛排饭pokebear（全国） | 熊小小牛排饭pokebear"]
    collector.require_eleme_nationwide_context(page)
    page.locator.return_value.all_inner_texts.return_value = ["成都区域\n熊小小牛排饭pokebear（全国）"]
    with pytest.raises(RuntimeError, match="未确认全国"):
        collector.require_eleme_nationwide_context(page)


@pytest.mark.parametrize("visible_switcher", [True, False])
def test_eleme_selects_nationwide_brand_before_collection(monkeypatch, visible_switcher):
    from unittest.mock import Mock
    from scripts import realtime_order_income as collector
    page = Mock(url="https://melody.shop.ele.me/app/chain/-1/dashboard", frames=[])
    page.evaluate.return_value = ""
    page.locator.return_value.all_inner_texts.return_value = ["熊小小牛排饭pokebear（全国）"]
    choose = Mock()
    monkeypatch.setattr(collector, "choose_context", choose)
    monkeypatch.setattr(collector, "has_visible_switcher", lambda page: visible_switcher)
    collector.ensure_eleme_nationwide_context(page)
    if visible_switcher:
        page.goto.assert_not_called()
    else:
        page.goto.assert_called_once_with(collector.NEUTRAL_CONTEXT_URL, wait_until="domcontentloaded", timeout=30_000)
    choose.assert_called_once_with(page, f"{collector.GROUP_ID}__RC_CASCADER_SPLIT__{collector.GROUP_ID}", None)
    with pytest.raises(RuntimeError, match="未确认全国"):
        collector.require_eleme_nationwide_context(page)
    assert "/app/unit/" not in collector.ELEME_URL


@pytest.mark.parametrize(
    "same_url, document_loaded",
    [(True, False), (False, False), (False, True)],
)
def test_eleme_analysis_opens_a_fresh_document(same_url, document_loaded):
    from unittest.mock import Mock
    from scripts import realtime_order_income as collector

    previous_url = collector.ELEME_URL if same_url else collector.NEUTRAL_CONTEXT_URL
    page = Mock(url=previous_url)
    page.goto.return_value = object() if document_loaded else None
    collector.open_eleme_realtime_page(page, 90_000)
    if same_url:
        page.goto.assert_not_called()
    else:
        page.goto.assert_called_once_with(collector.ELEME_URL, wait_until="commit", timeout=45_000)
    if document_loaded:
        page.reload.assert_not_called()
    else:
        page.reload.assert_called_once_with(wait_until="commit", timeout=45_000)


@pytest.fixture(autouse=True)
def isolated_auth_state(tmp_path, monkeypatch):
    from scripts import realtime_order_income as collector
    monkeypatch.setattr(collector.auth_guard, 'STATE_DIR', tmp_path / 'auth')


def test_connection_failure_saves_current_failure_without_overwriting_success(monkeypatch, tmp_path):
    import json
    from scripts import realtime_order_income as collector

    latest = tmp_path / 'latest.json'
    latest.write_text('{"status":"ok","generated_at":"previous success"}')
    monkeypatch.setattr(collector, 'LATEST_PATH', latest)
    monkeypatch.setattr(collector, 'FAILED_PATH', tmp_path / 'last_failed.json')
    monkeypatch.setattr(collector, 'OUTPUT_DIR', tmp_path)
    monkeypatch.setattr('sys.argv', ['realtime_order_income.py'])

    def fail_connect(_config):
        raise RuntimeError('Chrome/CDP 接入超时')

    monkeypatch.setattr(collector, 'connect_browser', fail_connect)
    assert collector.main() == 1
    assert json.loads(latest.read_text())['generated_at'] == 'previous success'
    failure = json.loads((tmp_path / 'last_failed.json').read_text())
    assert failure['status'] == 'failed'
    assert 'Chrome/CDP' in failure['errors'][0]


def test_meituan_api_ignores_valid_order_amount_as_income():
    record = build_api_record(
        {
            "shopName": "熊小小牛排饭POKEBEAR（双井店）",
            "valid_ord_cnt": 83,
            "valid_ord_amt": 5162.8,
        },
        "美团",
        "https://waimaieapp.meituan.com/gw/bizdata/chain/business/rank",
    )

    assert record is not None
    assert record["store"] == "双井"
    assert record["orders"] == 83
    assert record["income"] == 0
    assert record["income_status"] == "missing"


def test_meituan_api_accepts_business_income_labels():
    record = build_api_record(
        {
            "shopName": "熊小小牛排饭POKEBEAR（双井店）",
            "valid_ord_cnt": 83,
            "营业收入": 2820.5,
        },
        "美团",
        "https://waimaieapp.meituan.com/gw/bizdata/chain/business/rank",
    )

    assert record is not None
    assert record["income"] == 2820.5
    assert record["income_status"] == "trusted"


def test_trusted_page_income_wins_over_missing_api_income():
    records = [
        {
            "platform": "美团",
            "store": "双井",
            "source_store": "熊小小牛排饭POKEBEAR（双井店）",
            "orders": 83,
            "income": 0,
            "income_status": "missing",
            "source": "api",
        },
        {
            "platform": "美团",
            "store": "双井",
            "source_store": "熊小小牛排饭POKEBEAR（双井店）",
            "orders": 83,
            "income": 2820.5,
            "income_status": "trusted",
            "source": "page",
        },
    ]

    merged = merge_records(records)

    assert len(merged) == 1
    assert merged[0]["source"] == "page"
    assert merged[0]["income"] == 2820.5


def test_meituan_realtime_dom_row_uses_current_table_columns():
    record = build_dom_record(
        "1 熊小小牛排饭POKEBEAR（第3档口吉祥美食城店） 553.18 1,337.28 1,022.20 2,496.00 715.20 1,695.50 17 43 42.07 1.89",
        "美团",
    )

    assert record is not None
    assert record["store"] == "中关村"
    assert record["orders"] == 17
    assert record["income"] == 553.18


def test_meituan_realtime_dom_row_handles_zero_middle_metrics():
    record = build_dom_record(
        "9 熊小小牛排饭POKEBEAR（五一广场店） 0.00 305.14 0.00 603.80 0.00 396.10 0 9 0.00 44.01",
        "美团",
    )

    assert record is not None
    assert record["store"] == "五一广场"
    assert record["orders"] == 0
    assert record["income"] == 0


def test_meituan_realtime_dom_row_handles_trend_text_in_metric_columns():
    record = build_dom_record(
        "8 熊小小牛排饭POKEBEAR（丽泽门店） 1,055.76 93.31 1,911.70 持平 1,364.60 98.70 29 3 47.06 7.50",
        "美团",
    )

    assert record is not None
    assert record["store"] == "丽泽"
    assert record["orders"] == 29
    assert record["income"] == 1055.76


def test_meituan_realtime_dom_row_ignores_pagination_numbers():
    record = build_dom_record(
        "排名 门店名称 营业收入 优惠前总额 订单实付 订单量 实付单均价 "
        "数值 涨跌 数值 涨跌 数值 涨跌 数值 涨跌 数值 涨跌 "
        "11 熊小小牛排饭POKEBEAR（金融街店） "
        "0.00 持平 0.00 持平 0.00 持平 0 持平 0.00 持平 共 11 条 1 2",
        "美团",
    )

    assert record is not None
    assert record["store"] == "金融街"
    assert record["orders"] == 0
    assert record["income"] == 0


def test_new_wangjing_store_maps_from_platform_rows():
    record = build_dom_record(
        "4 熊小小牛排饭POKEBEAR（望京店） 128.60 340.10 44.00 520.30 20.00 410.20 5 13 25.72 31.55",
        "美团",
    )

    assert record is not None
    assert record["store"] == "望京"
    assert record["orders"] == 5
    assert record["income"] == 128.6


def test_new_binjiang_store_maps_from_both_platform_rows():
    meituan = build_dom_record(
        "4 熊小小牛排饭POKEBEAR（滨江店） 128.60 340.10 44.00 520.30 20.00 410.20 5 13 25.72 31.55",
        "美团",
    )
    eleme = build_api_record(
        {
            "shopName": "熊小小牛排饭POKEBEAR（滨江店）",
            "valid_ord_cnt": 8,
            "valid_ord_amt": 236.5,
        },
        "饿了么",
        "https://melody.shop.ele.me/proteinStandardQuery/TG3gM96",
    )

    assert meituan is not None
    assert meituan["store"] == "滨江"
    assert eleme is not None
    assert eleme["store"] == "滨江"


def test_eleme_rank_request_cache_round_trip(tmp_path, monkeypatch):
    cache_path = tmp_path / "eleme_rank_request.json"
    monkeypatch.setattr("scripts.realtime_order_income.ELEME_REQUEST_CACHE_PATH", cache_path)
    request = {
        "url": "https://melody.shop.ele.me/proteinStandardQuery/TG3gM96",
        "payload": {"current": 1, "pageSize": 10},
        "headers": {"x-requested-with": "XMLHttpRequest"},
    }

    save_eleme_rank_request(request)
    cached = load_eleme_rank_request()

    assert cached is not None
    assert cached["url"] == request["url"]
    assert cached["payload"] == request["payload"]
    assert cached["saved_at"]


def test_closed_store_rule_forces_realtime_zero():
    record = build_dom_record(
        "9 熊小小牛排饭POKEBEAR（五一广场店） 0.00 383.42 0.00 764.30 0.00 498.20 0 12 0.00 41.52",
        "美团",
    )
    record["orders"] = 12
    record["income"] = 383.42

    normalized = apply_closed_store_rules(
        [record],
        {
            "closed_stores": {
                "五一广场": {
                    "platforms": ["美团"],
                    "reason": "门店未开业，实时订单和营业额应为 0。",
                }
            }
        },
    )

    assert normalized[0]["orders"] == 0
    assert normalized[0]["income"] == 0
    assert normalized[0]["original_orders"] == 12
    assert normalized[0]["original_income"] == 383.42


def test_closed_store_rule_adds_missing_platform_zero_record():
    normalized = apply_closed_store_rules(
        [],
        {
            "closed_stores": {
                "五一广场": {
                    "platforms": ["美团"],
                    "reason": "美团账号已不展示该门店。",
                }
            }
        },
    )

    assert normalized == [
        {
            "platform": "美团",
            "store": "五一广场",
            "source_store": "五一广场",
            "orders": 0,
            "income": 0,
            "income_status": "trusted",
            "source": "rule",
            "validation_note": "美团账号已不展示该门店。",
        }
    ]


def test_account_out_platform_rule_adds_missing_only():
    wuyi = build_dom_record(
        "9 熊小小牛排饭POKEBEAR（五一广场店） 574.06 542.95 1,110.50 902.00 739.20 602.10 19 12 38.91 4.36",
        "美团",
    )
    normalized = apply_account_out_platform_rules(
        [wuyi],
        {
            "account_out_platforms": {
                "五一广场": {"platforms": ["美团"], "reason": "不应覆盖真实行"},
                "滨江": {"platforms": ["美团"], "reason": "美团未展示滨江"},
            }
        },
    )
    by_key = {(item["platform"], item["store"]): item for item in normalized}

    assert by_key[("美团", "五一广场")]["source"] == "page"
    assert by_key[("美团", "五一广场")]["orders"] == 19
    assert by_key[("美团", "五一广场")]["income"] == 574.06
    assert by_key[("美团", "滨江")]["income_status"] == "account_out"
    assert by_key[("美团", "滨江")]["validation_note"] == "美团未展示滨江"


def test_account_out_config_is_not_used_for_binjiang_by_default():
    from scripts.realtime_order_income import load_realtime_rules

    rules = load_realtime_rules()

    assert rules["closed_stores"] == {}
    assert rules["account_out_platforms"] == {}


def test_payload_tracks_account_out_without_income_missing():
    records = apply_account_out_platform_rules(
        [],
        {"account_out_platforms": {"滨江": {"platforms": ["美团"], "reason": "美团未展示滨江"}}},
    )

    payload = build_payload(records, [])

    assert payload["status"] == "partial"
    assert payload["summary"]["account_out_count"] == 1
    assert payload["summary"]["income_missing_count"] == 0
    assert payload["account_out"] == [
        {"platform": "美团", "store": "滨江", "source": "account_scope", "reason": "美团未展示滨江"}
    ]


def test_meituan_page_row_validation_flags_bad_ticket():
    errors = realtime_validation_errors(
        [
            {
                "platform": "美团",
                "store": "中关村",
                "orders": 500,
                "income": 100,
                "source": "page",
                "raw": "bad row",
            }
        ],
        {"meituan_page_row_validation": {"min_ticket": 8, "max_ticket": 120}},
    )

    assert errors
    assert "客单价异常" in errors[0]


def test_meituan_page_row_validation_allows_real_high_ticket():
    errors = realtime_validation_errors(
        [
            {
                "platform": "美团",
                "store": "金融街",
                "orders": 9,
                "income": 1109.66,
                "source": "page",
                "raw": "金融街 1109.66 575.64 1451.10 510.80 1278.40 607.10 9 6 142.04 97.29",
            }
        ],
        {"meituan_page_row_validation": {"min_ticket": 8, "max_ticket": 300}},
    )

    assert errors == []


def test_meituan_page_row_validation_still_flags_extreme_ticket():
    errors = realtime_validation_errors(
        [
            {
                "platform": "美团",
                "store": "金融街",
                "orders": 2,
                "income": 1000,
                "source": "page",
                "raw": "bad row",
            }
        ],
        {"meituan_page_row_validation": {"min_ticket": 8, "max_ticket": 300}},
    )

    assert errors
    assert "客单价异常" in errors[0]


def test_meituan_page_row_validation_accepts_internally_consistent_large_order():
    item = {
        "platform": "美团",
        "store": "丽泽",
        "orders": 2,
        "income": 1316.83,
        "source": "page",
        "raw": (
            "1 熊小小牛排饭POKEBEAR（丽泽门店） "
            "1,316.83 1,193.62 1,505.70 1,275.90 1,466.50 1,302.90 2 1 733.25 678.72"
        ),
    }

    errors = realtime_validation_errors(
        [item],
        {"meituan_page_row_validation": {"min_ticket": 8, "max_ticket": 300}},
    )

    assert errors == []
    assert "真实大额订单" in item["validation_note"]


def test_payload_marks_missing_income_as_partial():
    record = build_api_record(
        {
            "shopName": "熊小小牛排饭POKEBEAR（双井店）",
            "valid_ord_cnt": 83,
            "valid_ord_amt": 5162.8,
        },
        "美团",
        "https://waimaieapp.meituan.com/gw/bizdata/chain/business/rank",
    )

    payload = build_payload([record], [])

    assert payload["status"] == "partial"
    assert payload["summary"]["income_missing_count"] == 1
    assert payload["income_missing"] == [{"platform": "美团", "store": "双井", "source": "api"}]


class FakeTarget:
    def __init__(self, text: str, url: str = ""):
        self._text = text
        self.url = url

    def evaluate(self, _script: str) -> str:
        return self._text


class FakePage(FakeTarget):
    frames = []


class FakeMouse:
    def wheel(self, _x: int, _y: int) -> None:
        return None


class FakeScrollingPage:
    frames = []

    def __init__(self):
        self.scrolls = 0
        self.mouse = FakeMouse()

    def evaluate(self, _script: str, *args):
        if args:
            rows = [
                "1 熊小小牛排饭POKEBEAR（第3档口吉祥美食城店） 553.18 1,337.28 1,022.20 2,496.00 715.20 1,695.50 17 43 42.07 1.89"
            ]
            if self.scrolls > 0:
                rows = [
                    "10 熊小小牛排饭POKEBEAR(滨江店) 325.60 325.60 572.20 572.20 403.30 403.30 10 10 40.33 40.33"
                ]
            return rows
        if "scrollTop +" in _script or "window.scrollBy" in _script:
            self.scrolls += 1
        return None

    def wait_for_timeout(self, _milliseconds: int) -> None:
        return None


def test_meituan_dom_collection_accumulates_virtual_scroll_rows():
    page = FakeScrollingPage()

    records = parse_meituan_dom_across_scroll(page, steps=1)

    assert {record["store"] for record in records} == {"中关村", "滨江"}


def test_meituan_login_page_is_detected_before_realtime_switch():
    page = FakePage("美团外卖商家版 账号登录 验证码登录 忘记密码 登录", "https://e.waimai.meituan.com/new_fe/login_gw#/login")

    assert page_requires_login(page, "美团")


def test_meituan_verify_slider_page_is_detected_before_store_switch():
    page = FakePage("身份核实 请按照说明拖动滑块", "https://verify.meituan.com/v2/app/general_page?requestCode=abc")

    assert page_requires_login(page, "美团")


def test_account_help_text_does_not_turn_realtime_data_into_a_login_page():
    page = FakePage("美团外卖商家版 全部门店 今日实时 营业收入 登录安全提醒 修改登录密码 获取验证码帮助",
                    "https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/bizdata/business")
    assert not page_requires_login(page, "美团")


def test_chat_login_frame_does_not_block_authenticated_business_data():
    page = FakePage("全部门店 今日实时 营业收入", "https://e.waimai.meituan.com/")
    page.frames = [FakeTarget("美团外卖商家版 账号登录 验证码登录 忘记密码",
                             "https://e.waimai.meituan.com/new_fe/imChat_gw")]
    assert not page_requires_login(page, "美团")


def test_real_login_route_is_distinguished_from_a_verification_challenge():
    from scripts.realtime_order_income import page_auth_block_reason

    login = FakePage("账号登录 验证码登录", "https://e.waimai.meituan.com/new_fe/login_gw#/login")
    challenge = FakePage("身份核实", "https://verify.meituan.com/v2/app/general_page?requestCode=private")
    assert "要求重新登录" in page_auth_block_reason(login, "美团")
    assert "安全验证页" in page_auth_block_reason(challenge, "美团")
    assert "requestCode" not in page_auth_block_reason(challenge, "美团")


def test_expired_session_in_business_frame_still_blocks_collection():
    page = FakePage("全部门店", "https://e.waimai.meituan.com/")
    page.frames = [FakeTarget("登录已过期，请重新登录", "https://waimaieapp.meituan.com/igate/bizdata/business")]
    assert page_requires_login(page, "美团")


def test_separate_verification_tab_is_fronted_before_report_actions():
    from types import SimpleNamespace
    from unittest.mock import Mock
    import pytest
    from scripts.realtime_order_income import raise_if_meituan_verification, auth_guard

    verification = Mock(url='https://verify.meituan.com/v2/app/general_page?requestCode=private')
    page = FakePage('全部门店', 'https://e.waimai.meituan.com/')
    page.context = SimpleNamespace(pages=[page])
    auth_guard.begin_page_attempt(page)
    page.context.pages.append(verification)
    with pytest.raises(RuntimeError, match='验证中心') as error:
        raise_if_meituan_verification(page)
    verification.bring_to_front.assert_called_once()
    assert 'requestCode' not in str(error.value)


def test_pending_platform_does_not_connect_browser_or_overwrite_last_success(monkeypatch, tmp_path):
    import json
    from unittest.mock import Mock
    from scripts import realtime_order_income as collector
    latest = tmp_path / 'latest.json'
    latest.write_text('{"status":"ok","generated_at":"last success"}')
    monkeypatch.setattr(collector, 'LATEST_PATH', latest)
    monkeypatch.setattr(collector, 'FAILED_PATH', tmp_path / 'failed.json')
    monkeypatch.setattr(collector, 'OUTPUT_DIR', tmp_path)
    monkeypatch.setattr('sys.argv', ['collector', '--platform', 'meituan'])
    connection = Mock()
    monkeypatch.setattr(collector, 'connect_browser', connection)
    collector.auth_guard.block('美团', '安全验证')
    assert collector.main() == 1
    connection.assert_not_called()
    assert json.loads(latest.read_text())['generated_at'] == 'last success'


class FakeRealtimeTarget:
    def __init__(self, result, url: str = "https://e.waimai.meituan.com/"):
        self.result = result
        self.url = url

    def evaluate(self, _script: str):
        return self.result


class FakeRealtimePage(FakeRealtimeTarget):
    def __init__(self, result, frames=None):
        super().__init__(result)
        self.frames = frames or []


def test_meituan_realtime_active_accepts_active_frame_state():
    page = FakeRealtimePage(False, frames=[FakeRealtimeTarget(True)])

    assert meituan_realtime_active(page)


def test_meituan_all_stores_active_accepts_frame_state():
    page = FakeRealtimePage(False, frames=[FakeRealtimeTarget(True)])

    assert meituan_all_stores_active(page)


def test_meituan_realtime_switch_diagnostics_includes_control_state():
    page = FakeRealtimePage(
        [
            {
                "text": "今日实时",
                "className": "ant-radio-button-wrapper-checked",
                "ariaSelected": "true",
                "ariaPressed": "",
                "dataSelected": "",
                "dataActive": "",
            }
        ]
    )

    diagnostics = meituan_realtime_switch_diagnostics(page)

    assert "今日实时" in diagnostics
    assert "ant-radio-button-wrapper-checked" in diagnostics


def test_wansongyuan_platform_records_are_included_and_missing_platform_is_reported():
    records = [build_api_record({
        "shopName": "熊小小牛排饭POKEBEAR（万松园店）",
        "valid_ord_cnt": 12,
        "营业收入": 240,
    }, platform, "test") for platform in ("美团", "饿了么")]
    assert all(record and record["store"] == "万松园" for record in records)
    payload = build_payload(records, [])
    store = next(row for row in payload["stores"] if row["store"] == "万松园")
    assert store["orders"] == 24
    assert set(store["platforms"]) == {"美团", "饿了么"}
    partial = build_payload(records[:1], [])
    assert {"platform": "饿了么", "store": "万松园"} in partial["missing"]


def test_two_upstream_timeouts_stop_pagination(monkeypatch):
    from unittest.mock import Mock
    from scripts import realtime_order_income as collector
    call = Mock(side_effect=TimeoutError('timed out'))
    monkeypatch.setattr(collector.urllib.request, 'urlopen', call)
    context = Mock()
    context.cookies.return_value = []
    with pytest.raises(collector.PlatformDataUnavailable, match='连续两次'):
        collector.fetch_eleme_rank_pages(context, {'url':'https://lsycm.alibaba.com/proteinStandardQuery/TG3gM96','payload':{}})
    assert call.call_count == 2
    assert collector.build_payload([], ['饿了么平台数据接口暂不可用'])['retryable'] is False
    assert collector.build_payload([], ['普通页面超时'])['retryable'] is True


def test_upstream_retry_policy_ignores_old_failures(tmp_path):
    import json, os, time
    from scripts.realtime_retry_policy import stop_retry
    path=tmp_path/'failure.json'
    path.write_text(json.dumps({'retryable':False}))
    since=time.time()-1
    assert stop_retry(path,since)
    os.utime(path,(1,1))
    assert not stop_retry(path,since)


def test_eleme_gateway_failure_uses_logged_in_frame(monkeypatch):
    import io, json
    from unittest.mock import Mock
    from urllib.error import HTTPError
    from scripts import realtime_order_income as collector
    request = {"url": "https://lsycm.alibaba.com/proteinStandardQuery/TG3gM96", "payload": {}}
    monkeypatch.setattr(collector.urllib.request, "urlopen", Mock(side_effect=lambda *a, **k: (_ for _ in ()).throw(
        HTTPError(request["url"], 502, "Bad Gateway", {}, io.BytesIO(b"gateway error")))))
    frame = Mock(url="https://melody-stats-next.ele.me/new/")
    frame.evaluate.side_effect = lambda script, args: {"status": 200, "text": json.dumps({"current": args["body"]["current"]})}
    context = Mock(pages=[Mock(frames=[frame])])
    context.cookies.return_value = []
    assert collector.fetch_eleme_rank_pages(context, request) == [{"current": n} for n in range(1, 5)]
    assert frame.evaluate.call_count == 4


def test_eleme_browser_fallback_stops_on_verification(monkeypatch):
    import io
    from unittest.mock import Mock
    from urllib.error import HTTPError
    from scripts import realtime_order_income as collector
    request = {"url": "https://lsycm.alibaba.com/proteinStandardQuery/TG3gM96", "payload": {}}
    monkeypatch.setattr(collector.urllib.request, "urlopen", Mock(side_effect=HTTPError(
        request["url"], 502, "Bad Gateway", {}, io.BytesIO(b"gateway error"))))
    frame = Mock(url="https://melody-stats-next.ele.me/new/")
    frame.evaluate.return_value = {"status": 200, "text": "_____tmd_____/punish?x5secdata=required"}
    context = Mock(pages=[Mock(frames=[frame])])
    context.cookies.return_value = []
    with pytest.raises(collector.PlatformVerificationRequired):
        collector.fetch_eleme_rank_pages(context, request)
    assert frame.evaluate.call_count == 1


def test_meituan_rank_container_cannot_override_zero_order_row():
    first = "11 熊小小牛排饭POKEBEAR（五一广场店） 0.00 持平 0.00 持平 0.00 持平 0 持平 0.00 持平"
    second = "12 熊小小牛排饭POKEBEAR(双井店) 0.00 140.06 0.00 273.20 0.00 174.90 0 5 0.00 34.98"
    assert build_dom_record(f"{first} {second} 共 12 条 1 2", "美团") is None
    assert build_dom_record(f"排名 门店名称 预计订单收入 {first} {second}", "美团") is None
    rows = [build_dom_record(row, "美团") for row in (first, second)]
    assert [(r["store"], r["orders"]) for r in rows] == [("五一广场", 0), ("双井", 0)]


def test_meituan_mixed_flat_trends_ignore_pagination():
    row = "11 熊小小牛排饭POKEBEAR（双井店） 20.00 持平 40.00 持平 24.00 持平 1 持平 24.00 2.00 共 12 条 1 2"
    assert build_dom_record(row, "美团")["orders"] == 1
