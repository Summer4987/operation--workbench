from datetime import datetime
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_tabs as tabs
import memory_guard as mg  # noqa: E402


def proc(pid, name, mb, path=None):
    return {"pid": pid, "uid": 501, "mine": True, "mb": mb, "name": name, "path": path or "/x/" + name}


class MemoryGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.patches = [
            mock.patch.object(mg, "STATE_PATH", tmp / "state.json"),
            mock.patch.object(mg, "LOG_DIR", tmp / "logs"),
            mock.patch.object(mg, "safe_scan", return_value={"count": 1, "deferred": []}),
            mock.patch.object(mg, "terminate", return_value=True),
            mock.patch.object(mg, "cleanup_chrome", return_value="已清理 Chrome 重复标签页"),
            mock.patch.object(mg, "restart_longxia", return_value="已重启龙虾店长"),
        ]
        for p in self.patches:
            p.start()
        self.sent = []
        self.patches.append(mock.patch.object(mg, "notify", side_effect=lambda text, dry: self.sent.append(text) or True))
        self.patches[-1].start()
        self.now = datetime(2026, 12, 13, 10).timestamp()
        self.patches.append(mock.patch.object(mg.time, "time", side_effect=lambda: self.now))
        self.patches[-1].start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def tick(self, metrics, procs):
        with mock.patch.object(mg, "read_metrics", return_value=metrics), \
             mock.patch.object(mg, "read_processes", return_value=procs):
            mg.run(dry_run=False)
        self.now += 60

    warn = {"level": 2, "free_pct": 49, "swap_used_mb": 620, "swapfiles": 2}
    ok = dict(warn, level=1)

    def test_schedule(self):
        for i, (h, m) in enumerate([(8, 0), (14, 0), (21, 45)], 1):
            self.now = datetime(2026, 12, 13, h, m).timestamp() - 60
            self.tick(self.ok, [])
            self.assertEqual(mg.safe_scan.call_count, i - 1)
            self.tick(self.ok, [])
            self.tick(self.ok, [])
            self.assertEqual(mg.safe_scan.call_count, i)
        self.assertFalse(self.sent)

    def test_warn_once_and_reset(self):
        for _ in range(10):
            self.tick(self.warn, [])
        mg.safe_scan.assert_not_called()
        for _ in range(15):
            self.tick(self.warn, [])
        mg.safe_scan.assert_called_once()
        self.assertFalse(self.sent)
        for _ in range(5):
            self.tick(self.warn, [])
        self.assertEqual(len(self.sent), 1)
        self.tick(self.ok, [])
        self.assertNotIn("warn_since", mg.load_state())
        for _ in range(11):
            self.tick(self.warn, [])
        self.assertEqual(mg.safe_scan.call_count, 2)
        mg.restart_longxia.assert_not_called()
        mg.terminate.assert_not_called()

    def test_short_warn_and_gap(self):
        for _ in range(9):
            self.tick(self.warn, [])
        self.tick(self.ok, [])
        self.tick(self.warn, [])
        self.now += 700
        self.tick(self.warn, [])
        mg.safe_scan.assert_not_called()

    def test_overlap_and_defer(self):
        self.now = datetime(2026, 12, 13, 13, 50).timestamp()
        mg.safe_scan.side_effect = [{"count": 0, "deferred": ["busy"]}, {"count": 0, "deferred": []}]
        for _ in range(26):
            self.tick(self.warn, [])
        self.assertEqual(mg.safe_scan.call_count, 2)
        self.assertFalse(self.sent)
        self.tick(self.warn, [])
        self.assertEqual(len(self.sent), 1)

    def test_busy_fallback(self):
        mg.safe_scan.return_value = {"count": 0, "deferred": ["busy"]}
        for _ in range(27):
            self.tick(self.warn, [])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("暂缓", self.sent[0])

    def test_preserve_pages(self):
        def page(tid, url, title=""):
            return dict(type="page", id=tid, url=url, title=title)
        url = "https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/bizdata/business"
        items = [page(1, url), page(2, "https://other.example"), page(3, "about:blank"),
                 page(4, url), page(5, url+"?shop=2"), page(6, "https://r.ele.me/doujin-isv-manage"),
                 page(7, "https://waimaieapp.meituan.com/bizdata_pc/report/download")]
        self.assertEqual(tabs.candidates(items), [3, 4, 7])
        self.assertEqual(tabs.candidates(items + [page(8, url, "安全验证")]), [])
        self.assertEqual(tabs.candidates([page(1, "about:blank")]), [])

    def test_classify(self):
        self.assertEqual(mg.classify({"level": 4, "free_pct": 50, "swap_used_mb": 0}), "danger")
        self.assertEqual(mg.classify({"level": 1, "free_pct": 10, "swap_used_mb": 0}), "danger")
        self.assertEqual(mg.classify({"level": 1, "free_pct": 20, "swap_used_mb": 0}), "warn")
        self.assertEqual(mg.classify({"level": 1, "free_pct": 60, "swap_used_mb": 100}), "ok")

    def test_huge_video_decoder_is_killed_immediately(self):
        ok = {"level": 1, "free_pct": 60, "swap_used_mb": 0, "swapfiles": 0}
        self.tick(ok, [proc(1, "VTDecoderXPCService", 4000)])
        mg.terminate.assert_called_once()
        self.assertEqual(len(self.sent), 1)

    def test_longxia_never_restarted_in_promotion_hours(self):
        bad = {"level": 4, "free_pct": 5, "swap_used_mb": 9000, "swapfiles": 20}
        procs = [proc(2, "龙虾店长16店测试", 2600, "/Applications/龙虾店长16店测试.app/x")]
        with mock.patch.object(mg, "in_fleet_window", return_value=True):
            for _ in range(12):
                self.tick(bad, procs)
        mg.restart_longxia.assert_not_called()
        self.assertTrue(any("需要人工" in t for t in self.sent))

    def test_escalation_and_recovery(self):
        bad = {"level": 4, "free_pct": 5, "swap_used_mb": 9000, "swapfiles": 20}
        procs = [proc(2, "龙虾店长16店测试", 2600, "/Applications/龙虾店长16店测试.app/x"), proc(3, "mediaanalysisd", 300)]
        self.enter_off_hours = mock.patch.object(mg, "in_fleet_window", return_value=False)
        self.enter_off_hours.start()
        self.addCleanup(self.enter_off_hours.stop)
        for _ in range(3):
            self.tick(bad, procs)
        mg.cleanup_chrome.assert_not_called()  # 只持续 2 分钟，不动作
        self.tick(bad, procs)
        mg.cleanup_chrome.assert_called_once()
        mg.restart_longxia.assert_not_called()
        for _ in range(3):
            self.tick(bad, procs)
        mg.restart_longxia.assert_called_once()
        for _ in range(3):
            self.tick(bad, procs)
        self.assertTrue(any("需要人工" in t for t in self.sent))
        ok = {"level": 1, "free_pct": 60, "swap_used_mb": 0, "swapfiles": 0}
        for _ in range(7):
            self.tick(ok, procs)
        self.assertIn("已恢复正常", self.sent[-1])
        self.assertNotIn("step", mg.load_state())


if __name__ == "__main__":
    unittest.main()
