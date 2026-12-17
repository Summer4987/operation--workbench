from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import daily_order_margin as daily


class ReconciliationTests(unittest.TestCase):
    def test_zero_requires_stable_empty_state_and_correct_date(self):
        view = MagicMock()
        page = MagicMock()
        body = view.locator.return_value.last.inner_text
        field = view.get_by_placeholder.return_value.first
        field.input_value.return_value = "2026-12-14"
        def read():
            return daily.capture.wait_order_total(page, view, "mt", "2026-12-14")
        body.side_effect = ["加载中", "无相关订单", "无相关订单"]
        self.assertEqual(read()[1], 0)
        self.assertEqual(body.call_count, 3)
        body.side_effect = ["共 0 单\n暂无相关订单"] * 2
        self.assertEqual(read()[1], 0)
        body.side_effect = None
        for text in ["加载中", "共1单\n无相关订单", "订单编号：123\n无相关订单"]:
            body.return_value = text
            with self.assertRaises(RuntimeError):
                read()
        body.return_value = "无相关订单"
        field.input_value.return_value = "2026-12-13"
        with self.assertRaises(RuntimeError):
            read()

    def test_ele_closed_list_requires_consistent_evidence(self):
        view, page = MagicMock(), MagicMock()
        date = "2026-12-17"
        store = daily.capture.STORES["五一广场店"][1]
        body = view.locator("body")
        body.first.inner_text.return_value = "品牌版\n搜索\n" + store
        field = view.get_by_placeholder.return_value.first
        field.input_value.return_value = date
        total = view.locator(".ant-pagination-total-text").first
        total.count.return_value = 0
        state = {"empty": 1, "busy": 0}
        def element(selector):
            node = MagicMock()
            node.count.return_value = state["empty" if "img" in selector else "busy"]
            return node
        body.last.locator.side_effect = element
        closed = "关店状态\n\n今日汇总\n\n预计总收入(元)\n\n0.00"
        text = body.last.inner_text
        def read():
            return daily.capture.wait_order_total(page, view, "ele", date, store)[1]
        text.side_effect = ["单号:\n123\n下单时间: 12-16 12:00", closed, "加载中", closed, closed]
        self.assertEqual(read(), 0)
        self.assertEqual(text.call_count, 5)
        text.side_effect = None
        for invalid in ["关店状态", closed.replace("0.00", "20.00"), closed + "\n单号:\n123",
                        closed + "\n下单时间: 12-16 12:00"]:
            text.return_value = invalid
            with self.assertRaises(RuntimeError):
                read()
        text.return_value = closed
        for state["empty"], state["busy"] in [(0, 0), (1, 1)]:
            with self.assertRaises(RuntimeError):
                read()
        state["busy"] = 0
        field.input_value.return_value = "2026-12-16"
        with self.assertRaises(RuntimeError):
            read()
        field.input_value.return_value = date
        body.first.inner_text.return_value = "品牌版\n搜索\n别店"
        with self.assertRaises(RuntimeError):
            read()
        body.first.inner_text.return_value = "品牌版\n搜索\n" + store
        total.count.return_value = 1
        total.inner_text.return_value = "共 1 条"
        with self.assertRaises(RuntimeError):
            read()
        text.return_value = closed + "\n单号:\n123\n下单时间: 12-17 12:00"
        self.assertEqual(read(), 1)

    def test_juice_and_itemized_expense(self):
        costs = daily.Costs.__new__(daily.Costs)
        costs.lookups = {group: ({}, {}, [], {}) for group in daily.STORES.values()}
        for store in daily.STORES:
            for name in ["玉米汁", "Member’s Mark有机玉米汁", "山姆玉米汁"]:
                self.assertEqual(costs.unit(name, store), 5)
        def compute(fee, listed):
            text = f"""#1
单号:
123
下单时间: 12-14 12:00:00
1种商品，共2件
有机玉米汁
x2
¥20.00
预计收入
预计收入=商家优惠后金额-其他支出-技术服务费(佣金)-配送服务费
¥{listed}
商家优惠后金额
¥20.00
{fee}技术服务费(佣金)
-¥2.00
配送服务费
-¥4.00
"""
            record = dict(store="五一广场店", platform="饿了么", platform_key="ele",
                          date="2026-12-14", captured_at="2026-12-14T21:30:00",
                          total=1, pages=[dict(text=text)])
            return daily.summarize(record, costs)[0]
        fee = "其他支出\n-¥1.00\n"
        self.assertEqual(compute(fee, "13.00")["profit"], "3.00")
        self.assertEqual(compute("", "14.00")["profit"], "4.00")
        with self.assertRaises(ValueError):
            compute(fee, "14.00")
        with self.assertRaises(ValueError):
            compute("其他支出\n未知\n", "14.00")

    def test_half_avocado_uniform_cost(self):
        costs = daily.Costs.__new__(daily.Costs)
        costs.lookups = {
            group: (
                {"牛油果泡菜牛排饭": daily.Decimal("15.56")},
                {"牛油果泡菜牛排饭": daily.Decimal("15.56")},
                [(daily.plain("牛油果泡菜牛排饭"), "牛油果泡菜牛排饭", daily.Decimal("15.56"))],
                {daily.plain("牛油果泡菜牛排饭"): daily.Decimal("15.56")},
            )
            for group in set(daily.STORES.values())
        }
        for store in daily.STORES:
            for name in ["牛油果半颗", "牛油果（半颗）", "牛油果(半颗)", "加一份牛油果半颗", "半颗牛油果"]:
                self.assertEqual(costs.unit(name, store), 4)
            self.assertEqual(costs.unit("牛油果泡菜牛排饭", store), daily.Decimal("15.56"))
