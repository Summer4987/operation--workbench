from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
MAIN_PATH = ROOT / "daily-order" / "app" / "main.py"


def load_daily_order_module():
    # main.py uses a package-relative import (from . import qwai_notify), so load it as app.main.
    import sys

    app_root = str(MAIN_PATH.parents[1])
    if app_root not in sys.path:
        sys.path.insert(0, app_root)
    import app.main

    return importlib.reload(app.main)


def write_order(
    submission_dir: Path,
    order_id: str,
    submitted_at: str,
    quantity: int,
    processed: bool = True,
    store_name: str = "银泰城店",
) -> Path:
    order = {
        "order_id": order_id,
        "store_name": store_name,
        "store_address": "测试地址",
        "remark": "",
        "status": "processed" if processed else "pending",
        "processed_channels": ["快驴"] if processed else [],
        "processed_at": submitted_at if processed else "",
        "submitted_at": submitted_at,
        "client_host": "203.0.113.9",
        "items": [
            {
                "sku": "KL-001",
                "source": "快驴配送",
                "purchase_channel": "快驴",
                "category": "蔬菜",
                "name": "洋葱",
                "spec": "",
                "unit": "斤",
                "note": "",
                "quantity": quantity,
            }
        ],
    }
    path = submission_dir / f"{order_id}_{store_name}.json"
    path.write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")
    return path


def write_custom_meal_order(
    submission_dir: Path,
    order_id: str,
    submitted_at: str,
    note: str,
    store_name: str = "银泰城店",
) -> Path:
    order = {
        "order_id": order_id,
        "store_name": store_name,
        "store_address": "测试地址",
        "remark": "",
        "status": "processed",
        "processed_channels": ["快驴"],
        "processed_at": submitted_at,
        "submitted_at": submitted_at,
        "client_host": "203.0.113.9",
        "items": [
            {
                "sku": "MEAL-001",
                "source": "快驴配送",
                "purchase_channel": "快驴",
                "category": "工作餐",
                "name": "工作餐（自主填写）",
                "spec": "",
                "unit": "份",
                "note": note,
                "quantity": 1,
            }
        ],
    }
    path = submission_dir / f"{order_id}_{store_name}.json"
    path.write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")
    return path


def test_admin_summary_filters_orders_to_requested_month(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)

    write_order(submission_dir, "DO-JUN", "2026-06-15T10:00:00+08:00", 10)
    write_order(submission_dir, "DO-MAY", "2026-05-31T10:00:00+08:00", 99)

    client = TestClient(module.app)
    response = client.get("/daily-order/api/admin/summary?status=processed&month=2026-06&token=daily-order-admin")

    assert response.status_code == 200
    payload = response.json()
    assert payload["month"] == "2026-06"
    assert payload["stats"]["order_count"] == 1
    assert payload["channels"][0]["totals"][0]["quantity"] == 10


def test_chengdu_sauce_cup_order_appears_in_taobao(tmp_path, monkeypatch):
    module = load_daily_order_module()
    monkeypatch.setattr(module, "SUBMISSION_DIR", tmp_path / "submissions")
    monkeypatch.setattr(module, "ORDER_LINES_PATH", tmp_path / "order-lines.csv")
    monkeypatch.setattr(module, "_require_store_order_auth", lambda request: None)
    monkeypatch.setattr(module, "_notify_order", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "_notify_wechat_addon", lambda order: None)
    client = TestClient(module.app)

    catalog = client.get("/daily-order/api/catalog").json()
    sauce_cup = next(item for item in catalog["items"] if item["sku"] == "CJ-041")
    assert sauce_cup["source"] == "快递到店"
    assert sauce_cup["vendor_group"] == ""

    response = client.post(
        "/daily-order/api/orders",
        json={"store_name": "银泰城店", "items": [{"sku": "CJ-041", "quantity": 2}]},
    )
    assert response.status_code == 200

    summary = client.get("/daily-order/api/admin/summary?status=pending&token=daily-order-admin")
    assert summary.status_code == 200
    channel, = summary.json()["channels"]
    assert channel["channel"] == "淘宝"
    assert channel["totals"][0]["name"] == "酱料盒"
    assert channel["totals"][0]["quantity"] == 2


def test_admin_summary_keeps_custom_meal_notes_separate(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)

    write_custom_meal_order(submission_dir, "DO-MEAL-1", "2026-07-07T15:00:00+08:00", "熟凉面")
    write_custom_meal_order(submission_dir, "DO-MEAL-2", "2026-07-07T16:00:00+08:00", "小葱少量")

    client = TestClient(module.app)
    response = client.get("/daily-order/api/admin/summary?status=processed&month=2026-07&token=daily-order-admin")

    assert response.status_code == 200
    payload = response.json()
    channel = next(item for item in payload["channels"] if item["channel"] == "快驴")
    order = next(item for item in channel["orders"] if item["store_name"] == "银泰城店")
    notes = {item["note"] for item in order["items"] if item["sku"] == "MEAL-001"}
    total_notes = {item["note"] for item in channel["totals"] if item["sku"] == "MEAL-001"}

    assert notes == {"熟凉面", "小葱少量"}
    assert total_notes == {"熟凉面", "小葱少量"}
    assert len([item for item in order["items"] if item["sku"] == "MEAL-001"]) == 2


def test_order_line_totals_keep_custom_meal_notes_separate():
    module = load_daily_order_module()
    rows = [
        {"采购渠道": "快驴", "门店": "银泰城店", "SKU": "MEAL-001", "品名": "工作餐（自主填写）", "单位": "份", "备注": "熟凉面", "数量": 1},
        {"采购渠道": "快驴", "门店": "银泰城店", "SKU": "MEAL-001", "品名": "工作餐（自主填写）", "单位": "份", "备注": "小葱少量", "数量": 1},
    ]

    totals = module._order_line_totals(rows)

    assert {item["备注"] for item in totals} == {"熟凉面", "小葱少量"}
    assert len(totals) == 2


def test_channel_status_update_only_touches_requested_month(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)

    june_path = write_order(submission_dir, "DO-JUN", "2026-06-15T10:00:00+08:00", 10, processed=False)
    may_path = write_order(submission_dir, "DO-MAY", "2026-05-31T10:00:00+08:00", 99, processed=False)

    client = TestClient(module.app)
    response = client.patch(
        "/daily-order/api/admin/channels/%E5%BF%AB%E9%A9%B4/status?month=2026-06&token=daily-order-admin",
        json={"status": "processed"},
    )

    assert response.status_code == 200
    assert response.json()["order_ids"] == ["DO-JUN"]
    assert json.loads(june_path.read_text(encoding="utf-8"))["processed_channels"] == ["快驴"]
    assert json.loads(may_path.read_text(encoding="utf-8"))["processed_channels"] == []


def test_daily_admin_summary_includes_beijing_orders(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    beijing_submission_dir = tmp_path / "beijing-submissions"
    submission_dir.mkdir()
    beijing_submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)
    monkeypatch.setattr(module, "BEIJING_SUBMISSION_DIR", beijing_submission_dir)

    write_order(submission_dir, "DO-JUN", "2026-06-15T10:00:00+08:00", 10, processed=False)
    write_order(beijing_submission_dir, "BJ-JUN", "2026-06-16T10:00:00+08:00", 6, processed=False, store_name="朝阳门店")

    client = TestClient(module.app)
    response = client.get("/daily-order/api/admin/summary?status=pending&month=2026-06&token=daily-order-admin")

    assert response.status_code == 200
    payload = response.json()
    assert payload["stats"]["order_count"] == 2
    assert [order["order_id"] for order in payload["orders"]] == ["BJ-JUN", "DO-JUN"]


def test_daily_channel_status_update_can_process_beijing_order(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    beijing_submission_dir = tmp_path / "beijing-submissions"
    submission_dir.mkdir()
    beijing_submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)
    monkeypatch.setattr(module, "BEIJING_SUBMISSION_DIR", beijing_submission_dir)

    beijing_path = write_order(
        beijing_submission_dir,
        "BJ-JUN",
        "2026-06-16T10:00:00+08:00",
        6,
        processed=False,
        store_name="朝阳门店",
    )

    client = TestClient(module.app)
    response = client.patch(
        "/daily-order/api/admin/channels/%E5%BF%AB%E9%A9%B4/status?month=2026-06&token=daily-order-admin",
        json={"status": "processed"},
    )

    assert response.status_code == 200
    assert response.json()["order_ids"] == ["BJ-JUN"]
    assert json.loads(beijing_path.read_text(encoding="utf-8"))["processed_channels"] == ["快驴"]


def test_public_store_order_history_requires_remembered_order_ids(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)

    write_order(submission_dir, "DO-KNOWN", "2026-06-15T10:00:00+08:00", 10)
    write_order(submission_dir, "DO-OTHER", "2026-06-15T11:00:00+08:00", 6)

    client = TestClient(module.app)
    response = client.get("/daily-order/api/orders?store_name=%E9%93%B6%E6%B3%B0%E5%9F%8E%E5%BA%97")
    assert response.status_code == 200
    assert response.json()["items"] == []

    response = client.get(
        "/daily-order/api/orders?store_name=%E9%93%B6%E6%B3%B0%E5%9F%8E%E5%BA%97&order_ids=DO-KNOWN"
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["order_id"] for item in items] == ["DO-KNOWN"]
    assert "client_host" not in items[0]
    assert items[0]["items"][0]["name"] == "洋葱"


def test_order_notification_only_contains_store_name_even_with_custom_prefix(monkeypatch):
    module = load_daily_order_module()
    monkeypatch.setenv("DAILY_ORDER_NOTIFY_MESSAGE", "有门店下单啦！")
    order = {
        "order_id": "DO-TEST",
        "store_name": "银泰城店",
        "submitted_at": "2026-07-01T10:30:00+08:00",
        "items": [
            {
                "purchase_channel": "快驴",
                "name": "西兰花",
                "spec": "",
                "quantity": 100,
                "unit": "件",
            }
        ],
    }

    message = module._order_message(order)

    assert message == "银泰城店下单了！"


def test_order_notification_uses_excel_group_without_order_details(monkeypatch):
    module = load_daily_order_module()
    monkeypatch.setenv("DAILY_ORDER_WECHAT_NOTIFY_WEBHOOK", "https://example.test/excel-group")
    monkeypatch.setenv("DAILY_ORDER_WECHAT_NOTIFY_TYPE", "wecom")
    monkeypatch.setenv("DAILY_ORDER_NOTIFY_WEBHOOK", "https://example.test/old-group")
    calls = []
    monkeypatch.setattr(module, "_send_notify_text", lambda *args: calls.append(args))

    order = {"store_name": "银泰城店", "items": [{"name": "秘密商品", "quantity": 10}]}
    module._notify_order(order)
    monkeypatch.delenv("DAILY_ORDER_NOTIFY_WEBHOOK")
    module._notify_order(order)

    assert calls == [("https://example.test/excel-group", "wecom", "银泰城店下单了！")] * 2


def test_order_notification_legacy_fallback_and_unconfigured_skip(monkeypatch):
    module = load_daily_order_module()
    monkeypatch.delenv("DAILY_ORDER_WECHAT_NOTIFY_WEBHOOK", raising=False)
    monkeypatch.delenv("DAILY_ORDER_WECHAT_NOTIFY_TYPE", raising=False)
    monkeypatch.setenv("DAILY_ORDER_NOTIFY_WEBHOOK", "https://example.test/legacy")
    monkeypatch.setenv("DAILY_ORDER_NOTIFY_TYPE", "wecom")
    calls = []
    monkeypatch.setattr(module, "_send_notify_text", lambda *args: calls.append(args))
    module._notify_order({"store_name": "金融城店"})
    monkeypatch.delenv("DAILY_ORDER_NOTIFY_WEBHOOK")
    module._notify_order({"store_name": "金融城店"})
    assert calls == [("https://example.test/legacy", "wecom", "金融城店下单了！")]


def test_order_lines_can_filter_by_exact_date(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)

    write_order(submission_dir, "DO-JULY-1", "2026-07-01T10:00:00+08:00", 10)
    write_order(submission_dir, "DO-JULY-2", "2026-07-02T10:00:00+08:00", 99)

    rows = module._order_line_rows(date="2026-07-01")

    assert [row["订单号"] for row in rows] == ["DO-JULY-1"]


def test_order_line_exports_use_configured_output_name():
    module = load_daily_order_module()
    row = module._order_line_row(
        {"order_id": "DO-RICE", "submitted_at": "2026-08-01T10:00:00+08:00", "store_name": "银泰城店"},
        {
            "sku": "CWXXX0005",
            "name": "大米",
            "output_name": "熊小小牛排饭-定制大米",
            "source": "同城物流配送",
            "purchase_channel": "大米群",
            "category": "粮油",
            "spec": "25kg/袋",
            "quantity": 2,
            "unit": "袋",
            "note": "",
        },
    )

    assert row["品名"] == "熊小小牛排饭-定制大米"


def test_order_lines_xlsx_endpoint_returns_excel_file(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)
    write_order(submission_dir, "DO-JULY-1", "2026-07-01T10:00:00+08:00", 10)

    client = TestClient(module.app)
    response = client.get("/daily-order/api/admin/order-lines.xlsx?date=2026-07-01&token=daily-order-admin")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert response.content.startswith(b"PK")
    assert b"xl/worksheets/sheet1.xml" in response.content


def test_daily_excel_send_uses_dedicated_wecom_message(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)
    monkeypatch.setenv("DAILY_ORDER_NOTIFY_WEBHOOK", "http://example.invalid/webhook")
    write_order(submission_dir, "DO-JULY-1", "2026-07-01T10:00:00+08:00", 10)
    calls = []
    monkeypatch.setattr(module, "_send_notify_text", lambda webhook, notify_type, text, extra_payload=None: calls.append((webhook, notify_type, text, extra_payload)) or True)

    result = module._send_daily_excel_link("2026-07-01")

    assert result["status"] == "sent"
    assert result["line_count"] == 1
    assert calls[0][1] == "wecom"
    assert "日配订货 Excel 已生成" in calls[0][2]
    assert "order-lines.xlsx" in calls[0][2]


def test_wechat_digest_send_does_not_attach_excel_link(tmp_path, monkeypatch):
    module = load_daily_order_module()
    submission_dir = tmp_path / "submissions"
    submission_dir.mkdir()
    monkeypatch.setattr(module, "SUBMISSION_DIR", submission_dir)
    monkeypatch.setenv("DAILY_ORDER_NOTIFY_WEBHOOK", "http://example.invalid/webhook")
    write_order(submission_dir, "DO-WECHAT", "2026-07-01T10:00:00+08:00", 2, store_name="银泰城店")
    path = next(submission_dir.glob("DO-WECHAT_*.json"))
    order = json.loads(path.read_text(encoding="utf-8"))
    order["items"][0]["purchase_channel"] = "大米群"
    order["items"][0]["name"] = "大米"
    order["items"][0]["unit"] = "袋"
    path.write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")
    calls = []
    monkeypatch.setattr(module, "_send_notify_text", lambda webhook, notify_type, text, extra_payload=None: calls.append(text) or True)

    client = TestClient(module.app)
    response = client.post("/daily-order/api/admin/wechat-digest/send?date=2026-07-01&token=daily-order-admin")

    assert response.status_code == 200
    payload = response.json()
    assert "excel" not in payload
    assert calls
    assert all("order-lines.xlsx" not in text for text in calls)


def test_submit_notifies_only_after_order_is_saved(tmp_path, monkeypatch):
    module = load_daily_order_module()
    monkeypatch.setattr(module, "SUBMISSION_DIR", tmp_path / "orders")
    monkeypatch.setattr(module, "ORDER_LINES_PATH", tmp_path / "lines.csv")
    monkeypatch.setattr(module, "_require_store_order_auth", lambda request: None)
    monkeypatch.setattr(module, "_notify_wechat_addon", lambda order: None)
    monkeypatch.setenv("DAILY_ORDER_WECHAT_NOTIFY_WEBHOOK", "https://example.test/excel-group")
    monkeypatch.setenv("DAILY_ORDER_WECHAT_NOTIFY_TYPE", "wecom")
    calls = []

    def capture(*args):
        assert list((tmp_path / "orders").glob("*.json"))
        assert (tmp_path / "lines.csv").exists()
        calls.append(args)

    monkeypatch.setattr(module, "_send_notify_text", capture)
    catalog = module._load_catalog()
    store = module._store_records(catalog)
    store_name = next(iter(store))
    product = next(item for item in catalog["items"] if module._is_orderable(item) and item["sku"] != "MEAL-001")
    client = TestClient(module.app)
    response = client.post("/daily-order/api/orders", json={"store_name": store_name, "items": []})
    assert response.status_code == 400
    assert calls == []
    response = client.post("/daily-order/api/orders", json={
        "store_name": store_name,
        "items": [{"sku": product["sku"], "quantity": max(1, module._to_number(product.get("min_quantity")))}],
    })
    assert response.status_code == 200
    assert calls == [("https://example.test/excel-group", "wecom", f"{store_name}下单了！")]


def test_repeat_order_same_day_is_labelled_addon_with_items():
    module = load_daily_order_module()
    order = {
        "store_name": "金融城店",
        "items": [
            {"sku": "MEAL-001", "name": "工作餐（自主填写）", "note": "火碱  钢丝球  创可贴", "quantity": 1, "unit": "份"},
            {"sku": "KL-001", "name": "洋葱", "quantity": 20.0, "unit": "斤"},
        ],
    }
    assert module._order_message(order) == "金融城店下单了！"
    assert module._order_message(order, repeat_today=True) == "金融城店补单了：工作餐（火碱、钢丝球、创可贴）、洋葱 20斤"


def test_submit_detects_second_order_of_day(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    module = load_daily_order_module()
    sent = []
    monkeypatch.setattr(module, "_notify_order", lambda order, repeat_today=False: sent.append(repeat_today))
    monkeypatch.setattr(module, "_notify_wechat_addon", lambda order: None)
    catalog = module._load_catalog(module.CATALOG_PATH)
    store = next(iter(module._store_records(catalog)))
    request = SimpleNamespace(client=None)
    payload = {"store_name": store, "items": [{"sku": "MEAL-001", "note": "测试", "quantity": 1}]}
    for _ in range(2):
        asyncio.run(module._submit_order(request, payload, module.CATALOG_PATH, tmp_path / "subs", tmp_path / "lines.csv", "DO", False))
    assert sent == [False, True]
