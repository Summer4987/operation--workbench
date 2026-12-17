#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ai_watch_auto.py"


def load():
    spec = importlib.util.spec_from_file_location("ai_watch_auto_for_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


NOW = datetime(2026, 11, 29, 16, 30, 0)


def runs(task_id="ops.realtime_order_income", minutes_ago=5, message="饿了么采集失败：Timeout", step="采集平台实时单量", **extra):
    at = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")
    return {"tasks": {task_id: {"status": "failed", "updated_at": at, "message": message, "step": step, **extra}}}


class AutoWatchTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.m.ROOT = base
        self.m.STATE_PATH = base / "auto_state.json"
        self.m.RUNS_PATH = base / "runs.json"
        self.m.FLEET_STATUS_PATH = base / "fleet-public-status.json"
        self.m.ELEME_DIR = base / "eleme"
        self.m.LOCK_DIR = base / "lock"
        self.m.DISABLED_FLAG = base / "disabled"
        self.m.LOG_DIR = base / "logs"
        self.m.now_local = lambda: NOW
        self.calls = []
        self.m.run_watch = lambda family, request: self.calls.append((family, request)) or (0, "")
        self.launchd = {}
        self.m.launchctl_rows = lambda: self.launchd
        self.m.launchd_runs = lambda label: "7"

    def tearDown(self):
        self.tmp.cleanup()

    def run_once(self, payload=None, **flags):
        if payload is not None:
            self.m.RUNS_PATH.write_text(json.dumps(payload, ensure_ascii=False))
        args = SimpleNamespace(dry_run=flags.get("dry_run", False), seed=flags.get("seed", False))
        return self.m.dispatch(args)

    def test_recent_collection_failure_wakes_codex_once(self):
        result = self.run_once(runs())
        self.assertEqual(result["action"], "run")
        self.assertEqual(self.calls[0][0], "realtime")
        self.assertIn("补跑 1 次", self.calls[0][1])
        self.run_once()
        self.assertEqual(len(self.calls), 1, "同一次失败不重复唤醒")

    def test_waits_for_internal_retry_and_ignores_old_failures(self):
        self.run_once(runs(minutes_ago=1))
        self.run_once(runs(minutes_ago=90))
        self.assertEqual(self.calls, [])

    def test_human_verification_is_left_to_notification(self):
        result = self.run_once(runs(message="美团需要验证码"))
        self.assertEqual(self.calls, [])
        self.assertEqual(result["action"], "none")

    def test_budget_failure_is_diagnose_only(self):
        self.run_once(runs("growth.promo_budget", step="晚餐预算汇总", message="饿了么 0/16"))
        self.assertIn("直接用预算补跑入口补跑", self.calls[0][1])
        self.calls.clear()
        self.m.STATE_PATH.unlink()
        self.run_once(runs("growth.promo_budget", step="午餐预算汇总"))
        self.assertEqual(self.calls, [], "午餐预算归上午值守")

    def test_launchd_nonzero_exit_and_family_cooldown(self):
        self.launchd = {"com.summer.operation.evening": ("-", "70")}
        self.run_once(runs("growth.promo_budget", step="晚餐预算汇总"))
        self.assertEqual(len(self.calls), 1, "账本和 launchd 同一件事只唤醒一次")
        self.launchd = {"com.summer.operation.evening": ("-", "70")}
        self.m.launchd_runs = lambda label: "8"
        self.run_once()
        self.assertEqual(len(self.calls), 1, "30 分钟冷却内不重复")

    def test_order_margin_failure_allows_collection_retry(self):
        self.launchd = {"com.summer.operation.order-margin": ("-", "2")}
        self.assertEqual(self.run_once()["action"], "run")
        family, request = self.calls[0]
        self.assertEqual(family, "order_margin")
        self.assertIn("补跑 1 次", request)

    def test_running_or_successful_launchd_jobs_ignored(self):
        self.launchd = {"com.summer.operation.order-margin": ("123", "2"),
                        "com.summer.operation.meituan-roi-review": ("-", "0")}
        self.run_once({"tasks": {}})
        self.assertEqual(self.calls, [])

    def test_seed_disabled_window_and_busy_lock(self):
        self.launchd = {"com.summer.operation.order-margin": ("-", "2")}
        self.assertEqual(self.run_once({"tasks": {}}, seed=True)["action"], "seeded")
        self.run_once()
        self.assertEqual(self.calls, [])

        self.m.DISABLED_FLAG.write_text("")
        self.assertEqual(self.run_once(runs())["action"], "disabled")
        self.m.DISABLED_FLAG.unlink()

        self.m.now_local = lambda: datetime(2026, 11, 29, 23, 0)
        self.assertEqual(self.run_once(runs(minutes_ago=5))["action"], "none")  # 太旧（相对 23:00）
        self.m.now_local = lambda: NOW

        self.m.LOCK_DIR.mkdir()
        (self.m.LOCK_DIR / "pid").write_text(str(__import__("os").getpid()))
        self.m.STATE_PATH.unlink()
        self.assertEqual(self.run_once(runs())["action"], "busy")
        self.assertEqual(self.calls, [])
        (self.m.LOCK_DIR / "pid").unlink(); self.m.LOCK_DIR.rmdir()
        self.assertEqual(self.run_once()["action"], "run", "锁释放后下一轮接着处理")

    def test_busy_exit_from_runner_retries_next_round(self):
        self.m.run_watch = lambda family, request: self.calls.append(family) or (self.m.BUSY_EXIT, "")
        self.assertEqual(self.run_once(runs())["action"], "busy")
        self.m.run_watch = lambda family, request: self.calls.append(family) or (0, "")
        self.assertEqual(self.run_once()["action"], "run")
        self.assertEqual(len(self.calls), 2)

    def test_daily_limit(self):
        self.assertEqual((self.m.FAMILY_DAILY_MAX, self.m.DAILY_MAX), (30, 60))
        for used, total, expected in [(3, 3, 1), (29, 59, 1), (30, 30, 0), (4, 60, 0)]:
            with self.subTest(used=used, total=total):
                self.calls.clear()
                self.m.write_json(self.m.STATE_PATH, dict(day=NOW.strftime("%F"), runs=total,
                                  family_runs={"realtime": [0]*used}))
                self.run_once(runs())
                self.assertEqual(len(self.calls), expected)
                self.assertEqual(json.loads(self.m.STATE_PATH.read_text())["runs"], total+expected)

    def test_mt_transient_pending_never_spends_or_escalates(self):
        ms = int(NOW.timestamp()*1000)
        row = dict(id="a", name="甲", status="pending", pending=1, resultAt=ms-550000)
        doc = dict(schema=1, generatedAt=ms, day=NOW.strftime("%F"), stores=[row], busy=True, current="a")
        with mock.patch.dict(self.m.os.environ, WATCH_PRODUCTION="1"), mock.patch.object(self.m, "escalate") as alert:
            for total in (3, 60):
                self.m.write_json(self.m.STATE_PATH, dict(day=doc["day"], runs=total))
                row.update(status="pending", pending=1)
                self.m.write_json(self.m.FLEET_STATUS_PATH, doc)
                self.m.now_local = lambda: NOW
                self.run_once()
                self.m.now_local = lambda: NOW+timedelta(seconds=121)
                self.run_once()  # still processing the same store
                row.update(status="running", pending=0)
                self.m.write_json(self.m.FLEET_STATUS_PATH, doc)
                self.m.now_local = lambda: NOW+timedelta(minutes=6)
                self.run_once()
                self.assertEqual(json.loads(self.m.STATE_PATH.read_text())["fleet_pending"], {})
            alert.assert_not_called()
            self.assertFalse(self.calls)

    def test_mt_stuck_save_and_changed_attempt_between_ticks(self):
        ms = int(NOW.timestamp()*1000)
        row = dict(id="a", name="甲", status="pending", pending=1, resultAt=ms-550000)
        self.m.write_json(self.m.FLEET_STATUS_PATH, dict(schema=1, generatedAt=ms, day=NOW.strftime("%F"),
                          stores=[row], busy=True, current="a"))
        def tick(seconds, attempt):
            self.m.write_json(self.m.ROOT/"state-a.json", dict(ledgers={"plan":{"pending":{"at":attempt}}}))
            self.m.now_local = lambda: NOW+timedelta(seconds=seconds)
            return self.run_once()["action"]
        self.assertEqual(tick(0,ms),"none")
        self.assertEqual(tick(300,ms+299000),"none")
        self.assertEqual(tick(599,ms+299000),"none")
        self.assertEqual(tick(600,ms+299000),"run")
        self.assertEqual(tick(720,ms+299000),"none")

    def test_mt_rechecks_before_limit(self):
        ms = int(NOW.timestamp()*1000)
        day = NOW.strftime("%F")
        row = dict(id="a", name="甲", status="pending", pending=1, resultAt=ms-550000)
        self.m.write_json(self.m.FLEET_STATUS_PATH, dict(schema=1, generatedAt=ms, day=day, stores=[row]))
        self.m.write_json(self.m.STATE_PATH, dict(day=day, runs=60))
        self.run_once()
        self.m.now_local = lambda: NOW+timedelta(minutes=3)
        real = self.m.fleet_candidates
        def race(*args):
            found = real(*args)
            row.update(status="running", pending=0)
            self.m.write_json(self.m.FLEET_STATUS_PATH, dict(schema=1, generatedAt=ms, day=day, stores=[row]))
            return found
        with mock.patch.object(self.m, "fleet_candidates", side_effect=race) as check, mock.patch.dict(
                self.m.os.environ, WATCH_PRODUCTION="1"), mock.patch.object(self.m, "escalate") as alert:
            self.run_once()
            self.assertEqual(check.call_count, 2)
            alert.assert_not_called()

    def test_store_cooldown_filters_batch_and_allows_new_incident(self):
        ms = int(NOW.timestamp()*1000)
        a = dict(id="a", name="甲店", status="error", resultAt=ms-200000)
        b = dict(id="b", name="乙店", status="error", resultAt=ms-200000)
        def tick(seconds, rows):
            self.m.now_local = lambda: NOW+timedelta(seconds=seconds)
            self.m.write_json(self.m.FLEET_STATUS_PATH, dict(schema=1, generatedAt=ms+seconds*1000,
                              day=NOW.strftime("%F"), stores=rows))
            with mock.patch.object(self.m.time,"time",return_value=NOW.timestamp()+seconds):
                return self.run_once()["action"]
        self.assertEqual(tick(0,[a]),"run")
        a["resultAt"] += 1000
        self.assertEqual(tick(120,[a,b]),"run")
        self.assertNotIn("甲店",self.calls[-1][1])
        self.assertIn("乙店",self.calls[-1][1])
        self.assertEqual(tick(299,[a]),"none")
        self.assertEqual(tick(300,[a]),"run")
        a.update(status="pending",pending=1)
        self.assertEqual(tick(301,[a]),"none")
        self.assertEqual(tick(421,[a]),"run")
        a.update(status="running",pending=0)
        tick(430,[a])
        a.update(status="pending",pending=1)
        tick(440,[a])
        self.assertEqual(tick(600,[a]),"none")
        self.assertEqual(tick(721,[a]),"run")
        self.assertEqual(tick(1100,[a]),"none")

    def test_eleme_distinct_store_and_fault_cooldowns(self):
        stores = self.eleme()["stores"]
        for i,kind,expected in [(0,"error","run"),(0,"error","none"),(1,"error","run"),(1,"reconcile","run")]:
            stores[i]["state"]=kind
            self.eleme(stores=stores, generatedAt=int(NOW.timestamp()*1000)+len(self.calls))
            self.assertEqual(self.run_once()["action"],expected)

    def test_local_recompute_then_ai(self):
        self.m.now_local=lambda: NOW.replace(hour=21,minute=35)
        label="com.summer.operation.order-margin"
        self.launchd={label:("-", "1")}
        with mock.patch.object(self.m.subprocess,"run") as start:
            self.assertEqual(self.run_once()["action"],"checking")
            self.assertEqual(self.run_once()["action"],"checking")
            start.assert_called_once()
        self.assertFalse(self.calls)
        with mock.patch.object(self.m.time,"time",return_value=self.m.time.time()+130):
            self.assertEqual(self.run_once()["action"],"run")
            self.run_once()
        self.assertEqual(len(self.calls),1)
        self.assertIn("不得再次补跑",self.calls[0][1])

    def test_auth_launch_duplicate(self):
        self.launchd={"com.summer.operation.realtime-order-income":("-", "1")}
        with mock.patch.dict(self.m.os.environ,WATCH_PRODUCTION="1"),mock.patch.object(self.m,"contact") as contact:
            self.run_once(runs(message="门店登录失效"),dry_run=True)
            contact.assert_not_called()
            self.run_once()
            self.run_once()
            contact.assert_called_once_with("realtime",auth=True)
        self.assertFalse(self.calls)


    def test_escalation_is_sanitized(self):
        self.m.run_watch=lambda *a:(78, "")
        self.run_once(runs(message="内部记录不可传递"))
        self.run_once()
        items=json.loads(self.m.STATE_PATH.read_text())["fallback"]
        self.assertEqual(len(items),1)
        self.assertNotIn("内部记录",str(items))
        self.assertEqual(items[0]["category"],"执行")

    def test_watch_accepts_only_fixed_clues(self):
        with mock.patch.object(self.m.subprocess, "run") as call:
            call.return_value=SimpleNamespace(returncode=78,stdout="故障线索：客户信息\n故障线索：错列\n")
            self.assertEqual(load().run_watch("realtime","测试"),(78,"错列"))

    def test_escalation_when_hub_offline(self):
        self.m.run_watch=lambda *a:(78,"")
        with mock.patch.dict(self.m.os.environ,WATCH_PRODUCTION="1"),mock.patch.object(self.m,"contact") as contact:
            self.run_once(runs(message="美团疑似错列 /tmp/private"))
            self.run_once()
            contact.assert_called_once()
        event,=json.loads(self.m.STATE_PATH.read_text())["fallback"]
        self.assertTrue(event["direct"])
        self.assertEqual(event["clue"],"错列")
        self.assertNotIn("private",str(event))

    def test_limit_creates_one_handoff(self):
        self.launchd["com.summer.operation.hub-worker"]=("-", "0")
        self.m.write_json(self.m.STATE_PATH,dict(day=NOW.strftime("%F"),runs=60))
        with mock.patch.dict(self.m.os.environ,WATCH_PRODUCTION="1"):
            self.run_once(runs())
            self.run_once(runs(minutes_ago=6))
        event,=json.loads(self.m.STATE_PATH.read_text())["fallback"]
        self.assertEqual(event["stage"],"次数已用完")
        self.assertFalse(self.calls)

    def test_active_guard_stops_recovery(self):
        self.m.write_json(self.m.ROOT/"outputs/platform_auth_guard/eleme.json",dict(status="blocked"))
        with mock.patch.dict(self.m.os.environ,WATCH_PRODUCTION="1"),mock.patch.object(self.m,"contact") as contact:
            self.run_once(runs())
            contact.assert_called_once()
        self.assertEqual(self.calls,[])

    def eleme(self, at=NOW, **extra):
        ids = [str(i) for i in range(16)]
        self.m.write_json(self.m.ELEME_DIR/'mode.json',dict(mode='daily',startDay='2026-11-01',shops=ids))
        doc = dict(day=at.strftime('%F'),generatedAt=int(at.timestamp()*1000),
                   stores=[dict(shopId=i,live=True,state='ok') for i in ids])
        doc.update(extra)
        self.m.write_json(self.m.ELEME_DIR/'eleme-fleet-status.json',doc)
        return doc

    def test_eleme_context_exit_zero_and_recovery(self):
        self.launchd[self.m.ELEME_JOB] = ('-', '0')
        self.eleme(error='淘宝闪购门店范围不是全国（当前 123456）',stores=[])
        with mock.patch.dict('os.environ',WATCH_PRODUCTION='1'):
            self.assertEqual(self.run_once({'tasks':{}})['family'],'eleme_fleet')
            self.assertEqual(self.run_once()['candidates'],[])
            self.assertNotIn('123456',self.calls[0][1])
            self.assertIn('不得直接改价',self.calls[0][1])
            self.eleme()
            self.assertEqual(self.run_once()['candidates'],[])

    def test_eleme_replay_fifteen_failed_ticks(self):
        for m in [0,5,10,15,20,25,30,33,36,39,42,45,48,51,54]:
            at = NOW+timedelta(minutes=m)
            self.eleme(at,error='门店范围不是全国',code='CONTEXT',stores=[])
            self.assertTrue(self.m.eleme_candidates(at,{}))
        self.eleme(at)
        self.assertFalse(self.m.eleme_candidates(at,{}))

    def test_cancelled_recalculation_does_not_page(self):
        doc=self.eleme()
        row=doc['stores'][0]
        row.update(state="error",cancelled=True)
        self.eleme(stores=doc['stores'])
        self.assertFalse(self.m.eleme_candidates(NOW,{}))
        row['state']='reconcile'
        self.eleme(stores=doc['stores'])
        self.assertTrue(self.m.eleme_candidates(NOW,{}))

    def test_eleme_restriction_running_and_preflight(self):
        for code in ('AUTH','RATE_LIMIT','MANUAL_VERIFICATION'):
            self.eleme(error='访问受限',code=code)
            self.assertFalse(self.m.eleme_candidates(NOW,{}))
        self.eleme(error='范围',code='CONTEXT')
        self.assertFalse(self.m.eleme_candidates(NOW,{self.m.ELEME_JOB:('123','1')}))
        pre=NOW-timedelta(minutes=6)
        self.assertTrue(self.m.eleme_candidates(pre,{}))
        self.m.write_json(self.m.ELEME_DIR/'dinner-check.json',dict(day=pre.strftime('%F'),generatedAt=int(pre.timestamp()*1000),count=16))
        self.assertFalse(self.m.eleme_candidates(pre,{}))
        (self.m.ELEME_DIR/'restriction-until').write_text(str(int(NOW.timestamp()*1000)+100))
        self.assertFalse(self.m.eleme_candidates(NOW,{}))

    def test_eleme_stale_alert_even_when_watch_busy(self):
        self.eleme()
        self.m.now_local=lambda: NOW+timedelta(minutes=10)
        self.m.lock_busy=lambda: True
        self.launchd[self.m.ELEME_JOB]=('123','0')
        with mock.patch.dict('os.environ',WATCH_PRODUCTION='1'), mock.patch.object(self.m.subprocess,'run') as send:
            self.run_once({'tasks':{}},dry_run=True)
            send.assert_not_called()
            for _ in range(2):
                self.assertEqual(self.run_once()['action'],'busy')
            send.assert_called_once()
            self.assertIn('数据中断',send.call_args.kwargs['input'])

    def test_eleme_unresolved_opening_alert_during_cooldown(self):
        self.eleme(error='门店范围不是全国',code='CONTEXT')
        with mock.patch.dict('os.environ',WATCH_PRODUCTION='1'), mock.patch.object(self.m.subprocess,'run') as send:
            self.run_once({'tasks':{}})
            send.assert_not_called()
            self.m.now_local=lambda: NOW+timedelta(minutes=21)
            self.run_once()
            self.run_once()
            send.assert_called_once()
            self.assertIn('开场前仍未核实',send.call_args.kwargs['input'])
            self.assertEqual(len(self.calls),1)

    def test_eleme_stale_paused_and_unconfirmed(self):
        doc=self.eleme()
        self.assertFalse(self.m.eleme_candidates(NOW,{}))
        self.assertTrue(self.m.eleme_candidates(NOW+timedelta(minutes=8),{}))
        at=NOW+timedelta(minutes=20)
        doc['stores'][0].update(openingPending=True)
        self.eleme(at,stores=doc['stores'])
        self.assertIn('沿用',self.m.eleme_candidates(at,{})[0]['detail'])
        doc['stores'][0]['switchOn']=False
        self.eleme(at,stores=doc['stores'])
        self.assertFalse(self.m.eleme_candidates(at,{}))
        doc['stores'][0].update(paused=True,switchOn=True)
        self.eleme(at,stores=doc['stores'])
        self.assertFalse(self.m.eleme_candidates(at,{}))
        self.assertFalse(self.m.eleme_candidates(NOW.replace(hour=20),{}))

    def test_longxia_fleet_pending_wakes_codex_readonly_and_dedups(self):
        now_ms = int(NOW.timestamp() * 1000)
        fleet_doc = {
            "schema": 1,
            "generatedAt": now_ms,
            "day": NOW.strftime("%F"),
            "stores": [
                {"id": "p1", "name": "银泰城店", "status": "pending", "pending": 1, "paused": False,
                 "bid": 50, "message": "上次提交结果待核对，禁止重复提交", "resultAt": now_ms - 5 * 60_000},
                {"id": "p2", "name": "五一广场店", "status": "inspection_paused", "pending": 0, "paused": True,
                 "bid": None, "message": "人工暂停", "resultAt": now_ms - 5 * 60_000},
                {"id": "p3", "name": "光谷店", "status": "error", "pending": 0, "paused": False,
                 "bid": 50, "message": "当前显示安全验证码", "resultAt": now_ms - 5 * 60_000},
            ],
        }
        self.m.write_json(self.m.FLEET_STATUS_PATH, fleet_doc)
        self.assertEqual(self.run_once({"tasks": {}})["action"], "none")
        self.m.now_local = lambda: NOW+timedelta(seconds=120)
        result = self.run_once()
        self.assertEqual(result["action"], "run")
        self.assertEqual(self.calls[0][0], "longxia_fleet")
        self.assertIn("银泰城店", self.calls[0][1])
        self.assertIn("不直接修改平台出价或重复提交", self.calls[0][1])
        self.assertNotIn("光谷店", self.calls[0][1])
        # Repeated resultAt updates while pending stays stuck must not re-wake same day.
        fleet_doc["stores"][0]["resultAt"] = now_ms - 3 * 60_000
        self.m.write_json(self.m.FLEET_STATUS_PATH, fleet_doc)
        self.assertEqual(self.run_once()["action"], "none")
        self.assertEqual(len(self.calls), 1)

    def test_activity_audit_partial_error_wakes_codex_readonly(self):
        audit_path = self.m.ROOT / "outputs" / "activity_audit" / "latest.json"
        at = NOW.replace(hour=8, minute=48)
        self.m.now_local = lambda: at
        self.launchd = {"com.summer.operation.activity-audit": ("-", "1")}
        self.m.write_json(audit_path, {
            "date": "2026-12-16",
            "status": "partial",
            "captured_at": (at.replace(minute=42)).isoformat(timespec="seconds") + "+08:00",
            "errors": ["淘宝闪购采集异常：Page.wait_for_timeout: Target page, context or browser has been closed"],
        })
        result = self.run_once({"tasks": {}})
        self.assertEqual(result["action"], "run")
        self.assertEqual(self.calls[0][0], "activity_audit")
        self.assertIn("--eleme-only", self.calls[0][1])
        self.assertIn("严禁修改任何线上门店活动", self.calls[0][1])

        # Peak hours must not trigger activity_audit reruns.
        peak_at = NOW.replace(hour=10, minute=15)
        self.m.write_json(audit_path, {
            "date": "2026-12-16",
            "status": "partial",
            "captured_at": (peak_at.replace(minute=10)).isoformat(timespec="seconds") + "+08:00",
            "errors": ["淘宝闪购采集异常：页面关闭"],
        })
        cands, recovered = self.m.activity_audit_candidates(peak_at)
        self.assertEqual(cands, [])
        self.assertFalse(recovered)

        # Once complete with no errors, old launchd failure exit is suppressed.
        self.m.write_json(audit_path, {
            "date": "2026-12-16",
            "status": "complete",
            "captured_at": (at.replace(minute=50)).isoformat(timespec="seconds") + "+08:00",
            "errors": [],
        })
        cands, recovered = self.m.activity_audit_candidates(at.replace(minute=54))
        self.assertEqual(cands, [])
        self.assertTrue(recovered)

class NotifierWordingTest(unittest.TestCase):
    def test_notifier_says_auto_watch_takes_over(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        spec = importlib.util.spec_from_file_location("notifier_for_auto_test", ROOT / "scripts" / "agent_task_notifier.py")
        n = importlib.util.module_from_spec(spec); sys.modules[spec.name] = n; spec.loader.exec_module(n)
        with mock.patch.object(n, "ROOT", Path(tempfile.mkdtemp())):
            self.assertTrue(n.auto_watch_covers("ops.realtime_order_income", {"message": "Timeout"}))
            self.assertFalse(n.auto_watch_covers("ops.realtime_order_income", {"message": "需要验证码"}))
            self.assertFalse(n.auto_watch_covers("growth.promo_budget", {"step": "午餐预算"}))
            self.assertFalse(n.auto_watch_covers("ops.morning_collection", {}))


if __name__ == "__main__":
    unittest.main()
