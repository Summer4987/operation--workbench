import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch

import brief
import ops_notify
import store


def _seed_inbox(root: Path, scan_id: str, stamp: str, summary: dict, chats=None):
    with sqlite3.connect(root / "inbox.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY, stamp TEXT, record TEXT)")
        record = {"stamp": stamp, "chats": chats or [], "summary": summary}
        db.execute(
            "INSERT OR IGNORE INTO scans VALUES(?,?,?)",
            (scan_id, stamp, json.dumps(record, ensure_ascii=False)),
        )


class BriefTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_condense_and_noise_filter(self):
        scan_date = dt.date(2026, 12, 15)
        summary = {
            "todos": [
                {
                    "source": "熊小小牛排饭---嘉禾米业送货群",
                    "task": "回复嘉禾米业赵庆丰：明天哪个店送米",
                    "deadline": "明天",
                },
                {
                    "source": "王龙辉",
                    "task": "分享门店监控给王龙辉",
                    "deadline": "尽快",
                },
                {
                    "source": "熊小小助手 熊小小",
                    "task": "核对清河美团单均实收下降原因",
                    "deadline": "明天",
                },
                {
                    "source": "订单通知！",
                    "task": "跟进仓库库存预警SKU补货",
                    "deadline": "尽快",
                },
            ],
            "replies": [
                {
                    "who": "熊小小-成都区域&",
                    "summary": "对方问寿司汁是否缺货（保利的人说寿司汁不是零吗），我方回“有呀”，对方说“啊 找再问问”，尚未确认结果。",
                }
            ],
        }
        added = store.ingest_summary("scan1", "2026-12-15 21:46", summary, root=self.root)
        # 熊小小助手 should be filtered out -> 3 todos + 1 reply = 4 candidates
        self.assertEqual(len(added), 4)
        titles = [x["title"] for x in added]
        self.assertIn("回复嘉禾米业赵庆丰：12月16日哪个店送米", titles)
        self.assertIn("分享门店监控给王龙辉", titles)
        self.assertIn("跟进仓库库存预警SKU补货（订单通知）", titles)
        self.assertIn("回复成都区域：确认寿司汁是否缺货", titles)
        self.assertTrue(all("熊小小助手" not in t for t in titles))
        # Re-ingesting same scan adds nothing
        self.assertEqual(store.ingest_summary("scan1", "2026-12-15 21:46", summary, root=self.root), [])

    def test_unconfirmed_wechat_not_in_todo_until_confirmed(self):
        today = dt.date(2026, 12, 16)
        _seed_inbox(
            self.root,
            "scan-a",
            "2026-12-15 21:46",
            {
                "todos": [
                    {"source": "王龙辉", "task": "处理王龙辉客诉问题", "deadline": "明天"},
                    {"source": "王龙辉", "task": "分享门店监控给王龙辉", "deadline": "尽快"},
                    {"source": "订单通知！", "task": "跟进库存补货", "deadline": "尽快"},
                ],
                "replies": [],
            },
        )
        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            before = brief.answer("今天有什么待办", today, root=self.root)
        self.assertIn("今天暂无已确认待办", before)
        self.assertNotIn("处理王龙辉客诉问题", before)
        self.assertIn("另有 3 条微信候选未确认，回复「核对」查看", before)

        # Trigger review
        review = brief.answer("核对", today, root=self.root)
        self.assertIn("1. 处理王龙辉客诉问题", review)
        self.assertIn("2. 分享门店监控给王龙辉", review)
        self.assertIn("3. 跟进库存补货（订单通知）", review)

        # Mixed natural-language triage
        reply = brief.answer("留 1，2 已完成，其余忽略", today, root=self.root)
        self.assertIn("加入待办（1）", reply)
        self.assertIn("已完成（1）", reply)
        self.assertIn("已忽略（1）", reply)
        self.assertIn("已全部核对完成", reply)

        # Now 10:00 / todo query includes ONLY confirmed item 1
        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            after = brief.answer("今天有什么待办", today, root=self.root)
        self.assertIn("✅ 微信待办", after)
        self.assertIn("1. 处理王龙辉客诉问题", after)
        self.assertNotIn("分享门店监控", after)
        self.assertNotIn("跟进库存补货", after)
        self.assertNotIn("微信候选未确认", after)

        # Complete item 1 from the todo list
        done_reply = brief.answer("完成 1", today, root=self.root)
        self.assertIn("已完成（1）", done_reply)
        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            final = brief.answer("今天有什么待办", today, root=self.root)
        self.assertIn("今天暂无已确认待办", final)

    def test_jimi_condense_dedupe_no_casual_speech_and_done(self):
        today = dt.date(2026, 12, 16)

        def samples(_h, scene, *_args):
            if scene == "transcripts":
                return [
                    {"date": "2026-12-15", "text": "明天上午10点提醒我处理金融城的手机电池。"},
                    {"date": "2026-12-15", "text": "设置一个提醒事项明天上午10点处理金融城的手机电池问题。"},
                    {"date": "2026-12-15", "text": "你就那天感冒了要不明天别去了。"},
                    {"date": "2026-12-15", "text": "明天去山姆就不能去海霸王了吧。"},
                ]
            return []

        with patch.object(brief.memo, "connect", return_value={}), patch.object(
            brief.memo, "fetch", side_effect=samples
        ), patch.object(brief, "hub", side_effect=AssertionError("hub should not be called for personal todo")):
            text = brief.answer("今天有什么待办", today, root=self.root)

        self.assertIn("📌 极米提醒", text)
        self.assertIn("1. 10:00 处理金融城的手机电池", text)
        self.assertEqual(text.count("手机电池"), 1)
        self.assertNotIn("感冒", text)
        self.assertNotIn("海霸王", text)

        # Cleanliness through notify_text.clean preserves structure
        cleaned = ops_notify.notify_text.clean(text)
        self.assertIn("📌 极米提醒", cleaned)
        self.assertIn("1. 10:00 处理金融城的手机电池", cleaned)

        # Marking Jimi reminder done suppresses it next time
        brief.answer("1 完成了", today, root=self.root)
        with patch.object(brief.memo, "connect", return_value={}), patch.object(
            brief.memo, "fetch", side_effect=samples
        ):
            text2 = brief.answer("今天有什么待办", today, root=self.root)
        self.assertNotIn("手机电池", text2)

    def test_unpunctuated_and_range_triage_parsing(self):
        cmd = store.parse_triage_command("1保留 2完成 3忽略")
        self.assertEqual(cmd["ops"], [("confirmed", [1]), ("done", [2]), ("ignored", [3])])

        cmd2 = store.parse_triage_command("只留 1-2")
        self.assertEqual(cmd2["ops"], [("confirmed", [1, 2])])
        self.assertEqual(cmd2["remainder_action"], "ignored")

        cmd3 = store.parse_triage_command("一、三还没完成，二搞定了")
        self.assertEqual(cmd3["ops"], [("confirmed", [1, 3]), ("done", [2])])

        # Questions must NOT parse as triage mutations
        self.assertIsNone(store.parse_triage_command("明天3点要做什么？"))

    def test_private_and_single_submission(self):
        with patch("ops_wechat.submit", return_value=False), patch("ops_notify.group_fallback") as group:
            self.assertFalse(ops_notify.private_todo("今日待办", None))
            group.assert_not_called()

        with patch.object(brief, "answer", return_value="今日事项"), patch("time.sleep"), patch(
            "ops_notify.private_todo", return_value=True
        ) as send, patch("ops_wechat.reconcile"):
            brief.push(dt.datetime(2026, 12, 16, 9, 59), root=self.root)
            send.assert_not_called()
            brief.push(dt.datetime(2026, 12, 16, 10, 0), root=self.root)
            brief.push(dt.datetime(2026, 12, 16, 10, 1), root=self.root)
            send.assert_called_once()

    def test_sync_receive_triggers_review_only_on_new_candidates(self):
        import io
        import sync

        payload = json.dumps(
            {
                "stamp": "2026-12-16 21:30",
                "chats": [],
                "summary": {
                    "todos": [{"source": "王龙辉", "task": "确认活动海报", "deadline": "明天"}],
                    "replies": [],
                },
            },
            ensure_ascii=False,
        )
        with patch.object(sync, "ROOT", self.root), patch.object(
            brief, "push_review", return_value=True
        ) as push_rev:
            out1 = io.StringIO()
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", out1):
                sync.receive()
            self.assertEqual(len(out1.getvalue().strip()), 64)
            push_rev.assert_called_once()

            # Re-sending identical payload should not push review again
            out2 = io.StringIO()
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", out2):
                sync.receive()
            self.assertEqual(out2.getvalue().strip(), out1.getvalue().strip())
            push_rev.assert_called_once()

    def test_macbook_reviewed_decisions_skip_wechat_review_push(self):
        import io
        import sync

        today = dt.date(2026, 12, 16)
        payload = json.dumps(
            {
                "stamp": "2026-12-16 11:00",
                "chats": [],
                "summary": {
                    "reviewed_on_mac": True,
                    "decisions": [
                        {
                            "kind": "wechat_todo",
                            "source": "王龙辉",
                            "title": "确认活动海报终稿",
                            "raw_source": "王龙辉",
                            "raw_task": "确认活动海报",
                            "due_date": "2026-12-16",
                            "status": "confirmed",
                        },
                        {
                            "kind": "wechat_todo",
                            "source": "订单通知",
                            "title": "库存补货（订单通知）",
                            "raw_source": "订单通知！",
                            "raw_task": "库存补货",
                            "due_date": "",
                            "status": "done",
                        },
                        {
                            "kind": "wechat_reply",
                            "source": "成都区域",
                            "title": "回复成都区域：确认寿司汁",
                            "raw_source": "熊小小-成都区域&",
                            "raw_task": "对方问寿司汁",
                            "due_date": "",
                            "status": "ignored",
                        },
                    ],
                },
            },
            ensure_ascii=False,
        )
        with patch.object(sync, "ROOT", self.root), patch.object(
            brief, "push_review", return_value=True
        ) as push_rev:
            out = io.StringIO()
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", out):
                sync.receive()
            self.assertEqual(len(out.getvalue().strip()), 64)
            # Already reviewed on MacBook -> must NOT spam WeChat with review prompt
            push_rev.assert_not_called()

        with patch.object(brief.memo, "connect", return_value={}), patch.object(
            brief.memo, "fetch", return_value=[]
        ):
            text = brief.answer("今天有什么待办", today, root=self.root)
        self.assertIn("1. 确认活动海报终稿", text)
        self.assertNotIn("库存补货", text)
        self.assertNotIn("寿司汁", text)
        self.assertNotIn("微信候选未确认", text)


