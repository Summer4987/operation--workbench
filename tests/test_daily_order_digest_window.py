import importlib.util
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CST = timezone(timedelta(hours=8))


def load_window():
    # Load only the pure window() helper without importing the app package.
    source = (ROOT / "inventory-board/app/daily_order_digest.py").read_text("utf-8")
    start = source.index("def window(")
    end = source.index("def _orders(")
    namespace = {"datetime": datetime, "timedelta": timedelta}
    exec("from __future__ import annotations\n" + source[start:end], namespace)
    return namespace["window"]


class DigestWindowTests(unittest.TestCase):
    def test_run_at_1530_covers_previous_24h(self):
        window = load_window()
        start, end = window(datetime(2026, 12, 2, 15, 30, 0, tzinfo=CST))
        self.assertEqual(end, datetime(2026, 12, 2, 15, 30, tzinfo=CST))
        self.assertEqual(start, datetime(2026, 12, 1, 15, 30, tzinfo=CST))

    def test_before_1530_uses_yesterdays_window(self):
        window = load_window()
        start, end = window(datetime(2026, 12, 2, 15, 29, tzinfo=CST))
        self.assertEqual(end, datetime(2026, 12, 1, 15, 30, tzinfo=CST))
        self.assertEqual(start, datetime(2026, 11, 30, 15, 30, tzinfo=CST))


    def test_early_service_start_does_not_send_previous_digest(self):
        spec = importlib.util.spec_from_file_location("entry", ROOT / "inventory-board/scripts/send_daily_order_digest.py")
        entry = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entry)
        entry.datetime = types.SimpleNamespace(now=lambda tz: datetime(2026, 12, 16, 15, 29, 59, tzinfo=tz))
        entry.service = lambda prop: self.fail("early run accessed service")
        entry.main()


if __name__ == "__main__":
    unittest.main()
