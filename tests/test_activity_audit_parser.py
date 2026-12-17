from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import activity_audit_parser as ap  # noqa: E402
import collect_activity_audit as collector  # noqa: E402


class ActivityAuditParserTest(unittest.TestCase):
    def test_store_name_normalization(self):
        self.assertEqual(ap.normalize_store_name("熊小小牛排饭POKEBEAR（第B2档口雅宝食堂美食城店）"), "朝阳门")
        self.assertEqual(ap.normalize_store_name("熊小小牛排饭POKEBEAR（第3档口吉祥美食城店）"), "中关村")
        self.assertEqual(ap.normalize_store_name("熊小小牛排饭POKEBEAR(第2号档口利康金桥美食城)"), "中关村")
        self.assertEqual(ap.normalize_store_name("熊小小牛排饭POKEBEAR(第4号档口川湘府美食城店)"), "清河")
        self.assertEqual(ap.normalize_store_name("熊小小牛排饭POKEBEAR(滨江店)"), "滨江")
        self.assertEqual(ap.normalize_store_name("未知测试店"), "")

    def test_parse_meituan_hq_manjian_and_delivery_and_shenquan2(self):
        mj_text = """
        60减1
        90减2
        150减3
        熊小小牛排饭POKEBEAR（万松园店）
        门店ID: 34570503
        2026-09-11至2027-09-10 到期自动延期30天
        每天 00:00-23:59
        是
        65减1
        95减2
        155减3
        熊小小牛排饭POKEBEAR（五一广场店）
        门店ID: 32744963
        2026-04-19至2027-04-18 到期自动延期30天
        每天 00:00-23:59
        否
        """
        mj = ap.parse_meituan_hq_manjian(mj_text)
        self.assertEqual(mj["万松园"]["summary"], "满60减1 | 满90减2 | 满150减3")
        self.assertTrue(mj["万松园"]["auto_renew"])
        self.assertTrue(mj["万松园"]["flow_helper"])
        self.assertEqual(mj["五一广场"]["summary"], "满65减1 | 满95减2 | 满155减3")
        self.assertFalse(mj["五一广场"]["flow_helper"])

        dl_text = """
        配送费立减4.1元
        普通配送
        熊小小牛排饭POKEBEAR（安贞店）
        门店ID: 28944820
        2026-03-17至2026-12-30
        每天 00:00-23:59
        否
        配送费立减3元
        普通配送
        熊小小牛排饭POKEBEAR（金融街店）
        门店ID: 31264210
        2026-03-20至2027-03-19 到期自动延期30天
        每天 00:00-23:59
        否
        """
        dl = ap.parse_meituan_hq_delivery(dl_text)
        self.assertEqual(dl["安贞"]["discount_amount"], 4.1)
        self.assertFalse(dl["安贞"]["auto_renew"])
        self.assertEqual(dl["安贞"]["end_date"], "2026-12-30")
        self.assertEqual(dl["金融街"]["discount_amount"], 3.0)
        self.assertTrue(dl["金融街"]["auto_renew"])

        sq2_text = """
        34062471\t熊小小牛排饭POKEBEAR(滨江店)\t
        【券门槛20元以下】商补5元，美补最高5元，库存：999999
        全时段全部门槛追补：
        追补：1.0元库存：999999
        门店新客：2.5元库存：999999
        未开启\t否\t2026-08-04 11:03:33\t报名成功
        32022526\t熊小小牛排饭POKEBEAR（保利中心店）\t
        【券门槛20元以下】商补5元，美补最高5元，库存：999999
        -\t未开启\t是\t2026-06-24 14:57:40\t报名成功
        """
        sq2 = ap.parse_meituan_hq_shenquan2(sq2_text)
        self.assertEqual(sq2["滨江"]["topup"], 1.0)
        self.assertEqual(sq2["滨江"]["new_customer_topup"], 2.5)
        self.assertFalse(sq2["滨江"]["supports_pickup"])
        self.assertEqual(sq2["保利中心"]["topup"], 0.0)
        self.assertTrue(sq2["保利中心"]["supports_pickup"])

    def test_parse_meituan_direct_and_activity_data(self):
        table = """
        1\t满减活动\t
        满60减1 | 满89减2 | 满159减3
        \t104\t详情删除修改立即延期
        2\t减配送费\t
        配送费立减6元
        \t998\t详情删除修改立即延期
        3\t折扣商品\t
        23个现有活动
        \t824\t管理
        """
        dl_detail = "2025/02/19至2027/01/09到期自动延期30天 配送费立减6元 美团承担￥1.9 、商家承担￥4.1"
        mj_detail = "2024/12/20至2027/01/12到期自动延期30天"
        cfgs = ap.parse_meituan_direct_self_table(table, dl_detail, mj_detail)
        self.assertEqual(cfgs["manjian"]["end_date"], "2027-01-12")
        self.assertEqual(cfgs["delivery_discount"]["merchant_cost"], 4.1)
        self.assertEqual(cfgs["delivery_discount"]["platform_cost"], 1.9)
        self.assertEqual(cfgs["product_discount"]["count"], 23)

        act_text = """
        已选时间：2026-12-15
        活动订单
        162
        商家活动成本
        3,978.38
        活动力度
        34.91%
        投入产出比
        1.68
        活动营业额
        11,397
        活动客单价
        41.36
        各类型活动商家成本
        天天神券
        ¥1558
        39.16%
        神抢手一口价
        ¥1193.4
        30%
        统一立减和按距离减
        ¥822.8
        20.68%
        新老客商家成本
        """
        perf = ap.parse_meituan_activity_data(act_text)
        self.assertEqual(perf["date"], "2026-12-15")
        self.assertEqual(perf["orders"], 162)
        self.assertEqual(perf["merchant_cost"], 3978.38)
        self.assertAlmostEqual(perf["activity_rate"], 0.3491, places=4)
        self.assertEqual(len(perf["breakdown"]), 3)
        self.assertEqual(perf["breakdown"][0]["name"], "天天神券")

    def test_parse_eleme_list_and_marketing_effect(self):
        list_text = """
        熊小小牛排饭POKEBEAR(五一广场店)
        长沙市 | 门店ID 541442746
        0-4km减6元，4-10km减4.5元
        补贴含平台补贴1.5元起
        生效中
        2026-12-01 至 2026-12-31
        每天
        全天
        查看详情
        熊小小牛排饭POKEBEAR(五一广场店)
        长沙市 | 门店ID 541442746
        立减4.1元，无门槛
        已暂停
        2026-04-19开始，长期有效
        """
        parsed = ap.parse_eleme_store_activity_list(list_text)
        self.assertIn("五一广场", parsed)
        self.assertEqual(parsed["五一广场"]["end_date"], "2026-12-31")
        self.assertFalse(parsed["五一广场"]["auto_renew"])
        self.assertIn("0-4km减6元", parsed["五一广场"]["summary"])

        eff_text = """
        已选时间：12-15 周二
        活动订单量
        1,300
        商家活动成本
        29,139.57
        活动顾客实付
        47,001.24
        活动客单价
        36.15
        投入产出比
        1.61
        营销力度
        44.8%
        活动总成本构成
        商家成本
        平台成本
        76.3%
        23.7%
        ￥29,139.57
        单均 ￥22.42
        ￥9,032.99
        单均 ￥6.95
        新老客商家成本
        各类活动商家成本
        1\t爆单红包\t44.3%\t￥12,914.17\t单均 ￥12.23
        2\t特价菜\t19.8%\t￥5,757.10\t单均 ￥6.94
        活动效果分析
        """
        eff = ap.parse_eleme_marketing_effect(eff_text, year_hint=2026)
        self.assertEqual(eff["date"], "2026-12-15")
        self.assertEqual(eff["orders"], 1300)
        self.assertEqual(eff["merchant_cost"], 29139.57)
        self.assertEqual(eff["platform_cost"], 9032.99)
        self.assertEqual(len(eff["breakdown"]), 2)
        self.assertEqual(eff["breakdown"][0]["name"], "爆单红包")

    def test_parse_eleme_redpacket_extra(self):
        extra_text = """
        熊小小牛排饭POKEBEAR(望京店)
        门店ID 544830199
        活动ID 10000011938191001
        固定追加
        通用
        1元
        顾客
        门店新客 1元
        生效中
        2026.12.13 - 2026.12.31
        周期：每天
        查看详情
        熊小小牛排饭POKEBEAR(望京店)
        门店ID 544830199
        活动ID 40000008148009625
        智能追加
        通用
        最高 1.5元
        商家追加：平台补贴 = 1 : 1
        生效中
        2026.12.04 - 2026.12.31
        查看详情
        熊小小牛排饭POKEBEAR(望京店)
        门店ID 544830199
        活动ID 40000008148009625
        智能追加
        通用
        最高 1.5元
        商家追加：平台补贴 = 1 : 1
        生效中
        2026.12.04 - 2026.12.31
        查看详情
        熊小小牛排饭POKEBEAR(丽泽店)
        门店ID 1341993161
        活动ID 10000011768465049
        智能追加
        通用
        最高 3元
        商家追加：平台补贴 = 1.2 : 1
        生效中
        2026.12.10 - 2027.12.09
        查看详情
        熊小小牛排饭POKEBEAR(双井店)
        门店ID 543585078
        活动ID 10000011768466073
        智能追加
        通用
        最高 3元
        商家追加：平台补贴 = 1.2 : 1
        已结束
        2026.12.10 - 2027.12.09
        查看详情
        熊小小牛排饭POKEBEAR(滨江店)
        门店ID 545055537
        活动ID 40000007728033433
        固定追加
        顾客
        门店新客 1元
        生效中
        2026.12.01 - 2026.12.31
        查看详情
        熊小小牛排饭POKEBEAR(第2号档口利康金桥美食城)
        门店ID 1319765091
        活动ID 40000008148004505
        智能追加
        通用
        最高 1.5元
        商家追加：平台补贴 = 1 : 1
        待确认
        2026.12.04 - 2026.12.31
        """
        parsed = ap.parse_eleme_redpacket_extra(extra_text)
        # 望京同时有智能追加+固定追加，且重复页按活动ID自动去重
        self.assertIn("望京", parsed)
        self.assertEqual(len(parsed["望京"]["entries"]), 2)
        self.assertEqual(parsed["望京"]["summary"], "智能最高1.5元(1:1)；固定通用1元+新客1元")
        self.assertEqual(parsed["望京"]["smart_max"], 1.5)
        self.assertEqual(parsed["望京"]["fixed_general"], 1.0)
        self.assertEqual(parsed["望京"]["new_customer_extra"], 1.0)
        self.assertEqual(parsed["望京"]["max_total_amount"], 3.5)
        self.assertEqual(parsed["望京"]["end_date"], "2026-12-31")
        # 丽泽 3 元 1.2:1 至 2027-12-09
        self.assertEqual(parsed["丽泽"]["summary"], "智能最高3元(1.2:1)")
        self.assertEqual(parsed["丽泽"]["end_date"], "2027-12-09")
        # 滨江 固定仅新客 1 元
        self.assertEqual(parsed["滨江"]["summary"], "固定新客1元")
        self.assertEqual(parsed["滨江"]["new_customer_extra"], 1.0)
        # 双井「已结束」与中关村「待确认」自动过滤
        self.assertNotIn("双井", parsed)
        self.assertNotIn("中关村", parsed)

    def test_expirations_diff_and_peak_guard(self):
        prev_doc = {
            "rows": [
                {
                    "store": "安贞",
                    "platform": "美团",
                    "configs": {
                        "delivery_discount": {"summary": "配送费立减4.1元", "end_date": "2026-12-30", "auto_renew": False}
                    },
                }
            ]
        }
        curr_rows = [
            {
                "store": "安贞",
                "platform": "美团",
                "source": "meituan_hq",
                "status": "ok",
                "configs": {
                    "delivery_discount": {"summary": "配送费立减3.5元", "end_date": "2026-12-30", "auto_renew": False},
                    "manjian": {"summary": "满60减1", "end_date": "2026-12-30", "auto_renew": True},
                },
            }
        ]
        doc = ap.build_audit_document(
            biz_date="2026-12-27",
            config_date="2026-12-28",
            captured_at="2026-12-28T08:30:00+08:00",
            rows=curr_rows,
            prev_doc=prev_doc,
        )
        # 2026-12-30 距 2026-12-28 剩 2 天 -> P0；满减有 auto_renew 不报警
        self.assertEqual(len(doc["warnings"]), 1)
        self.assertEqual(doc["warnings"][0]["level"], "P0")
        self.assertEqual(doc["warnings"][0]["activity"], "减配送费")
        self.assertEqual(len(doc["changes"]), 2)  # 减配送费改价 + 满减新增

        tz = timezone(timedelta(hours=8))
        self.assertFalse(collector.is_peak_window(datetime(2026, 12, 16, 8, 30, tzinfo=tz)))
        self.assertTrue(collector.is_peak_window(datetime(2026, 12, 16, 11, 0, tzinfo=tz)))
        self.assertFalse(collector.is_peak_window(datetime(2026, 12, 16, 14, 30, tzinfo=tz)))
        self.assertTrue(collector.is_peak_window(datetime(2026, 12, 16, 17, 50, tzinfo=tz)))
        self.assertFalse(collector.is_peak_window(datetime(2026, 12, 16, 20, 30, tzinfo=tz)))

    def test_single_platform_merge_and_previous_day_lookup(self):
        import json
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            days_dir = base / "days"
            days_dir.mkdir()
            latest_path = base / "latest.json"

            prev_day = {"date": "2026-12-15", "rows": [{"store": "安贞", "platform": "美团", "configs": {}}]}
            partial_today = {
                "date": "2026-12-16",
                "status": "partial",
                "platform_summary": {"美团总部12店": {"activity_orders": 100}},
                "rows": [{"store": "安贞", "platform": "美团", "source": "meituan_hq", "status": "ok", "configs": {}}],
            }
            (days_dir / "2026-12-15.json").write_text(json.dumps(prev_day, ensure_ascii=False), encoding="utf-8")
            (days_dir / "2026-12-16.json").write_text(json.dumps(partial_today, ensure_ascii=False), encoding="utf-8")
            latest_path.write_text(json.dumps(partial_today, ensure_ascii=False), encoding="utf-8")

            with patch.object(collector, "DAYS_DIR", days_dir), patch.object(collector, "LATEST_PATH", latest_path):
                prev = collector.load_previous_day_doc("2026-12-16")
                self.assertEqual(prev["date"], "2026-12-15")

                rows = [{"store": "安贞", "platform": "淘宝闪购", "source": "eleme_chain", "status": "ok", "configs": {}}]
                summary = {"淘宝闪购全国16店": {"orders": 1200}}
                collector.merge_existing_platform_data(
                    "2026-12-16",
                    keep_platforms={"美团"},
                    all_rows=rows,
                    platform_summary=summary,
                )
                self.assertEqual([r["platform"] for r in rows], ["美团", "淘宝闪购"])
                self.assertIn("美团总部12店", summary)
                self.assertIn("淘宝闪购全国16店", summary)

    def test_maybe_notify_p0_ignores_collection_errors_and_uses_single_arg(self):
        from unittest.mock import patch

        with patch.object(collector.subprocess, "run") as run_mock:
            # Collection errors alone must never page the owner (auto-watch handles reruns).
            collector.maybe_notify_p0({
                "captured_at": "2026-12-17T08:40:02+08:00",
                "warnings": [],
                "rows": [],
                "errors": ["淘宝闪购采集异常：页面关闭"],
            })
            run_mock.assert_not_called()

            # Business P0 warnings pass a single clean message string without --title/--body flags.
            collector.maybe_notify_p0({
                "captured_at": "2026-12-17T08:40:02+08:00",
                "warnings": [{"level": "P0", "message": "滨江美团满减将于明天到期"}],
                "rows": [],
                "errors": ["忽略采集异常"],
            })
            run_mock.assert_called_once()
            cmd = run_mock.call_args.args[0]
            self.assertEqual(len(cmd), 3)
            self.assertNotIn("--title", cmd)
            self.assertNotIn("--body", cmd)
            self.assertTrue(cmd[2].startswith("【门店活动巡检】"))
            self.assertNotIn("忽略采集异常", cmd[2])


if __name__ == "__main__":
    unittest.main()
