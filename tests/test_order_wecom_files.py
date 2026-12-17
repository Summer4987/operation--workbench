import io
import json

import pytest
from openpyxl import Workbook, load_workbook

from test_store_order_auth_gate import load_inventory_module


WEBHOOK = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test-only"


def excel_file(tmp_path):
    path = tmp_path / "银泰城店_日配订货.xlsx"
    book = Workbook()
    book.active.append(["门店", "商品", "数量"])
    book.active.append(["银泰城店", "冷冻牛排", 6])
    book.save(path)
    book.close()
    return path


def response(payload):
    return io.BytesIO(json.dumps(payload).encode())


def test_wecom_helper_uploads_original_excel_without_text(tmp_path, monkeypatch):
    module = load_inventory_module()
    path = excel_file(tmp_path)
    original = path.read_bytes()
    calls = []

    def send(req, **kwargs):
        calls.append(req)
        if "upload_media" in req.full_url:
            return response({"errcode": 0, "media_id": "uploaded-order"})
        return response({"errcode": 0, "errmsg": "ok"})

    monkeypatch.setattr(module.url_request, "urlopen", send)
    module.wecom_files.send_excel(WEBHOOK, path)
    assert len(calls) == 2
    assert "upload_media" in calls[0].full_url
    # Extract exactly the uploaded attachment and compare all original bytes.
    uploaded = calls[0].data.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
    assert uploaded == original
    book = load_workbook(io.BytesIO(uploaded))
    assert book.active["A2"].value == "银泰城店"
    assert book.active["B2"].value == "冷冻牛排"
    assert book.active["C2"].value == 6
    book.close()
    assert json.loads(calls[1].data) == {"msgtype": "file", "file": {"media_id": "uploaded-order"}}
    assert path.read_bytes() == original


@pytest.mark.parametrize("reply", [{"errcode": 40058}, {"errcode": 0}])
def test_upload_failure_never_sends_a_fake_attachment(tmp_path, monkeypatch, reply):
    helper = load_inventory_module().wecom_files
    calls = []

    def send(req, **kwargs):
        calls.append(req)
        return response(reply)

    monkeypatch.setattr(helper.request, "urlopen", send)
    with pytest.raises(ValueError):
        helper.send_excel(WEBHOOK, excel_file(tmp_path))
    assert len(calls) == 1


def test_non_excel_content_is_rejected_before_upload(tmp_path, monkeypatch):
    helper = load_inventory_module().wecom_files
    path = tmp_path / "假的Excel.xlsx"
    path.write_text("这只是一个链接，不是Excel", encoding="utf-8")
    monkeypatch.setattr(helper.request, "urlopen", lambda *a, **k: pytest.fail("must not upload"))
    with pytest.raises(Exception):
        helper.send_excel(WEBHOOK, path)


def test_file_api_error_is_not_reported_as_success(tmp_path, monkeypatch):
    helper = load_inventory_module().wecom_files
    replies = iter([{"errcode": 0, "media_id": "test"}, {"errcode": 45009}])
    monkeypatch.setattr(helper.request, "urlopen", lambda *a, **k: response(next(replies)))
    with pytest.raises(ValueError, match="45009"):
        helper.send_excel(WEBHOOK, excel_file(tmp_path))


def test_digest_without_file_stays_silent(monkeypatch):
    module = load_inventory_module()
    monkeypatch.setenv("ORDER_NOTIFY_TYPE", "wecom")
    monkeypatch.setenv("ORDER_NOTIFY_WEBHOOK", WEBHOOK)
    monkeypatch.setattr(module, "_write_order_notify_log", lambda *args: None)
    monkeypatch.setattr(module.daily_order_digest, "build", lambda now: {"status": "empty", "orders": 0})
    def unexpected(*args, **kwargs):
        pytest.fail("empty digest must not send anything")
    monkeypatch.setattr(module.qwai_notify, "send_text", unexpected)
    monkeypatch.setattr(module.qwai_notify, "send_file", unexpected)
    monkeypatch.setattr(module.url_request, "urlopen", unexpected)
    assert module.send_daily_order_digest()["status"] == "empty"


@pytest.mark.parametrize("queued", [True, False])
def test_digest_only_one_file_request_even_if_receipt_unknown(monkeypatch, queued):
    module = load_inventory_module()
    name = "熊小小订单模板_20261218_1530.xlsx"
    monkeypatch.setenv("ORDER_NOTIFY_TYPE", "wecom")
    monkeypatch.setenv("ORDER_NOTIFY_WEBHOOK", WEBHOOK)
    monkeypatch.setenv("ORDER_PUBLIC_BASE_URL", "https://example.test")
    monkeypatch.setattr(module, "_signed_order_file_download_path", lambda name: "/signed")
    monkeypatch.setattr(module, "_write_order_notify_log", lambda *args: None)
    monkeypatch.setattr(module.daily_order_digest, "build", lambda now: {
        "status": "ready", "orders": 5, "filename": name, "text": "订单明细"})
    calls = []
    monkeypatch.setattr(module.qwai_notify, "send_text", lambda *args: pytest.fail("no text"))
    monkeypatch.setattr(module.url_request, "urlopen", lambda *args, **kw: pytest.fail("no backup"))
    monkeypatch.setattr(module.qwai_notify, "send_file", lambda *args: calls.append(args) or queued)
    assert module.send_daily_order_digest()["robot"] is queued
    assert calls == [("daily_order_digest", "https://example.test/signed", name)]


@pytest.mark.parametrize("queued", [True, False])
def test_order_details_internal_only_even_if_relay_unavailable(monkeypatch, queued):
    from datetime import datetime
    from types import SimpleNamespace
    module = load_inventory_module()
    monkeypatch.setenv("ORDER_NOTIFY_TYPE", "wecom")
    monkeypatch.setenv("ORDER_NOTIFY_WEBHOOK", WEBHOOK)
    calls = []
    monkeypatch.setattr(module, "_write_order_notify_log", lambda *args: None)
    monkeypatch.setattr(module.qwai_notify, "send_text", lambda *args: calls.append(args) or queued)
    monkeypatch.setattr(module.qwai_notify, "keep_legacy", lambda kind: True)
    monkeypatch.setattr(module.url_request, "urlopen", lambda *args, **kw: pytest.fail("no webhook"))
    monkeypatch.setattr(module, "datetime", SimpleNamespace(now=lambda tz: datetime(2026, 12, 18, tzinfo=tz)))
    module._notify_order_submit({}, "order.xlsx", "https://example.test/file")
    assert len(calls) == 1 and calls[0][0] == "daily_order_submit"
    assert "https://example.test/file" in calls[0][1]
