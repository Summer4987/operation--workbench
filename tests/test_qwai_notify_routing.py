import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(app):
    spec = importlib.util.spec_from_file_location(f"qwai_notify_{app.replace('-', '_')}", ROOT / app / "app" / "qwai_notify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ENV = {"QWAI_NOTIFY_URL": "http://127.0.0.1:28877", "QWAI_NOTIFY_TOKEN": "t", "QWAI_NOTIFY_TARGET": "订单通知⚠️"}


class QwaiNotifyRoutingTests(unittest.TestCase):
    def test_copies_are_identical(self):
        self.assertEqual((ROOT / "daily-order/app/qwai_notify.py").read_bytes(), (ROOT / "inventory-board/app/qwai_notify.py").read_bytes())

    def test_disabled_keeps_legacy_and_never_posts(self):
        q = load("daily-order")
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(q, "_post") as post:
            self.assertFalse(q.enabled())
            self.assertTrue(q.keep_legacy("store_order"))
            self.assertFalse(q.send_text("store_order", "x"))
            post.assert_not_called()

    def test_backup_kinds_keep_old_group_others_move(self):
        q = load("inventory-board")
        with mock.patch.dict(os.environ, ENV, clear=True):
            for kind in ("daily_order_submit", "wechat_group_order", "wechat_addon_order", "wechat_daily_digest"):
                self.assertTrue(q.keep_legacy(kind), kind)
            for kind in ("store_order", "inventory_warning", "daily_order_excel"):
                self.assertFalse(q.keep_legacy(kind), kind)

    def test_relay_failure_is_reported_as_false(self):
        q = load("daily-order")
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(q, "_post", side_effect=OSError("down")):
            self.assertFalse(q.send_text("store_order", "x"))
            self.assertFalse(q.send_file("daily_order_submit", "https://h/f.xlsx", "f.xlsx"))

    def test_payload_targets_configured_group(self):
        q = load("daily-order")
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(q, "_post", return_value=True) as post:
            self.assertTrue(q.send_file("daily_order_submit", "https://h/f.xlsx", "f.xlsx"))
            payload = post.call_args.args[0]
            self.assertEqual(payload["target"], "订单通知⚠️")
            self.assertEqual(payload["file_name"], "f.xlsx")


if __name__ == "__main__":
    unittest.main()


def test_warehouse_only_accepts_scheduled_excel():
    q = load("inventory-board")
    name = "熊小小订单模板_20261218_1530.xlsx"
    with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(q, "_post", return_value=True) as post:
        assert not q.send_text("daily_order_digest", "summary")
        assert not q.send_file("daily_order_digest", "https://h/file", "order.xlsx")
        assert q.send_file("daily_order_digest", "https://h/file", name)
        post.assert_called_once_with({"target": "熊小小牛排饭-易代仓仓储配送群",
                                      "kind": "daily_order_digest", "file_url": "https://h/file", "file_name": name})
        assert q.send_text("daily_order_submit", "order")
        assert post.call_args.args[0]["target"] == "订单通知⚠️"
        os.environ["QWAI_NOTIFY_TARGET"] = q.WAREHOUSE_GROUP
        assert not q.send_text("daily_order_submit", "order")
        assert not q.send_file("other", "https://h/file", name)
