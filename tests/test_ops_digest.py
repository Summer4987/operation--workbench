import json
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ops_digest as d
import ops_notify


class Digest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "ops_digest"
        self.now = datetime(2026, 12, 15, 13, 15)
        self.no_hub = self.root / "missing-hub.sqlite"

    def route(self, text, at=None):
        return d.enqueue(self.folder, text, at or self.now)

    def test_slots(self):
        self.assertEqual(list(d.SLOTS.keys()), ["09:00", "10:20", "13:15", "21:30"])
        self.assertEqual(d.SLOTS["09:00"], "早报")
        self.assertEqual(d.SLOTS["10:20"], "午餐推广就位提醒")
        self.assertEqual(d.SLOTS["21:30"], "日结")

    def test_queue(self):
        self.folder.mkdir()
        (self.folder / "enabled").touch()
        with patch.object(ops_notify, "SEND_LOG_DIR", self.root / "ops_notify"), patch.object(
                ops_notify, "send_cleaned", return_value=(True, "ok")) as send:
            self.assertTrue(ops_notify.notify("【实时数据采集成功】"))
            send.assert_not_called()
            self.assertTrue(ops_notify.notify("【登录失效】 /Users/a/secret"))
            self.assertNotIn("secret", send.call_args.args[0])
            self.assertFalse((self.root / "ops_notify").exists())

    def test_cases(self):
        for text in ["【实时数据采集成功】", "【推广巡检】午餐需留意\n安贞余额待核实",
                     "【晚间运营｜推广设置成功】\n美团：成功；成功 15/15 家",
                     "【经营调查】3 项调查有了结果",
                     "【经营调查】3 项调查有了结果，请查看。\n2026-12-16 对比上周同日，五一广场美团，建议核对当日营业与缺货时段。",
                     "【门店活动巡检】请核对活动状态\n结论：门店活动巡检发现业务提醒（即将到期 1 项、核心活动缺失 0 项）。",
                     "【工作台发布】\n• 运营看板数据生成：成功\n• 正式看板发布：成功\n\n本轮说明：上午运营一键采集完成。",
                     "【自动值守｜订单毛利统计】已恢复",
                     "【龙虾店长｜门店读取/运行故障】等待下一轮",
                     "【上午运营分类报告】\n美团预算提交：成功，失败 0", "请到老板工作台核对调查结论和待办"]:
            self.assertFalse(self.route(text), text)
        for text in ["【晚餐推广就位提醒】","验证码", "人工验证", "库存不足", "订货异常", "【晚间运营｜推广设置失败，需处理】",
                     "【技术值守】采集尚未确认恢复。", "【自动值守｜订单毛利统计】未完全恢复",
                     "【龙虾店长｜门店读取/运行故障】登录失效", "营业额严重异常", "新类型未知警报"]:
            self.assertTrue(self.route(text), text)
            self.assertFalse(self.route(text), text)

    def test_combined(self):
        msg = "【推广巡检】午餐需留意\n甲店 余额待核实\n乙店 余额3.12元，计划还需15.00元"
        self.assertNotIn("甲店", self.route(msg))
        self.assertFalse(self.route(msg.replace("3.12", "2.50")))
        self.assertTrue(self.route(msg.replace("3.12元，计划还需15.00元", "已用尽")))
        self.assertTrue(self.route(msg.replace("午餐", "晚餐")))

    def test_morning_low_balance_held_until_1020(self):
        low_msg = "【推广巡检】午餐需留意\n淘宝滨江店 余额19.45元，计划还需105.00元"
        ex_msg = "【推广巡检】午餐需留意\n美团滨江店 余额已用尽"
        auth_msg = "【推广巡检】午餐需留意\n美团滨江店 需要验证码登录"
        # 09:45–10:19 holds both low and exhausted balance for 10:20 readiness digest; auth still immediate
        self.assertFalse(self.route(low_msg, datetime(2026, 12, 15, 9, 49)))
        self.assertFalse(self.route(low_msg, datetime(2026, 12, 15, 10, 19)))
        self.assertFalse(self.route(ex_msg, datetime(2026, 12, 15, 9, 52)))
        self.assertFalse(self.route(ex_msg, datetime(2026, 12, 15, 10, 19)))
        self.assertTrue(self.route(auth_msg, datetime(2026, 12, 15, 9, 55)))
        # From 10:20 onward, both low and exhausted balance forward immediately
        self.assertTrue(self.route(low_msg, datetime(2026, 12, 15, 10, 20)))
        self.assertTrue(self.route(ex_msg, datetime(2026, 12, 15, 10, 20)))

    def test_concurrent(self):
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(map(bool, pool.map(self.route, ["【技术值守】订单毛利未恢复"] * 12))), 1)
            calls = []

            def dispatch(_):
                d.run(self.root, self.now, "13:15", lambda text: (calls.append(text) is None, "ok"), hub_db=self.no_hub)

            list(pool.map(dispatch, range(8)))
            self.assertEqual(len(calls), 1)

    def test_no_retry_on_unknown_receipt(self):
        def fail(_):
            raise TimeoutError()

        with self.assertRaises(TimeoutError):
            d.run(self.root, self.now, "13:15", fail, hub_db=self.no_hub)
        d.run(self.root, self.now, "13:15", fail, hub_db=self.no_hub)
        self.assertIn("待核对", d.run(self.root, self.now, "13:15", hub_db=self.no_hub))

    def test_totals(self):
        folder = self.root / "realtime_order_income"
        folder.mkdir()
        row = dict(target_stores=["甲"], generated_at="2026-12-15 13:02:00", status="ok",
                   summary=dict(store_count=1, platform_store_count=2, missing_count=0,
                                income_missing_count=0, account_out_count=0, total_orders=51, total_income=800))
        path = folder / "2026-12-15.jsonl"
        path.write_text(json.dumps(row))
        self.assertIn("51单", d.run(self.root, self.now, "13:15", hub_db=self.no_hub))
        row["summary"]["missing_count"] = 1
        path.write_text(json.dumps(row))
        self.assertNotIn("51单", d.run(self.root, self.now, "13:15", hub_db=self.no_hub))
        for slot in d.SLOTS:
            self.assertIn(d.SLOTS[slot], d.run(self.root, self.now, slot, hub_db=self.no_hub))

    def test_same_store_delta(self):
        folder = self.root / "realtime_order_income"
        folder.mkdir()
        a = dict(target_stores=["甲"], generated_at="2026-12-15 10:55:00", status="ok",
                 summary=dict(store_count=1, platform_store_count=2, missing_count=0,
                              income_missing_count=0, account_out_count=0, total_orders=3, total_income=10))
        direct = [dict(store=name, orders=4, income=40) for name in ("金融城", "朝阳门", "保利中心", "银泰城", "万象城")]
        b = dict(a, generated_at="2026-12-15 13:02:00", summary=dict(a["summary"], total_orders=8, total_income=80),
                 pospal=dict(status="ok", today=dict(date="2026-12-15", stores=direct)))
        (folder / "2026-12-15.jsonl").write_text(json.dumps(a) + "\n" + json.dumps(b))
        text = d.run(self.root, self.now, "13:15", hub_db=self.no_hub)
        self.assertIn("6家店全盘累计", text)
        self.assertIn("28单", text)
        self.assertNotIn("上周同期", text)

    def test_new_incident(self):
        issue = "【自动值守｜订单毛利统计】\n未恢复"
        self.assertTrue(self.route(issue))
        self.assertFalse(self.route(issue))
        self.assertFalse(self.route(issue.replace("未恢复", "已恢复")))
        self.assertTrue(self.route(issue))

    def test_failed_recovery_is_not_a_reset(self):
        issue = "结论：熊小小助手的手机端卡住了，自动重启后仍没恢复。"
        self.assertTrue(self.route(issue))
        self.assertFalse(self.route("结论：熊小小助手的手机端一小时内自动恢复了 3 次仍不正常，需要人看一下。"))
        self.assertFalse(self.route(issue))
        self.assertFalse(self.route("结论：熊小小BOT的手机端已恢复收消息。"))
        self.assertTrue(self.route(issue))

    def test_closure_memory_parsing(self):
        hub = self.root / "hub.sqlite"
        conn = sqlite3.connect(hub)
        conn.execute("CREATE TABLE versions(id TEXT, rev INTEGER, body TEXT NOT NULL, PRIMARY KEY(id,rev))")
        mem = dict(
            id="M860749E5F2", kind="memory", status="有效", scope="五一广场店",
            title="五一广场店美团12月15日至16日停业",
            content="2026年12月15日、16日五一广场店美团停业，这两天推广统计跳过，不记零消耗、不作异常。仅限美团。",
        )
        conn.execute("INSERT INTO versions VALUES (?,?,?)", ("M860749E5F2", 1, json.dumps(mem, ensure_ascii=False)))
        conn.commit()
        conn.close()
        self.assertEqual(d.closed_platforms(self.root, "2026-12-15", hub_db=hub), {("五一广场", "美团")})
        self.assertEqual(d.closed_platforms(self.root, "2026-12-16", hub_db=hub), {("五一广场", "美团")})
        self.assertEqual(d.closed_platforms(self.root, "2026-12-17", hub_db=hub), set())

    def test_balance_brief_1020(self):
        bf = self.root / "bid_funds"
        bf.mkdir()
        at_ms = int(datetime(2026, 12, 15, 10, 19).timestamp() * 1000)
        doc = dict(at=at_ms, rows={
            "mt:1": dict(name="朝阳门店", autoFunded=True, value=100, need=10000, status="偏低"),
            "el:2": dict(name="滨江店", autoFunded=False, value=1945, need=10500, status="偏低"),
            "mt:3": dict(name="五一广场店", autoFunded=False, value=0, need=9100, status="已用尽"),
            "mt:4": dict(name="安贞店", autoFunded=False, value=50000, need=10000, status=""),
        })
        (bf / "2026-12-15-lunch.json").write_text(json.dumps(doc))
        closures = self.root / "ops_digest"
        closures.mkdir()
        (closures / "closures.json").write_text(json.dumps({"items": [{"day": "2026-12-15", "store": "五一广场", "platform": "美团"}]}))
        text = d.render(self.root, "2026-12-15", "10:20", [], hub_db=self.no_hub, fleet_base=self.root)
        self.assertIn("淘宝闪购·滨江：余额 19.45元 / 计划还需 105.00元", text)
        self.assertNotIn("朝阳门", text)
        self.assertNotIn("五一广场", text)
        self.assertIn("其余门店余额充足", text)

        # When all stores are sufficient, explicitly confirm sufficiency
        doc["rows"]["el:2"]["status"] = ""
        (bf / "2026-12-15-lunch.json").write_text(json.dumps(doc))
        ok_text = d.render(self.root, "2026-12-15", "10:20", [], hub_db=self.no_hub, fleet_base=self.root)
        self.assertIn("双平台推广余额充足，无需补充", ok_text)

    def test_lunch_readiness_1020_includes_budget_and_fleet(self):
        day = "2026-12-17"
        pb = self.root / "promo_budget_result"
        pb.mkdir()
        (pb / "latest_午餐.json").write_text(json.dumps({
            "period": "午餐",
            "generated_at": f"{day} 08:32:19",
            "platforms": {
                "meituan": {"total": 15, "success_count": 15, "failed_count": 0, "skipped_count": 0},
                "eleme": {"total": 16, "success_count": 16, "failed_count": 0, "skipped_count": 0},
            },
        }))
        bf = self.root / "bid_funds"
        bf.mkdir()
        t_dt = datetime(2026, 12, 17, 10, 20)
        stamp = int(t_dt.timestamp() * 1000)
        (bf / f"{day}-lunch.json").write_text(json.dumps({"at": stamp - 60000, "rows": {
            "mt:1": {"name": "安贞店", "autoFunded": False, "value": 50000, "need": 10000, "status": ""},
        }}))
        mt_dir = self.root / "xiong-dianjin-fleet-test"
        el_dir = self.root / "xiong-eleme-fleet"
        mt_dir.mkdir()
        el_dir.mkdir()
        mt_stores = [{"id": f"m{i}", "name": f"店{i}", "status": "running", "paused": i == 15} for i in range(16)]
        el_stores = [{"shopId": f"e{i}", "name": f"店{i}", "state": "ok", "paused": i >= 13} for i in range(16)]
        (mt_dir / "fleet-public-status.json").write_text(json.dumps({
            "day": day, "on": True, "readOnly": False, "generatedAt": stamp - 30000, "stores": mt_stores,
        }))
        (el_dir / "eleme-fleet-status.json").write_text(json.dumps({
            "day": day, "mode": "live", "generatedAt": stamp - 30000, "stores": el_stores,
        }))
        for i in range(15):
            (mt_dir / f"state-m{i}.json").write_text(json.dumps({
                "lastSnapshot": {"day": day, "accountId": "a", "storeId": f"m{i}", "planId": "p"},
                "openingBids": {f"a|m{i}|p|{day}|lunch": {"bid": 50, "target": 50, "at": stamp - 300000}},
            }))
        for i in range(13):
            (el_dir / f"state-e{i}.json").write_text(json.dumps({
                "lastSnapshot": {"day": day, "accountId": "a", "storeId": f"e{i}", "planId": "p"},
                "openingBids": {f"a|e{i}|p|{day}|lunch": {"bid": 50, "target": 50, "at": stamp - 300000}},
            }))
        text = d.render(self.root, day, "10:20", [], hub_db=self.no_hub, fleet_base=self.root)
        self.assertIn("熊小小午餐推广就位提醒｜12月17日 10:20", text)
        self.assertIn("全部成功（美团 15/15，淘宝闪购 16/16，已提交并读回）", text)
        self.assertIn("美团：运行正常，开场已回读 15/15 家，暂停跳过 1 家", text)
        self.assertIn("淘宝闪购：运行正常，开场已回读 13/13 家，暂停跳过 3 家", text)
        self.assertIn("午餐推广设置成功，双平台调价工作已就位", text)

    def test_lunch_promo_five_dimensions(self):
        promo = (
            "【推广午餐汇总｜12月15日】\n"
            "美团（15店）：花 1757 元 / 计划 1837 元\n"
            "• 滨江：93/105 慢12，调12次，现1.10\n"
            "淘宝闪购（15店）：花 1502 元 / 计划 1858 元\n"
            "• 清河：112/140 慢28，调3次，现1.10\n"
            "• 光谷：148/138 快10，调2次，现0.40\n"
            "需要留意\n"
            "• 美团·金融城店：推广已暂停\n"
            "• 美团·光谷店：推广已暂停\n"
            "• 淘宝闪购·清河店：出价已到上限仍花不出去"
        )
        events = [
            dict(group="午餐", at="2026-12-15T13:00:05", text=promo),
            dict(group="巡检", at="2026-12-15T12:07:05", text="【推广巡检】午餐需留意\n美团滨江店 余额已用尽"),
        ]
        text = ops_notify.notify_text.clean(d.render(self.root, "2026-12-15", "13:15", events, hub_db=self.no_hub))
        self.assertIn("美团（15店）：1,757 / 1,837元（96%，正常）", text)
        self.assertIn("淘宝闪购（15店）：1,502 / 1,858元（81%，偏慢）", text)
        self.assertIn("消耗过快：淘宝闪购·光谷（148/138，快10）", text)
        self.assertIn("清河（112/140，慢28，出价到顶仍花不动）", text)
        self.assertIn("缺余额：美团·滨江 12:07已用尽", text)
        self.assertIn("美团·金融城/光谷 已暂停", text)
        self.assertLess(len(text), 1000)

    def test_morning_all_normal_and_no_false_discount_guess(self):
        recap_dir = self.root / "business_recap"
        recap_dir.mkdir()
        doc = dict(
            day="2026-12-14", count=2,
            metrics=dict(orders=[200, 20, 4], income=[6000, 600, 4], profit=[2400, 200, 4]),
            platforms={"淘宝闪购": 15, "美团": 5},
            stores=[
                dict(store="双井", orders=100, diff=-4, parts=[
                    dict(now=dict(income=1500), base=dict(income=1650)),
                    dict(now=dict(income=1500), base=dict(income=1650)),
                ]),
                dict(store="安贞", orders=100, diff=24, parts=[
                    dict(now=dict(income=1500), base=dict(income=1050)),
                    dict(now=dict(income=1500), base=dict(income=1050)),
                ]),
            ],
        )
        (recap_dir / "2026-12-14-daily.json").write_text(json.dumps(doc))
        rev_dir = self.root / "review_action_status"
        rev_dir.mkdir()
        (rev_dir / "latest.json").write_text(json.dumps({"status": "ok", "message": "当前评价汇总未发现待处理差评。"}))
        events = [dict(group="上午", at="2026-12-15T08:34:16",
                       text="【上午运营分类报告｜2026-12-15】\n结果更新时间：2026-12-15 08:34:03\n总览：成功 26，失败 0\n美团客服消息采集：成功；5/5 家门店完整")]
        text = d.render(self.root, "2026-12-15", "09:00", events, hub_db=self.no_hub)
        self.assertIn("26项全部成功", text)
        self.assertIn("整体平稳，无显著异常门店", text)
        self.assertNotIn("折扣", text)
        self.assertIn("昨日无待处理差评，直营客服消息采集完整", text)

    def test_morning_bundles_investigations_and_activity_notice(self):
        events = [
            dict(group="上午", at="2026-12-17T08:32:59",
                 text="【上午运营分类报告｜2026-12-17】\n结果更新时间：2026-12-17 08:32:47\n总览：成功 26，失败 0"),
            dict(group="调查", at="2026-12-17T08:35:32",
                 text=(
                     "【经营调查】2 项调查有了结果，请查看。\n"
                     "2026-12-16 对比上周同日，五一广场美团，订单 17 → 0 单，收入变化 -540.26 元。建议核对当日营业与缺货时段。\n"
                     "2026-12-16 对比上周同日，朝阳门美团，订单 165 → 151 单，收入变化 -2869.03 元。建议核对低价组合占比。\n"
                     "仅作排查，尚未确认原因。可在助手私聊问「调查结果」，或到经营中枢查看。\n"
                     "2026-12-17 08:35"
                 )),
            dict(group="活动巡检", at="2026-12-17T08:42:00",
                 text=(
                     "【门店活动巡检】请核对活动状态\n"
                     "结论：门店活动巡检发现业务提醒（即将到期 1 项、核心活动缺失 0 项）。\n"
                     "原因：滨江美团满减将于明天到期\n"
                 )),
        ]
        text = d.render(self.root, "2026-12-17", "09:00", events, hub_db=self.no_hub)
        self.assertIn("【经营调查｜2项】", text)
        self.assertIn("• 五一广场美团：订单 17 → 0 单，收入变化 -540.26 元。建议核对当日营业与缺货时段。", text)
        self.assertIn("• 朝阳门美团：订单 165 → 151 单，收入变化 -2869.03 元。建议核对低价组合占比。", text)
        self.assertIn("【门店活动】", text)
        self.assertIn("滨江美团满减将于明天到期", text)

    def test_daily_wrap_2130_gaps_and_margin(self):
        events = [
            dict(group="值守", key="值守实时单量和营业额采集", at="2026-12-15T10:39:00", text="【技术值守】实时单量和营业额采集尚未确认恢复。"),
            dict(group="采集", key="", at="2026-12-15T10:54:00", text="【实时数据采集成功】"),
            dict(group="值守", key="值守淘宝闪购推广回报采集", at="2026-12-15T21:04:00",
                 text="【技术值守】淘宝闪购推广回报采集未确认恢复，已登记技术修复单。\n原因：结果未通过完整性校验。\n影响：数据可能滞后。"),
            dict(group="待办", key="", at="2026-12-15T21:00:00",
                 text="2026-12-15 老板工作台\n7 项等你确认，1 项已超时，0 项要复查效果。\n优先核对 丽泽 淘宝闪购 2026-12-14 的调查，4 个岗位还要补充资料。\n请到老板工作台核对调查结论和待办。"),
        ]
        text = d.render(self.root, "2026-12-15", "21:30", events, hub_db=self.no_hub)
        self.assertIn("今日订单毛利：核算中，明早早报补齐", text)
        self.assertIn("7项待确认（1项已超时）", text)
        self.assertIn("1项未恢复", text)
        self.assertIn("淘宝闪购推广回报采集", text)
        self.assertNotIn("实时单量和营业额采集", text)
        self.assertIn(d.BOARD, text)

        # When margin is complete before 21:30, show the figure
        md = self.root / "order_margin/days"
        md.mkdir(parents=True)
        (md / "2026-12-15.json").write_text(json.dumps({
            "date": "2026-12-15", "status": "complete", "generated_at": "2026-12-15T21:18:30+08:00",
            "rows": [{"store": "甲", "status": "ok", "profit": 1234.5}],
        }))
        ready_text = d.render(self.root, "2026-12-15", "21:30", events, hub_db=self.no_hub)
        self.assertIn("今日订单毛利：1,234元（覆盖1店，非净利润）", ready_text)

    def test_matching_windows(self):
        folder = self.root / "realtime_order_income"
        folder.mkdir()

        def save(day, start, start_count, end_count, shop="甲"):
            def snap(stamp, count):
                return dict(
                    target_stores=[shop], generated_at=day + " " + stamp + ":00", status="ok",
                    summary=dict(store_count=1, platform_store_count=2, missing_count=0,
                                 income_missing_count=0, account_out_count=0, total_orders=count, total_income=count * 10),
                    stores=[dict(store=shop, orders=count, platforms={
                        "美团": {"orders": count, "income": count * 10},
                        "饿了么": {"orders": 0, "income": 0},
                    })],
                )

            (folder / (day + ".jsonl")).write_text("\n".join(json.dumps(s) for s in [
                snap(start, start_count), snap("11:01", start_count + 3), snap("13:01", end_count),
            ]))

        save("2026-12-15", "10:54", 20, 40)
        save("2026-12-08", "10:31", 10, 35)
        text = d.run(self.root, self.now, "13:15", hub_db=self.no_hub)
        self.assertIn("11:01–13:01", text)
        self.assertIn("-5单 / -50元", text)
        save("2026-12-08", "10:31", 10, 35, "乙")
        self.assertNotIn("较上周同期", d.run(self.root, self.now, "13:15", hub_db=self.no_hub))

    def test_zero_orders_does_not_imply_store_closure(self):
        def counts(a, b):
            return dict(target_stores=["甲"], summary=dict(total_orders=a + b), stores=[
                dict(store="甲", orders=a + b, platforms={"美团": {"orders": a}, "饿了么": {"orders": b}})])

        text = d.focus(counts(0, 32), counts(17, 33), counts(0, 25), counts(11, 25))
        self.assertIn("少18单", text)
        self.assertIn("两平台晚餐合计7单", text)
        self.assertIn("美团从17单降到0单", text)
        self.assertNotIn("停业", text)
