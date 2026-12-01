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
    def test_run_at_1500_covers_previous_24h(self):
        window = load_window()
        start, end = window(datetime(2026, 12, 2, 15, 0, 5, tzinfo=CST))
        self.assertEqual(end, datetime(2026, 12, 2, 15, 0, tzinfo=CST))
        self.assertEqual(start, datetime(2026, 12, 1, 15, 0, tzinfo=CST))

    def test_before_1500_uses_yesterdays_window(self):
        window = load_window()
        start, end = window(datetime(2026, 12, 2, 9, 0, tzinfo=CST))
        self.assertEqual(end, datetime(2026, 12, 1, 15, 0, tzinfo=CST))
        self.assertEqual(start, datetime(2026, 11, 30, 15, 0, tzinfo=CST))


if __name__ == "__main__":
    unittest.main()
