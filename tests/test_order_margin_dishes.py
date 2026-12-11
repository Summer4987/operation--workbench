from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import analyze_order_margin_snapshots as orders
import order_margin_dishes as dishes


MAIN = "炙烤安格斯牛五花饭"
SIDE = "招牌黄油土豆泥"


def parse(platform, text):
    return orders.parse_record({
        "store": "银泰城店", "platform": platform, "date": "2026-12-11",
        "captured_at": "2026-12-11T22:00:00+08:00", "total": 1,
        "pages": [{"text": text}],
    }, {}, normalize_name=lambda name, _: name.strip())


class DishSalesTests(unittest.TestCase):
    def test_combines_platform_sales_before_dividing_and_charges_bundle_sides(self):
        meituan = parse("美团", f"""#1
12-11 12:00:00下单
订单编号：123
2种商品，共3件
收起
{MAIN}(招牌拌饭汁)
¥40.00x2¥60.0
{SIDE}
¥10.00x1¥10.0
打包费
预计收入
￥56.00
""")
        eleme = parse("饿了么", f"""#1
单号:
123
下单时间: 12-11 12:00:00
1种商品，共1件
人气套餐
x1
¥32.00
套餐{MAIN}/{SIDE}
预计收入
预计收入=一条说明
¥22.00
商家优惠后金额
¥28.00
技术服务费(佣金)
-¥2.00
配送服务费
-¥4.00
""")
        cost = {f"{MAIN}(招牌拌饭汁)": Decimal(12), MAIN: Decimal(12), SIDE: Decimal(4)}
        result = dishes.combine(dishes.summarize(data, cost.get) for data in (meituan, eleme))
        self.assertEqual(result, [dict(dish=MAIN, quantity=3, margin=30 / 70, status="ok")])

    def test_refunds_excluded_and_missing_bundle_cost_does_not_hide_sales(self):
        item = dict(name="双人套餐", quantity=1, line_amount="50", parts=[
            dict(name=MAIN, quantity=1), dict(name="配菜", quantity=1),
            dict(name="滇味牛肝菌牛肉饭", quantity=1),
        ])
        order = dict(items=[item], income="40", canceled=False, refunded=False)
        totals = dishes.summarize([order, {**order, "refunded": True}], lambda name: None)
        self.assertEqual(dishes.combine([totals]), [
            dict(dish=MAIN, quantity=1, margin=None, status="missing_cost"),
            dict(dish="牛肝菌牛肉饭", quantity=1, margin=None, status="missing_cost"),
        ])

    def test_zero_price_and_canonical_main_names(self):
        self.assertEqual(dishes.main_dish("🥩现烤牛排配黄油土豆泥-板腱（生重130g）"), "现烤板腱配黄油土豆泥")
        self.assertEqual(dishes.main_dish("「招牌」炙烤眼肉牛排饭[香菜藤椒酱]"), "炙烤谷饲眼肉牛排饭")
        self.assertEqual(dishes.main_dish("草饲眼肉牛排饭"), "草饲眼肉牛排饭")
        for name in ("牛排饭选购指南⬇️", "🥩加一份炙烤牛五花饭", "招牌黄油土豆泥"):
            self.assertIsNone(dishes.main_dish(name))
        order = dict(items=[dict(name=MAIN, quantity=2, line_amount="0", parts=[])],
                     income="2", canceled=False, refunded=False)
        rows = dishes.combine([dishes.summarize([order], lambda name: Decimal(1))])
        self.assertEqual(rows, [dict(dish=MAIN, quantity=2, margin=None, status="missing_income")])
