#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "agent_task_notifier.py"


def load_notifier():
    scripts_dir = str(SCRIPT_PATH.parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    spec = importlib.util.spec_from_file_location("agent_task_notifier_for_test", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class AgentTaskNotifierTests(unittest.TestCase):
    def test_morning_retry_window_and_outcome_deduplication(self):
        payload=dict(date='2026-11-20',status='attention',categories=[dict(items=[dict(name='日报',status='failed',detail='old')])])
        def epoch(hour):
            return self.notifier.datetime(2026,11,20,hour,30,tzinfo=self.notifier.ZoneInfo('Asia/Shanghai')).timestamp()
        with mock.patch.object(self.notifier.morning_result_report,'build_payload',return_value=payload):
            self.assertIsNone(self.notifier.morning_notification({}, {}, epoch(9)))
            first=self.notifier.morning_notification({}, {}, epoch(11))
            second=self.notifier.morning_notification({'updated_at':'changed'}, {}, epoch(12))
            self.assertEqual(first[1],second[1])
            payload['status']='success';payload['categories'][0]['items'][0]['status']='success'
            recovered=self.notifier.morning_notification({}, {}, epoch(12))
            self.assertNotEqual(first[1],recovered[1])
            self.assertEqual(recovered[0]['status'], 'success')

    def test_inventory_success_does_not_duplicate_inventory_warning(self) -> None:
        for task_id in ("ops.inventory_warning_daily", "schedule.com.summer.operation.inventory-warning-daily"):
            with self.subTest(task_id=task_id), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                runs = root / "runs.json"
                runs.write_text(json.dumps({"tasks": {task_id: {
                    "status": "success", "message": "库存预警汇总已推送。",
                    "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }}}), encoding="utf-8")
                args = SimpleNamespace(
                    runs=str(runs), state=str(root / "state.json"), log=str(root / "log.json"),
                    target="weixin", hermes_bin="", seed=False, dry_run=True,
                    no_write=True, include_unconfigured=False,
                )
                with mock.patch.object(self.notifier, "load_policy_rows", return_value=dict(self.notifier.DIRECT_TASK_ROWS)):
                    payload = self.notifier.notify(args)
                self.assertEqual(payload["notification_count"], 0)

    def test_legacy_balance_hooks_are_silent_even_with_pending_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tasks = {"growth.promo_balance.low_balance": {"status":"warning", "message":"低余额", "finished_at":"2026-11-22 12:00:00"}}
            (root/'runs.json').write_text(json.dumps({'tasks':tasks}))
            args = SimpleNamespace(runs=str(root/'runs.json'),state=str(root/'state.json'),log=str(root/'log.json'),target='weixin',hermes_bin='',seed=False,dry_run=False,no_write=False,include_unconfigured=True)
            with mock.patch.object(self.notifier,'load_policy_rows',return_value=self.notifier.DIRECT_TASK_ROWS), mock.patch.object(self.notifier,'load_promo_balance_alert_tasks',return_value=tasks), mock.patch.object(self.notifier,'send_weixin') as send:
                for period, refresh in [('上午',False),('下午',False),('',True),('',False)]:
                    args.promo_balance_period=period;args.promo_balance_refresh=refresh
                    self.assertEqual(self.notifier.notify(args)['notification_count'],0)
                send.assert_not_called()
            self.assertFalse((root/'receipts').exists())

    def test_balance_delivery_body_is_disabled(self):
        self.assertEqual(self.notifier.build_message('growth.promo_balance.low_balance', {'message':'余额不足'}, {}), '')

    def test_unconfirmed_schedule_is_not_reported_as_partial_success(self) -> None:
        message = self.notifier.build_message("schedule.test", {
            "status": "warning", "failure_type": "launchd_schedule",
            "message": "没有完成记录",
        }, {"name": "菜鸟物流采集"})
        self.assertNotIn("部分通过", message)
        self.assertIn("结果未确认", message)

    def test_verified_cainiao_completion_is_silent(self) -> None:
        with mock.patch.object(self.notifier.hermes_schedule_status, "collect_status", return_value={
            "generated_at": "2026-10-25 17:30:00", "tasks": [{
                "label": "com.summer.operation.cainiao-logistics", "status": "success",
                "name": "菜鸟物流采集", "last_at": "2026-10-25 17:00:59",
                "reason": "菜鸟物流采集完成。",
            }],
        }):
            tasks = self.original_schedule_loader()
        self.assertNotIn("schedule.com.summer.operation.cainiao-logistics", tasks)

    def test_retired_cainiao_schedule_failures_are_silent(self) -> None:
        for status in ("failed", "missing", "warning"):
            with self.subTest(status=status), mock.patch.object(
                self.notifier.hermes_schedule_status, "collect_status", return_value={
                    "generated_at": "2026-10-25 17:30:00", "tasks": [{
                        "label": "com.summer.operation.cainiao-logistics", "status": status,
                        "name": "菜鸟物流采集", "reason": "设备未连接",
                    }],
                }
            ):
                tasks = self.original_schedule_loader()
                self.assertNotIn("schedule.com.summer.operation.cainiao-logistics", tasks)

    def test_inventory_business_failure_is_not_in_operations_channel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs.json"
            runs.write_text(json.dumps({"tasks": {"ops.inventory_warning_daily": {
                "status": "failed", "message": "库存预警接口连接超时",
                "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }}}), encoding="utf-8")
            args = SimpleNamespace(
                runs=str(runs), state=str(root / "state.json"), log=str(root / "log.json"),
                target="weixin", hermes_bin="hermes", seed=False,
                dry_run=True, no_write=True, include_unconfigured=False,
            )
            with mock.patch.object(self.notifier, "load_policy_rows", return_value=dict(self.notifier.DIRECT_TASK_ROWS)):
                payload = self.notifier.notify(args)
            self.assertEqual(payload["notification_count"], 0)

    @classmethod
    def setUpClass(cls) -> None:
        cls.notifier = load_notifier()

    def setUp(self) -> None:
        self.original_schedule_loader = self.notifier.load_schedule_issue_tasks
        self.notifier.load_schedule_issue_tasks = lambda: {}

    def tearDown(self) -> None:
        self.notifier.load_schedule_issue_tasks = self.original_schedule_loader

    def test_build_failure_message_is_plain_language_without_tech_details(self) -> None:
        message = self.notifier.build_message(
            "ops.example",
            {
                "status": "failed",
                "message": "页面结构变化",
                "step": "采集",
                "log_path": "/tmp/example.log",
                "failure_type": "page_structure",
                "finished_at": "2026-06-30 17:00:00",
            },
            {"name": "示例任务", "rerun": {"suggested": True, "auto_allowed": False, "reason": "只报告。"}},
        )

        self.assertIn("【示例任务｜失败】", message)
        self.assertIn("结论：示例任务未通过，需要处理。", message)
        self.assertIn("原因：页面结构变化", message)
        self.assertIn("下一步：只报告。", message)
        self.assertIn("时间：2026-06-30 17:00:00", message)
        for noise in ("/tmp/example.log", "page_structure", "ops.example", "命令", "[失败]"):
            self.assertNotIn(noise, message)

    def test_morning_failure_message_separates_budget_success_from_failed_steps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root/'outputs/promo_budget_result/latest.json'
            output.parent.mkdir(parents=True)
            output.write_text(json.dumps(dict(period='午餐',generated_at='2026-09-01 08:40:00',platforms={p:dict(total=2,success_count=2,skipped_count=0,failed_count=0) for p in ['eleme','meituan']})))
            events = [dict(task_id='ops.morning_collection',step=step,status=status,created_at='2026-09-01 08:30:00') for step,status in [
                ('直营美团日报下载','failed'),('巡检证据上传云端','failed'),('饿了么午餐预算真实提交','success'),('美团午餐预算真实提交','success')]]
            with mock.patch.object(self.notifier,'ROOT',root):
                message = self.notifier.build_message(
                    "ops.morning_collection",
                    {
                        "status": "failed",
                        "message": "上午运营一键采集异常结束，退出码：1。",
                        "step": "launchd 包装器",
                        "finished_at": "2026-09-01 08:40:45",
                    },
                    self.notifier.DIRECT_TASK_ROWS["ops.morning_collection"],
                    runs={'events':events},
                )

        self.assertIn("直营美团日报下载：失败", message)
        self.assertIn("巡检证据上传：失败", message)
        self.assertIn("淘宝闪购午餐预算提交：成功", message)
        self.assertIn("美团午餐预算提交：成功", message)

    def test_categorized_report_preserves_all_projects_and_utf8(self):
        report='【上午运营分类报告】\n'+''.join(f'分类项目{i}：成功\n' for i in range(300))
        batch=self.notifier.build_batch_message([report])
        chunks=self.notifier.split_delivery_message(batch)
        self.assertEqual(''.join(chunks),report.strip())
        self.assertGreater(len(chunks),1)
        self.assertTrue(all(len(chunk.encode('utf-8'))<=1800 for chunk in chunks))
        self.assertIn('分类项目299：成功',chunks[-1])

    def test_morning_intermediate_success_and_preview_do_not_send_final_report(self):
        for step,mode in [('评价看板生成','commit'),('汇总','preview')]:
            with self.subTest(step=step,mode=mode), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);runs=root/'runs.json'
                task=dict(status='success',step=step,finished_at='2026-10-25 08:30:00')
                events=[dict(task_id='ops.morning_collection',step='初始化',status='running',created_at='2026-10-25 08:00:00',extra={'mode':mode})]
                runs.write_text(json.dumps(dict(tasks={'ops.morning_collection':task},events=events)))
                args=SimpleNamespace(runs=str(runs),state=str(root/'state.json'),log=str(root/'log.json'),seed=False,dry_run=True,no_write=True,include_unconfigured=False,target='weixin',hermes_bin='hermes')
                with mock.patch.object(self.notifier,'load_policy_rows',return_value=dict(self.notifier.DIRECT_TASK_ROWS)):
                    self.assertEqual(self.notifier.notify(args)['notification_count'],0)

    def test_partial_delivery_resumes_without_resending_completed_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);runs=root/'runs.json'
            runs.write_text(json.dumps({'tasks':{'ops.morning_collection':dict(status='success',step='汇总',finished_at='2026-10-25 08:30:00')}}))
            args=SimpleNamespace(runs=str(runs),state=str(root/'state.json'),log=str(root/'log.json'),seed=False,dry_run=False,no_write=False,include_unconfigured=False,target='weixin',hermes_bin='hermes')
            message='【上午运营分类报告】\n'+('项目：成功\n'*300)
            chunks=self.notifier.split_delivery_message(message.strip())
            outcomes=[(True,'ok'),(False,'retry')]+[(True,'ok')]*(len(chunks)-1)
            with mock.patch.object(self.notifier,'load_policy_rows',return_value=dict(self.notifier.DIRECT_TASK_ROWS)), \
                 mock.patch.object(self.notifier.morning_result_report,'format_report',return_value=message), \
                 mock.patch.object(self.notifier,'delivery_backoff_seconds',return_value=0), \
                 mock.patch.object(self.notifier,'send_weixin',side_effect=outcomes) as send:
                first=self.notifier.notify(args);self.assertFalse(first['notifications'][0]['delivered'])
                self.assertEqual(first['batch_progress']['sent_chunks'],1)
                self.assertNotIn('ops.morning_collection',first['sent'])
                second=self.notifier.notify(args);self.assertTrue(second['notifications'][0]['delivered'])
                self.assertEqual(send.call_args_list[0].args[0],chunks[0])
                self.assertEqual(send.call_args_list[2].args[0],chunks[1])
                self.assertEqual(self.notifier.notify(args)['notification_count'],0)

    def test_notify_deduplicates_terminal_task_signatures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.example": {
                                "status": "failed",
                                "message": "验证码需要人工处理",
                                "step": "汇总",
                                "finished_at": "2026-06-30 17:00:00",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()

            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: {
                    "ops.example": {"id": "ops.example", "name": "示例任务", "rerun": {}}
                }
                first = self.notifier.notify(args)
                second = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(first["notification_count"], 1)
            self.assertEqual(second["notification_count"], 0)

    def test_notify_ignores_health_attention_until_user_asks_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.realtime_order_income": {
                                "status": "success",
                                "message": "实时单量收入采集完成。",
                                "step": "发布工作台云端数据",
                                "finished_at": "2026-06-30 20:01:15",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            state_path.write_text(
                json.dumps(
                    {
                        "sent": {
                            "ops.realtime_order_income": "success|2026-06-30 20:01:15|实时单量收入采集完成。|发布工作台云端数据"
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: {
                    "ops.realtime_order_income": {
                        "id": "ops.realtime_order_income",
                        "name": "实时单量和营业额采集",
                        "status": "attention",
                        "failure_reason": "实时采集数据已生成，但云端发布权限错误。",
                        "last_run_at": "2026-06-30 20:01:15",
                        "last_run_step": "发布工作台云端数据",
                        "evidence": "/tmp/realtime.log",
                        "rerun": {"suggested": True, "auto_allowed": True, "command": ["/bin/zsh", "scripts/run_realtime_order_income.zsh"]},
                    }
                }

                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(payload["notification_count"], 0)

    def test_notify_batches_multiple_messages_into_one_send(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.one": {"status": "failed", "message": "验证码需人工处理", "finished_at": "2026-06-30 17:00:00"},
                            "ops.two": {"status": "failed", "message": "平台掉线需重新登录", "finished_at": "2026-06-30 17:01:00"},
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": False,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            sent_messages: list[str] = []
            original_loader = self.notifier.load_policy_rows
            original_sender = self.notifier.send_weixin
            try:
                self.notifier.load_policy_rows = lambda: {
                    "ops.one": {"id": "ops.one", "name": "任务一", "rerun": {}},
                    "ops.two": {"id": "ops.two", "name": "任务二", "rerun": {}},
                }
                self.notifier.send_weixin = lambda message, target, hermes_bin: (sent_messages.append(message) or True, "ok")

                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader
                self.notifier.send_weixin = original_sender

            self.assertEqual(payload["notification_count"], 2)
            self.assertEqual(len(sent_messages), 1)
            self.assertIn("我整理了 2 条 Mac mini 自动化更新：", sent_messages[0])
            self.assertIn("任务一", sent_messages[0])
            self.assertIn("任务二", sent_messages[0])
            self.assertNotIn("\n", sent_messages[0])
            self.assertNotIn("\n\n---\n\n", sent_messages[0])

    def test_explicit_balance_period_does_not_push_fresh_low_balances(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            balance_path = tmp_path / "promo_balance_status.json"
            runs_path.write_text(json.dumps({"tasks": {}}, ensure_ascii=False), encoding="utf-8")
            balance_path.write_text(
                json.dumps(
                    {
                        "status": "warning",
                        "source_generated_at": "2026-07-26 08:10:00",
                        "summary": {"low_balance_count": 2, "source_is_stale": False},
                        "low_balance_items": [
                            {
                                "platform": "美团",
                                "store_name": "丽泽门店",
                                "balance": 184.58,
                                "threshold": 200,
                            },
                            {
                                "platform": "饿了么",
                                "store_name": "望京店",
                                "balance": 47.68,
                                "threshold": 200,
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            args.promo_balance_period = "上午"
            original_loader = self.notifier.load_promo_balance_alert_tasks
            try:
                self.notifier.load_promo_balance_alert_tasks = lambda: original_loader(balance_path)

                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_promo_balance_alert_tasks = original_loader

            self.assertEqual(payload["notification_count"], 0)
            args.promo_balance_period = "下午"
            self.assertEqual(self.notifier.notify(args)["notification_count"], 0)

    def test_generic_notifier_does_not_push_low_balance_refreshes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            balance_path = tmp_path / "promo_balance_status.json"
            runs_path.write_text(json.dumps({"tasks": {}}, ensure_ascii=False), encoding="utf-8")
            balance_path.write_text(
                json.dumps(
                    {
                        "status": "warning",
                        "source_generated_at": "2026-07-26 09:15:00",
                        "summary": {"low_balance_count": 1, "source_is_stale": False},
                        "low_balance_items": [
                            {"platform": "饿了么", "store_name": "望京店", "balance": 47.68, "threshold": 200}
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                    "promo_balance_period": "",
                },
            )()
            original_loader = self.notifier.load_promo_balance_alert_tasks
            try:
                self.notifier.load_promo_balance_alert_tasks = lambda: original_loader(balance_path)
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_promo_balance_alert_tasks = original_loader

            self.assertEqual(payload["notification_count"], 0)

    def test_notify_skips_stale_low_balance_alert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            balance_path = tmp_path / "promo_balance_status.json"
            balance_path.write_text(
                json.dumps(
                    {
                        "status": "stale",
                        "source_generated_at": "2026-07-26 08:10:00",
                        "summary": {"low_balance_count": 2, "source_is_stale": True},
                        "low_balance_items": [
                            {"platform": "美团", "store_name": "丽泽门店", "balance": 184.58, "threshold": 200}
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            tasks = self.notifier.load_promo_balance_alert_tasks(balance_path)

            self.assertEqual(tasks, {})

    def test_send_weixin_prefers_ops_notify(self) -> None:
        original_notify_with_result = self.notifier.ops_notify.notify_with_result
        try:
            calls: list[str] = []
            self.notifier.ops_notify.notify_with_result = lambda message: (calls.append(message) and False) or (
                True,
                "wecom errcode=0 errmsg=ok",
            )

            delivered, output = self.notifier.send_weixin("测试消息", "weixin", "missing-hermes")
        finally:
            self.notifier.ops_notify.notify_with_result = original_notify_with_result

        self.assertTrue(delivered)
        self.assertEqual(output, "ops_notify: wecom errcode=0 errmsg=ok")
        self.assertEqual(calls, ["测试消息"])

    def test_send_weixin_reports_ops_notify_failure(self) -> None:
        original_notify_with_result = self.notifier.ops_notify.notify_with_result
        original_run = self.notifier.subprocess.run
        try:
            self.notifier.ops_notify.notify_with_result = lambda message: (
                False,
                "wecom errcode=93000 errmsg=invalid webhook",
            )

            class Result:
                returncode = 1
                stdout = "hermes not configured"

            self.notifier.subprocess.run = mock.Mock(return_value=Result())
            with mock.patch.object(self.notifier.ops_notify,'legacy_fallback_enabled',return_value=False):
                delivered, output = self.notifier.send_weixin("测试消息", "weixin", "missing-hermes")
            self.notifier.subprocess.run.assert_not_called()
        finally:
            self.notifier.ops_notify.notify_with_result = original_notify_with_result
            self.notifier.subprocess.run = original_run

        self.assertFalse(delivered)
        self.assertIn("wecom errcode=93000", output)
        self.assertNotIn("hermes not configured", output)

    def test_notify_backs_off_when_weixin_cooldown_is_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.realtime_order_income": {
                                "status": "failed",
                                "message": "实时单量收入采集失败。",
                                "step": "发布工作台云端数据",
                                "finished_at": "2026-07-02 10:31:17",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": False,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            calls: list[str] = []
            original_loader = self.notifier.load_policy_rows
            original_sender = self.notifier.send_weixin
            try:
                self.notifier.load_policy_rows = lambda: dict(self.notifier.DIRECT_TASK_ROWS)
                self.notifier.send_weixin = (
                    lambda message, target, hermes_bin: calls.append(message)
                    or (False, "hermes send: Weixin send failed: iLink sendmessage rate limited; cooldown active for 30.0s")
                )
                first = self.notifier.notify(args)
                second = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader
                self.notifier.send_weixin = original_sender

            self.assertEqual(first["notification_count"], 1)
            self.assertFalse(first["notifications"][0]["delivered"])
            self.assertGreaterEqual(first["cooldown_until"] - time.time(), 1700)
            self.assertEqual(first["consecutive_failures"], 1)
            self.assertEqual(first["sent"], {})
            self.assertTrue(second["skipped_by_cooldown"])
            self.assertEqual(len(calls), 1)

    def test_notify_uses_exponential_backoff_for_repeated_ilink_rate_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.realtime_order_income": {
                                "status": "failed",
                                "message": "实时单量收入采集失败。",
                                "step": "发布工作台云端数据",
                                "finished_at": "2026-07-02 10:31:17",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            state_path.write_text(
                json.dumps({"sent": {}, "cooldown_until": 0, "consecutive_failures": 2}, ensure_ascii=False),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": False,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            original_loader = self.notifier.load_policy_rows
            original_sender = self.notifier.send_weixin
            try:
                self.notifier.load_policy_rows = lambda: dict(self.notifier.DIRECT_TASK_ROWS)
                self.notifier.send_weixin = (
                    lambda message, target, hermes_bin: (
                        False,
                        "hermes send: Weixin send failed: iLink sendmessage rate limited; cooldown active for 30.0s",
                    )
                )
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader
                self.notifier.send_weixin = original_sender

            self.assertEqual(payload["consecutive_failures"], 3)
            self.assertGreaterEqual(payload["cooldown_until"] - time.time(), 7100)

    def test_historical_realtime_success_is_not_replayed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.realtime_order_income": {
                                "status": "success",
                                "message": "实时单量收入采集完成。",
                                "step": "发布工作台云端数据",
                                "finished_at": "2026-07-01 11:31:17",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: dict(self.notifier.DIRECT_TASK_ROWS)
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(payload["notification_count"], 0)

    def test_notify_skips_unknown_unconfigured_tasks_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "unknown.task": {
                                "status": "success",
                                "message": "完成。",
                                "step": "未知任务",
                                "finished_at": "2026-07-01 11:31:17",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: {}
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(payload["notification_count"], 0)

    def test_notify_includes_schedule_issue_without_policy_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(json.dumps({"tasks": {}}, ensure_ascii=False), encoding="utf-8")
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            self.notifier.load_schedule_issue_tasks = lambda: {
                "schedule.com.summer.operation.morning": {
                    "status": "missing",
                    "message": "已经过了计划时间，但没看到今天的运行账本或日志。",
                    "step": "上午运营一键采集",
                    "finished_at": "2026-07-01",
                }
            }
            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: {}
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(payload["notification_count"], 1)
            self.assertIn("上午运营一键采集", payload["notifications"][0]["message"])

    def test_notify_deduplicates_schedule_issue_when_runtime_task_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "ops.morning_collection": {
                                "status": "failed",
                                "message": "上午运营一键采集异常结束，退出码：1。",
                                "step": "launchd 包装器",
                                "finished_at": "2026-07-02 08:18:55",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            self.notifier.load_schedule_issue_tasks = lambda: {
                "schedule.com.summer.operation.morning": {
                    "status": "failed",
                    "message": "上午运营一键采集异常结束，退出码：1。",
                    "step": "上午运营一键采集",
                    "finished_at": "2026-07-02 08:18:55",
                    "extra": {"launchd_label": "com.summer.operation.morning"},
                }
            }
            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: dict(self.notifier.DIRECT_TASK_ROWS)
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(payload["notification_count"], 1)
            self.assertEqual(payload["notifications"][0]["task_id"], "ops.morning_collection")

    def test_notify_keeps_schedule_issue_when_mapped_runtime_task_is_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_path = tmp_path / "runs.json"
            state_path = tmp_path / "state.json"
            log_path = tmp_path / "log.json"
            runs_path.write_text(
                json.dumps(
                    {
                        "tasks": {
                            "growth.promo_budget": {
                                "status": "success",
                                "message": "晚餐预算全部步骤完成。",
                                "step": "晚餐预算汇总",
                                "finished_at": "2026-08-09 17:18:27",
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            state_path.write_text(
                json.dumps(
                    {
                        "sent": {
                            "growth.promo_budget": "success|2026-08-09 17:18:27|晚餐预算全部步骤完成。|晚餐预算汇总"
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = type(
                "Args",
                (),
                {
                    "runs": str(runs_path),
                    "state": str(state_path),
                    "log": str(log_path),
                    "target": "weixin",
                    "hermes_bin": "hermes",
                    "seed": False,
                    "dry_run": True,
                    "no_write": False,
                    "include_unconfigured": False,
                },
            )()
            self.notifier.load_schedule_issue_tasks = lambda: {
                "schedule.com.summer.operation.evening": {
                    "status": "missing",
                    "message": "已经过了计划时间，但没看到今天的运行账本或日志。",
                    "step": "晚间预算任务",
                    "finished_at": "2026-08-09 17:18:27",
                    "extra": {
                        "launchd_label": "com.summer.operation.evening",
                        "latest_due_at": "2026-08-10 16:30:00",
                    },
                }
            }
            original_loader = self.notifier.load_policy_rows
            try:
                self.notifier.load_policy_rows = lambda: dict(self.notifier.DIRECT_TASK_ROWS)
                payload = self.notifier.notify(args)
            finally:
                self.notifier.load_policy_rows = original_loader

            self.assertEqual(payload["notification_count"], 1)
            self.assertEqual(payload["notifications"][0]["task_id"], "schedule.com.summer.operation.evening")
            self.assertIn("晚间预算任务", payload["notifications"][0]["message"])

    def test_morning_already_success_is_not_reemitted_when_balance_refreshes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs_path = root / "runs.json"
            state_path = root / "state.json"
            log_path = root / "log.json"
            runs_path.write_text(json.dumps({
                "tasks": {
                    "ops.morning_collection": {
                        "status": "success",
                        "step": "汇总",
                        "message": "上午运营一键采集完成。",
                        "finished_at": "2026-12-17 08:32:47",
                    }
                },
                "events": [],
            }, ensure_ascii=False), encoding="utf-8")
            state_path.write_text(json.dumps({
                "sent": {
                    "ops.morning_collection": 'morning-final|["2026-12-17", "success", []]'
                }
            }, ensure_ascii=False), encoding="utf-8")
            downgraded_payload = {
                "date": "2026-12-17",
                "status": "attention",
                "updated_at": "2026-12-17 08:32:47",
                "categories": [{"name": "推广余额与证据", "items": [{"name": "双平台余额巡检", "status": "partial", "detail": ""}]}],
                "counts": {"success": 25, "partial": 1},
                "task_message": "上午运营一键采集完成。",
            }
            args = SimpleNamespace(
                runs=str(runs_path), state=str(state_path), log=str(log_path),
                target="weixin", hermes_bin="hermes", seed=False, dry_run=False,
                no_write=False, include_unconfigured=False,
            )
            at_1032 = self.notifier.datetime(2026, 12, 17, 10, 32, tzinfo=self.notifier.ZoneInfo("Asia/Shanghai")).timestamp()
            with mock.patch.object(self.notifier, "load_policy_rows", return_value=dict(self.notifier.DIRECT_TASK_ROWS)), \
                 mock.patch.object(self.notifier.morning_result_report, "build_payload", return_value=downgraded_payload), \
                 mock.patch.object(self.notifier.time, "time", return_value=at_1032), \
                 mock.patch.object(self.notifier, "send_weixin") as send:
                payload = self.notifier.notify(args)
            self.assertEqual(payload["notification_count"], 0)
            send.assert_not_called()

    def test_structured_reports_are_not_concatenated_into_single_chunk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs_path = root / "runs.json"
            state_path = root / "state.json"
            log_path = root / "log.json"
            now_dt = self.notifier.datetime(2026, 12, 17, 10, 32, tzinfo=self.notifier.ZoneInfo("Asia/Shanghai"))
            runs_path.write_text(json.dumps({
                "tasks": {
                    "ops.morning_collection": {
                        "status": "success",
                        "step": "汇总",
                        "message": "上午运营一键采集完成。",
                        "finished_at": "2026-12-17 08:32:47",
                    },
                    "ops.realtime_order_income": {
                        "status": "success",
                        "step": "汇总",
                        "message": "实时单量收入采集完成。",
                        "finished_at": "2026-12-17 10:31:49",
                    },
                },
                "events": [],
            }, ensure_ascii=False), encoding="utf-8")
            morning_payload = {
                "date": "2026-12-17",
                "status": "success",
                "updated_at": "2026-12-17 08:32:47",
                "categories": [{"name": "工作台发布", "items": [{"name": "正式看板发布", "status": "success", "detail": ""}]}],
                "counts": {"success": 1},
                "task_message": "上午运营一键采集完成。",
            }
            args = SimpleNamespace(
                runs=str(runs_path), state=str(state_path), log=str(log_path),
                target="weixin", hermes_bin="hermes", seed=False, dry_run=False,
                no_write=False, include_unconfigured=False,
            )
            sent_chunks: list[str] = []
            with mock.patch.object(self.notifier, "load_policy_rows", return_value=dict(self.notifier.DIRECT_TASK_ROWS)), \
                 mock.patch.object(self.notifier.morning_result_report, "build_payload", return_value=morning_payload), \
                 mock.patch.object(self.notifier.time, "time", return_value=now_dt.timestamp()), \
                 mock.patch.object(self.notifier, "send_weixin", side_effect=lambda msg, *_: (sent_chunks.append(msg) or True, "ok")):
                payload = self.notifier.notify(args)
            self.assertEqual(payload["notification_count"], 2)
            self.assertEqual(len(sent_chunks), 2)
            self.assertTrue(sent_chunks[0].startswith("【上午运营分类报告"))
            self.assertNotIn("【实时数据采集成功】", sent_chunks[0])
            self.assertTrue(sent_chunks[1].startswith("【实时数据采集成功】"))


if __name__ == "__main__":
    unittest.main()
