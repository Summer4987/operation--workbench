#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("eleme_browser_lock_for_test", ROOT / "scripts" / "eleme_browser_lock.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class BrowserLockTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.m.LOCK_ROOT = Path(self.tmp.name)
        os.environ.pop("ELEME_BROWSER_LOCK_HELD", None)

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("ELEME_BROWSER_LOCK_HELD", None)

    def test_exclusive_and_released(self):
        with self.m.browser_lock("9223", "调价"):
            self.assertEqual(self.m.current_owner("9223")["owner"], "调价")
            self.assertEqual(os.environ["ELEME_BROWSER_LOCK_HELD"], "9223")
            with self.m.browser_lock("9223", "嵌套子任务"):  # 已持有：直接放行
                pass
        self.assertFalse((self.m.LOCK_ROOT / "9223.lock").exists())
        self.assertEqual(os.environ.get("ELEME_BROWSER_LOCK_HELD"), "")

    def test_busy_times_out(self):
        lock = self.m.LOCK_ROOT / "9223.lock"
        lock.mkdir()
        (lock / "owner.json").write_text(json.dumps({"pid": os.getppid(), "owner": "别的任务", "at": time.time()}))
        with self.assertRaises(TimeoutError) as ctx:
            with self.m.browser_lock("9223", "调价", wait_seconds=0):
                pass
        self.assertIn("别的任务", str(ctx.exception))

    def test_dead_owner_is_reclaimed(self):
        lock = self.m.LOCK_ROOT / "9223.lock"
        lock.mkdir()
        (lock / "owner.json").write_text(json.dumps({"pid": 999999, "owner": "已退出", "at": time.time()}))
        with self.m.browser_lock("9223", "调价", wait_seconds=0):
            self.assertEqual(self.m.current_owner("9223")["owner"], "调价")

    def test_other_port_independent(self):
        with self.m.browser_lock("9223", "调价"):
            with self.m.browser_lock("9222", "预算", wait_seconds=0):
                pass


if __name__ == "__main__":
    unittest.main()
