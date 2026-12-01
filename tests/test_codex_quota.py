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
SCRIPT = ROOT / "scripts" / "codex_quota.py"
NOW = 1_796_100_000.0
WEEK = 10080


def load():
    spec = importlib.util.spec_from_file_location("codex_quota_for_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class CodexQuotaTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.home = base / "codex"
        self.logs = base / "logs"
        self.logs.mkdir()
        self.m.CODEX_HOME = self.home
        self.m.STATE_PATH = base / "state.json"
        self.m.EXTRA_LOG_GLOBS = ((self.logs, "*.log"),)
        self.sent: list[str] = []
        orig = self.m.latest_rate_limits
        self.m.latest_rate_limits = lambda home=None, now=None: orig(self.home, now)

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, text):
        self.sent.append(text)
        return True

    def session(self, used, resets_in=86400, name="a"):
        folder = self.home / "sessions" / "2026" / "12" / "01"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"rollout-{name}.jsonl"
        event = {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": used, "window_minutes": WEEK, "resets_at": NOW + resets_in},
            "secondary": None}}}
        path.write_text(json.dumps({"type": "session_meta"}) + "\n" + json.dumps(event) + "\n", encoding="utf-8")
        os.utime(path, (NOW - 60, NOW - 60))

    def check(self, **kw):
        return self.m.check(now=NOW, send=self.send, **kw)

    def test_below_threshold_is_silent(self):
        self.session(23)
        self.check()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.m.gate(now=NOW), 0)

    def test_each_level_notified_once(self):
        self.session(82)
        self.check(); self.check()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("额度提醒", self.sent[0])
        self.assertIn("每周额度已用 82%", self.sent[0])
        self.session(93)
        self.check(); self.check()
        self.assertEqual(len(self.sent), 2)
        self.assertIn("快用完", self.sent[1])

    def test_exhausted_notifies_and_gates(self):
        self.session(100)
        self.check()
        self.assertIn("已用完", self.sent[-1])
        self.assertEqual(self.m.gate(now=NOW), self.m.GATE_EXIT)
        self.assertEqual(self.m.gate(now=NOW + 2 * 86400), 0)  # 重置后放行

    def test_expired_window_counts_as_reset(self):
        self.session(100, resets_in=-60)
        self.check()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.m.gate(now=NOW), 0)

    def test_run_log_limit_error_notifies_once(self):
        self.session(40)
        log = self.logs / "2026-12-01-120000-auto.log"
        log.write_text("ERROR: You've hit your usage limit. Visit https://chatgpt.com/settings/usage\n", encoding="utf-8")
        self.check(log=log)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("已用完", self.sent[0])
        self.assertEqual(self.m.gate(now=NOW), self.m.GATE_EXIT)
        self.check()  # 定时检查再看到同一份日志，不重复提醒
        self.assertEqual(len(self.sent), 1)

    def test_normal_log_is_ignored(self):
        self.session(40)
        log = self.logs / "ok.log"
        log.write_text("codex\n处理完成\ntokens used\n1,234\n", encoding="utf-8")
        os.utime(log, (NOW - 10, NOW - 10))
        self.check()
        self.assertEqual(self.sent, [])

    def test_no_session_data_is_silent(self):
        self.check()
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
