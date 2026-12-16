import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import center
import director
import hub
import insights as ix
import investigate
import store_advisor


class StoreAdvisorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'private'
        self.prod = self.root.parent / 'production'
        self.today = hub.now()[:10]
        self.day = ix.shift(self.today, -1)
        self.stamp = self.today + 'T13:00:00+08:00'
        self._build_base_data()

    def _write_json(self, rel_path, doc):
        p = self.prod / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False))

    def _build_base_data(self):
        data = self.prod / 'business-report-dashboard/data'
        data.mkdir(parents=True, exist_ok=True)
        for prefix in ('', 'direct_'):
            (data / (prefix + 'unified_reviews.csv')).write_text('store,platform,date,rating,negative\n')
        fields = [
            'store', 'platform', 'date', 'orders', 'income', 'impressions',
            'visit_conversion', 'order_conversion', 'new_customer_orders',
            'old_customer_orders', 'new_customer_order_conversion', 'old_customer_order_conversion',
        ]
        rows_csv = [','.join(fields)]
        # Build 14 days for 3 stores:
        # 望京 美团: conversion leak (promo visits steady, order_conversion drops, orders & ROI drop)
        # 望京 淘宝闪购: will be marked paused in memory
        # 清河 美团: margin erosion (netProfit < 0, high subsidy, ticket down) - later test switching to 冲量期
        # 安贞 美团: healthy & scale up (ROI good, profit good, lunch lag in bid_ai)
        for i in range(14):
            d = ix.shift(self.day, -i)
            recent = i < 7
            # 望京 美团
            wj_orders = 60 if recent else 85
            wj_conv = 0.14 if recent else 0.21
            rows_csv.append(f"望京店,美团,{d},{wj_orders},{wj_orders*26},3000,0.14,{wj_conv},20,40,{0.10 if recent else 0.17},0.22")
            # 望京 饿了么
            rows_csv.append(f"望京店,饿了么,{d},45,{45*24},1500,0.12,0.18,15,30,0.15,0.20")
            # 清河 美团 (high spend + negative net profit; orders UP slightly to test 冲量期 difference)
            qh_orders = 95 if recent else 82
            qh_ticket = 20 if recent else 24
            rows_csv.append(f"清河店,美团,{d},{qh_orders},{qh_orders*qh_ticket},3500,0.15,0.20,35,60,0.18,0.22")
            rows_csv.append(f"清河店,饿了么,{d},50,{50*23},1800,0.12,0.18,15,35,0.15,0.20")
            # 安贞 美团 (healthy scale-up)
            az_orders = 100 if recent else 88
            rows_csv.append(f"安贞店,美团,{d},{az_orders},{az_orders*28},3600,0.16,0.22,30,70,0.19,0.24")
            rows_csv.append(f"安贞店,饿了么,{d},55,{55*25},1900,0.13,0.19,18,37,0.16,0.21")

            # Promo ROI files
            self._write_json(f'outputs/promo_roi/{d}.json', {
                'date': d,
                'items': [
                    {'store': '望京店', 'platform': '美团', 'date': d, 'status': 'ok', 'spend': 280, 'roi': 5.2 if recent else 8.1, 'promo_visits': 190 if recent else 185},
                    {'store': '清河店', 'platform': '美团', 'date': d, 'status': 'ok', 'spend': 420, 'roi': 4.8 if recent else 5.0, 'promo_visits': 240},
                    {'store': '安贞店', 'platform': '美团', 'date': d, 'status': 'ok', 'spend': 220, 'roi': 9.8, 'promo_visits': 160},
                ],
            })
            self._write_json(f'outputs/eleme_roi/{d}.json', {
                'date': d,
                'items': [
                    {'store': '望京店', 'platform': '饿了么', 'date': d, 'status': 'ok', 'spend': 0, 'roi': None, 'promo_visits': 0},
                    {'store': '清河店', 'platform': '饿了么', 'date': d, 'status': 'ok', 'spend': 120, 'roi': 7.5, 'promo_visits': 90},
                    {'store': '安贞店', 'platform': '饿了么', 'date': d, 'status': 'ok', 'spend': 130, 'roi': 8.0, 'promo_visits': 100},
                ],
            })
            # Order margin files
            self._write_json(f'outputs/order_margin/days/{d}.json', {
                'date': d,
                'rows': [
                    {'store': '望京店', 'platform': '美团', 'date': d, 'status': 'ok', 'order_count': wj_orders, 'income': wj_orders * 26, 'profit': 620},
                    {'store': '望京店', 'platform': '饿了么', 'date': d, 'status': 'ok', 'order_count': 45, 'income': 45 * 24, 'profit': 410},
                    {'store': '清河店', 'platform': '美团', 'date': d, 'status': 'ok', 'order_count': qh_orders, 'income': qh_orders * qh_ticket, 'profit': 350},
                    {'store': '清河店', 'platform': '饿了么', 'date': d, 'status': 'ok', 'order_count': 50, 'income': 50 * 23, 'profit': 420},
                    {'store': '安贞店', 'platform': '美团', 'date': d, 'status': 'ok', 'order_count': az_orders, 'income': az_orders * 28, 'profit': 1120},
                    {'store': '安贞店', 'platform': '饿了么', 'date': d, 'status': 'ok', 'order_count': 55, 'income': 55 * 25, 'profit': 520},
                ],
            })
            # bid_ai lunch review for 安贞 (repeated lag)
            if recent:
                self._write_json(f'outputs/bid_ai/{d}-lunch-review.json', {
                    'at': d + 'T13:05:00+08:00',
                    'meal': 'lunch',
                    'rows': {
                        'mt:101': {'name': '安贞店', 'lastSnapshot': [8000, 11000, 120], 'flags': ['封顶落后']},
                        'mt:102': {'name': '望京店', 'lastSnapshot': [14000, 12000, 150], 'flags': []},
                    },
                })

        (data / 'unified_daily.csv').write_text('\n'.join(rows_csv) + '\n')
        (data / 'direct_unified_daily.csv').write_text(','.join(fields) + '\n')

        # Activity audit snapshot
        audit_doc = {
            'schema_version': 1,
            'readonly': True,
            'date': self.day,
            'config_date': self.today,
            'captured_at': self.today + 'T08:30:00+08:00',
            'status': 'complete',
            'coverage': {'ok_pairs': 6, 'expected_pairs': 32},
            'rows': [
                {
                    'store': '望京', 'platform': '美团', 'date': self.day, 'status': 'ok',
                    'configs': {
                        'manjian': {'summary': '满60减1'},
                        'delivery_discount': {'summary': '立减3.5元'},
                        'platform_voucher': {'summary': '基础5-22元，追补1元', 'topup': 1.0, 'new_customer_topup': 0.0},
                    },
                    'expiring_soon': [],
                    'diff': [{'activity': '减配送费', 'before': '立减4.5元', 'after': '立减3.5元'}],
                    'performance': {'orders': 60, 'merchant_cost': 1100.0, 'activity_rate': 0.30, 'avg_merchant_cost': 18.3, 'breakdown': [{'name': '天天神券', 'merchant_cost': 600, 'cost_share': 0.55}]},
                },
                {
                    'store': '清河', 'platform': '美团', 'date': self.day, 'status': 'ok',
                    'configs': {
                        'manjian': {'summary': '满60减1'},
                        'delivery_discount': {'summary': '立减4.5元'},
                        'platform_voucher': {'summary': '基础5-22元，追补2.5元', 'topup': 2.5, 'new_customer_topup': 1.0},
                    },
                    'expiring_soon': [],
                    'diff': [],
                    'performance': {'orders': 95, 'merchant_cost': 2400.0, 'activity_rate': 0.38, 'avg_merchant_cost': 25.2, 'breakdown': [{'name': '天天神券', 'merchant_cost': 1200, 'cost_share': 0.50}]},
                },
                {
                    'store': '安贞', 'platform': '美团', 'date': self.day, 'status': 'ok',
                    'configs': {
                        'manjian': {'summary': '满60减1'},
                        'delivery_discount': {'summary': '立减4元'},
                        'platform_voucher': {'summary': '基础5-22元，追补1元', 'topup': 1.0, 'new_customer_topup': 1.0},
                    },
                    'expiring_soon': [],
                    'diff': [],
                    'performance': {'orders': 100, 'merchant_cost': 1600.0, 'activity_rate': 0.28, 'avg_merchant_cost': 16.0, 'breakdown': []},
                },
            ],
        }
        self._write_json(f'outputs/activity_audit/days/{self.day}.json', audit_doc)
        self._write_json('outputs/activity_audit/latest.json', audit_doc)

    def _refresh(self):
        with closing(hub.connect(self.root)) as db, db:
            center.refresh(db, self.prod, hub, self.stamp, ['望京', '清河', '安贞'])

    def test_joint_quadrants_paused_memory_and_stage_switch(self):
        self._refresh()
        # Add active owner memory pausing 望京 淘宝闪购 promotion
        hub.run({
            'action': '记忆',
            'scope': '望京店',
            'title': '望京淘宝闪购主动暂停推广',
            'category': '老板偏好',
            'content': '望京店淘宝闪购推广为老板主动暂停，暂停期间跳过推广异常，仅限淘宝闪购，待老板通知恢复。',
            'source': '老板确认',
        }, self.root, True)

        board = hub.run({'action': '驾驶舱'}, self.root, True)
        adv = board['storeAdvisor']

        # 1. 望京 美团 -> conversion_leak, 14-day trend includes activity diff marker
        wj_mt = adv['望京']['channels']['美团']
        self.assertEqual(len(wj_mt['trend']), 14)
        self.assertEqual(wj_mt['quadrant']['code'], 'conversion_leak')
        self.assertIn('暂不加价', wj_mt['promoPlan']['direction'])
        self.assertIn('补强活动承接', wj_mt['activityPlan']['direction'])
        self.assertTrue(any(e['type'] == 'activity' for e in wj_mt['trend'][-1]['events']))
        self.assertAlmostEqual(wj_mt['trend'][-1]['netProfit'], 340.0, places=1)

        # 2. 望京 淘宝闪购 -> paused from active memory
        wj_el = adv['望京']['channels']['淘宝闪购']
        self.assertEqual(wj_el['quadrant']['code'], 'promo_paused')
        self.assertIn('主动暂停', wj_el['promoPlan']['direction'])

        # 3. 安贞 美团 -> scale_up with bid_ai lunch lag evidence
        az_mt = adv['安贞']['channels']['美团']
        self.assertEqual(az_mt['quadrant']['code'], 'scale_up')
        self.assertIn('午餐', az_mt['promoPlan']['basis'])
        self.assertTrue(any(e['type'] == 'promo' for e in az_mt['trend'][-1]['events']))

        # 4. 清河 美团 -> margin_erosion under 常规经营 (profit 350 - spend 420 = -70/day)
        qh_mt = adv['清河']['channels']['美团']
        self.assertEqual(qh_mt['quadrant']['code'], 'margin_erosion')
        self.assertIn('止损', qh_mt['activityPlan']['direction'])
        self.assertIn('2.5', qh_mt['activityPlan']['actions'][0])

        # 5. Non-owner cannot set store stage
        with self.assertRaises(ValueError):
            hub.run({'action': '设置门店阶段', 'actor': '外部窗口', 'scope': '清河', 'stage': '冲量期'}, self.root, False)

        # 6. Owner sets 清河 to 冲量期 -> allows short-term loss and updates immediately
        hub.run({
            'action': '设置门店阶段',
            'scope': '清河',
            'stage': '冲量期',
            'until': ix.shift(self.today, 14),
            'note': '新菜单冲量两周',
        }, self.root, True)
        board2 = hub.run({'action': '驾驶舱'}, self.root, True)
        qh_stage = board2['storeAdvisor']['清河']['stage']
        self.assertEqual(qh_stage['stage'], '冲量期')
        self.assertTrue(qh_stage['allowShortTermLoss'])
        # Because 清河 netProfit is strictly negative (-490/wk), even in 冲量期 it flags efficiency warning
        self.assertIn('冲量期', board2['storeAdvisor']['清河']['channels']['美团']['quadrant']['summary'])

        # 7. Expired stage auto-falls back to 常规经营
        hub.run({
            'action': '设置门店阶段',
            'scope': '安贞',
            'stage': '新店爬坡',
            'until': ix.shift(self.today, -1),
            'note': '已过期',
        }, self.root, True)
        board3 = hub.run({'action': '驾驶舱'}, self.root, True)
        az_stage = board3['storeAdvisor']['安贞']['stage']
        self.assertEqual(az_stage['stage'], '常规经营')
        self.assertTrue(az_stage['expired'])

    def test_activity_cross_store_metrics_and_deep_investigation_plans(self):
        self._refresh()
        with closing(hub.connect(self.root)) as db:
            director.tick(db, hub, self.prod, True)
        dir_view = hub.run({'action': '总经理'}, self.root, True)
        wj_voucher = next(r for r in dir_view['activityAudit']['compare']['voucher'] if r['store'] == '望京')
        self.assertIn('日均60单', wj_voucher['mtPerf7'])
        self.assertIn('ROI 5.2', wj_voucher['mtPerf7'])

        # Run deep joint investigation and check promoPlan / activityPlan in case + delivery text
        task = hub.run({'action': '联合调查', 'scope': '望京', 'platform': '美团', 'focus': '经营改善'}, self.root, True)
        with closing(hub.connect(self.root)) as db:
            investigate.process(db, hub, self.prod, None, lambda _: True)
        wb = hub.run({'action': '老板工作台'}, self.root, True)
        case = next(c for c in wb['cases'] if c['id'] == task['id'])
        self.assertEqual(case['jointDiagnosis']['code'], 'conversion_leak')
        self.assertIn('暂不加价', case['promoPlan']['direction'])
        self.assertIn('补强活动承接', case['activityPlan']['direction'])
        detail = hub.run({'action': '查看', 'id': task['id']}, self.root, True)
        self.assertIn('【推广改进方案】', detail['packet'])
        self.assertIn('【门店活动改进方案】', detail['packet'])


if __name__ == '__main__':
    unittest.main()
