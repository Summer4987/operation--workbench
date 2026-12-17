import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import eleme_roi_review as roi


class ReviewTests(unittest.TestCase):
    at = datetime(2026, 12, 12, 21, 5, tzinfo=roi.TZ)
    text = """熊小小牛排饭POKEBEAR(万松园店)
实时数据
更新于 12-12 21:03
进店提升数
60次
昨日全天135次
推广消费
75.47元
昨日全天162.67元"""

    def test_periods(self):
        today, last = roi.promotion(self.text, "万松园", self.at)
        self.assertEqual((today["promo_visits"], today["spend"]), (60, 75.47))
        self.assertEqual((last["promo_visits"], last["spend"]), (135, 162.67))
        self.assertEqual(roi.estimate(dict(today, spend=0, conversion_rate=.2, orders=5, income=100))["status"], "no_spend")

    def test_reject(self):
        for store, text in [("光谷", self.text), ("万松园", self.text.replace("21:03", "20:03")),
                            ("万松园", self.text.replace("12-12", "12-11")), ("万松园", self.text.replace("60次", "-"))]:
            with self.assertRaises(ValueError):
                roi.promotion(text, store, self.at)

    def test_stale_modal(self):
        values = roi.promotion(self.text, "万松园", self.at)
        reports = {"2026-12-12": {"cost": 75.47, "click": 60}, "2026-12-11": {"cost": 162.67, "click": 135}}
        self.assertTrue(roi.matches(values, reports, self.at.date()))
        reports["2026-12-11"]["click"] = 107
        self.assertFalse(roi.matches(values, reports, self.at.date()))
        self.assertFalse(roi.matches(values, {}, self.at.date()))

    def test_paused_store_not_counted_as_failed(self):
        paused_missing = roi.estimate(dict(store="丽泽", paused=True, conversion_rate=.2, orders=10, income=300))
        self.assertEqual(paused_missing["status"], "paused")
        paused_zero = roi.estimate(dict(store="望京", paused=True, spend=0, promo_visits=0, conversion_rate=.2, orders=10, income=300))
        self.assertEqual(paused_zero["status"], "paused")
        # If a store marked paused still has real spend and complete metrics, compute normally.
        paused_active = roi.estimate(dict(store="滨江", paused=True, spend=100, promo_visits=50, conversion_rate=.2, orders=50, income=1500))
        self.assertEqual(paused_active["status"], "ok")
        summary = roi.summarize([paused_missing, paused_zero, paused_active])
        self.assertEqual(summary["failed_count"], 0)
        self.assertEqual(summary["paused_count"], 2)
        self.assertEqual(summary["success_count"], 1)
