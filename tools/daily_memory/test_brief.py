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
    def test_bot_sources(self):
        for name in ("熊小小BOT", "熊小小助手"):
            self.assertTrue(store.is_noise_source(name + " 熊小小"))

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
            brief.push(dt.datetime(2026, 12, 16, 10, 15), root=self.root)
            self.assertEqual(send.call_count, 1)

            brief.push(dt.datetime(2026, 12, 16, 13, 59), root=self.root)
            self.assertEqual(send.call_count, 1)
            brief.push(dt.datetime(2026, 12, 16, 14, 0), root=self.root)
            brief.push(dt.datetime(2026, 12, 16, 14, 5), root=self.root)
            self.assertEqual(send.call_count, 2)

            brief.push(dt.datetime(2026, 12, 16, 17, 59), root=self.root)
            self.assertEqual(send.call_count, 2)
            brief.push(dt.datetime(2026, 12, 16, 18, 0), root=self.root)
            brief.push(dt.datetime(2026, 12, 16, 18, 2), root=self.root)
            brief.push(dt.datetime(2026, 12, 16, 18, 15), root=self.root)
            self.assertEqual(send.call_count, 3)

        # Legacy YYYY-MM-DD.state only guards the 10:00 slot, not 14:00 or 18:00
        (self.root / "2026-12-17.state").write_text("delivered")
        with patch.object(brief, "answer", return_value="今日事项"), patch("time.sleep"), patch(
            "ops_notify.private_todo", return_value=True
        ) as send, patch("ops_wechat.reconcile"):
            brief.push(dt.datetime(2026, 12, 17, 10, 0), root=self.root)
            send.assert_not_called()
            brief.push(dt.datetime(2026, 12, 17, 14, 0), root=self.root)
            brief.push(dt.datetime(2026, 12, 17, 18, 0), root=self.root)
            self.assertEqual(send.call_count, 2)

    def test_manual_add_same_day_remaining_slots_hint(self):
        r1 = brief.answer("今天提醒我核对对账单", dt.date(2026, 12, 19), root=self.root, now=dt.datetime(2026, 12, 19, 11, 0))
        self.assertIn("12月19日 14:00 / 18:00", r1)
        r2 = brief.answer("今天提醒我发排班表", dt.date(2026, 12, 19), root=self.root, now=dt.datetime(2026, 12, 19, 15, 0))
        self.assertIn("12月19日 18:00", r2)
        r3 = brief.answer("今天提醒我检查库存", dt.date(2026, 12, 19), root=self.root, now=dt.datetime(2026, 12, 19, 19, 0))
        self.assertIn("今日 10:00/14:00/18:00 推送已过", r3)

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

    def test_manual_add_date_only_query_all_and_complete(self):
        now = dt.datetime(2026, 12, 16, 23, 45)
        today = now.date()

        # Exact user example: "12月19日提醒我确认手机订单"
        reply = brief.answer("12月19日提醒我确认手机订单", today, root=self.root, now=now)
        self.assertIn("已添加待办", reply)
        self.assertIn("确认手机订单", reply)
        self.assertIn("2026年12月19日", reply)
        self.assertIn("12月19日 10:00", reply)

        # Duplicate add should be idempotent
        dup = brief.answer("12月19日提醒我确认手机订单", today, root=self.root, now=now)
        self.assertIn("已在清单中", dup)

        # Today's todo should NOT show future Dec 19 item, but should hint future manual count
        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            today_view = brief.answer("今天有什么待办", today, root=self.root, now=now)
        self.assertNotIn("确认手机订单", today_view)
        self.assertIn("另有 1 条后续日期手动提醒", today_view)

        # Querying Dec 19 shows the item
        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            dec19_view = brief.answer("12月19日有什么待办", today, root=self.root, now=now)
        self.assertIn("📝 手动待办", dec19_view)
        self.assertIn("1. 确认手机订单", dec19_view)

        # Querying "全部待办" lists it with date
        all_view = brief.answer("全部待办", today, root=self.root, now=now)
        self.assertIn("12月19日 确认手机订单", all_view)

        # On Dec 19 morning 10:00, it appears in 今日待办 and can be completed via "完成 1"
        dec19 = dt.date(2026, 12, 19)
        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            on_day = brief.answer("今天有什么待办", dec19, root=self.root, now=dt.datetime(2026, 12, 19, 10, 0))
        self.assertIn("1. 确认手机订单", on_day)

        done = brief.answer("完成 1", dec19, root=self.root, now=dt.datetime(2026, 12, 19, 10, 5))
        self.assertIn("已完成（1）", done)
        self.assertIn("确认手机订单", done)

        with patch.object(brief.memo, "connect", return_value={}), patch.object(brief.memo, "fetch", return_value=[]):
            after_done = brief.answer("今天有什么待办", dec19, root=self.root, now=dt.datetime(2026, 12, 19, 10, 6))
        self.assertNotIn("确认手机订单", after_done)

    def test_manual_timed_reminder_push_due_and_dedupe(self):
        now = dt.datetime(2026, 12, 16, 23, 45)
        reply = brief.answer("12月19日下午3点半提醒我确认手机订单", now.date(), root=self.root, now=now)
        self.assertIn("已添加定时提醒", reply)
        self.assertIn("2026年12月19日 15:30", reply)

        # Also test relative offset: "30分钟后提醒我关火"
        rel_reply = brief.answer("30分钟后提醒我关火", now.date(), root=self.root, now=now)
        self.assertIn("2026年12月17日 00:15", rel_reply)
        self.assertIn("关火", rel_reply)

        # Before due time: nothing pushed
        with patch("ops_notify.private_todo", return_value=True) as send:
            self.assertEqual(brief.push_due(dt.datetime(2026, 12, 17, 0, 14), root=self.root), 0)
            send.assert_not_called()

        # At due time 00:15: pushes once, saves todo slot, marks reminded
        with patch("ops_notify.private_todo", return_value=True) as send:
            self.assertEqual(brief.push_due(dt.datetime(2026, 12, 17, 0, 15), root=self.root), 1)
            send.assert_called_once()
            sent_text = send.call_args[0][0]
            self.assertIn("【定时提醒 · 12月17日 00:15】", sent_text)
            self.assertIn("1. 关火", sent_text)
            # Second check at 00:16 must NOT re-push
            self.assertEqual(brief.push_due(dt.datetime(2026, 12, 17, 0, 16), root=self.root), 0)
            self.assertEqual(send.call_count, 1)

        # User can immediately reply "完成 1" after receiving timed reminder
        done_reply = brief.answer("完成 1", dt.date(2026, 12, 17), root=self.root)
        self.assertIn("已完成（1）", done_reply)
        self.assertIn("关火", done_reply)

        # On Dec 19 15:30: pushes the phone order reminder
        with patch("ops_notify.private_todo", return_value=True) as send:
            self.assertEqual(brief.push_due(dt.datetime(2026, 12, 19, 15, 30), root=self.root), 1)
            self.assertIn("确认手机订单", send.call_args[0][0])

    def test_manual_add_variants_year_rollover_and_safety_filters(self):
        now = dt.datetime(2026, 12, 16, 14, 0)

        # Year rollover: Dec 16 -> "1月5日提醒我续签合同" -> 2027-01-05
        p_roll = store.parse_add_command("1月5日提醒我续签合同", now)
        self.assertEqual(p_roll, {"title": "续签合同", "due_date": "2027-01-05", "remind_at": ""})

        # Weekday: Dec 16 2026 is Wednesday -> 周五 is Dec 18, 下周一 is Dec 21
        p_fri = store.parse_add_command("周五提醒我核对账单", now)
        self.assertEqual(p_fri, {"title": "核对账单", "due_date": "2026-12-18", "remind_at": ""})
        p_mon = store.parse_add_command("下周一上午9点提醒我发工资", now)
        self.assertEqual(p_mon, {"title": "发工资", "due_date": "2026-12-21", "remind_at": "2026-12-21 09:00"})

        # Explicit prefix without date
        p_plain = store.parse_add_command("加待办：买机票", now)
        self.assertEqual(p_plain, {"title": "买机票", "due_date": "", "remind_at": ""})

        # Time only past today -> rolls to tomorrow
        p_past_clock = store.parse_add_command("9点提醒我交房租", now)
        self.assertEqual(p_past_clock, {"title": "交房租", "due_date": "2026-12-17", "remind_at": "2026-12-17 09:00"})

        # "1号店" must NOT be misparsed as day-of-month
        p_store_num = store.parse_add_command("加待办：核对1号店账单", now)
        self.assertEqual(p_store_num, {"title": "核对1号店账单", "due_date": "", "remind_at": ""})

        # Must NOT collide with triage when active prompt slots already exist (e.g. "12月19日" + "确认")
        store.save_slots(
            "todo",
            [{"kind": "manual", "item_id": 1, "ref_key": "", "label": "已有待办"}],
            root=self.root,
        )
        reply_with_slots = brief.answer("12月19日提醒我确认手机订单", now.date(), root=self.root, now=now)
        self.assertIn("已添加待办", reply_with_slots)
        self.assertIn("确认手机订单", reply_with_slots)

        # Questions, hypotheticals, negations, hub tasks must NOT trigger add
        for non_add in (
            "所以熊小小助手是否支持我添加待办给他？比如让他12月19日提醒我确认手机订单",
            "能不能12月19日提醒我确认手机订单？",
            "不要提醒我确认手机订单",
            "帮我在经营中枢加个待办：核对活动",
            "新建任务：准备圣诞活动",
        ):
            self.assertIsNone(store.parse_add_command(non_add, now), non_add)

        # Secrets must be rejected with clear error
        sec = store.parse_add_command("12月19日提醒我验证码123456", now)
        self.assertIn("error", sec)

    def test_legacy_db_schema_auto_migrates(self):
        # Create an old todos.db without remind_at / reminded_at columns
        with sqlite3.connect(self.root / "todos.db") as db:
            db.execute(
                """CREATE TABLE items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fingerprint TEXT UNIQUE NOT NULL,
                    source TEXT NOT NULL,
                    who TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    raw_source TEXT NOT NULL DEFAULT '',
                    raw_task TEXT NOT NULL DEFAULT '',
                    due_date TEXT NOT NULL DEFAULT '',
                    scan_date TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
        reply = brief.answer("12月19日15:00提醒我确认手机订单", dt.date(2026, 12, 16), root=self.root, now=dt.datetime(2026, 12, 16, 12, 0))
        self.assertIn("已添加定时提醒", reply)
        self.assertEqual(len(store.due_reminders(dt.datetime(2026, 12, 19, 15, 0), root=self.root)), 1)


