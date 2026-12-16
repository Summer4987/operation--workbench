import json
import tempfile
import unittest
from pathlib import Path

import activity_audit
import center
import director
import evidence
import hub
import insights as ix
import investigate
import manager
import team
from test_center import fixture


class ActivityAuditHubIntegrationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'private'
        self.prod = self.root.parent / 'production'
        self.day = fixture(self.root)['day']
        self.db = hub.connect(self.root)
        self.addCleanup(self.db.close)

    def _write_audit(self, day, store='望京', platform='美团', cost=3978.38, topup=1.5):
        doc = {
            'schema_version': 1,
            'readonly': True,
            'date': day,
            'config_date': ix.shift(day, 1),
            'captured_at': ix.shift(day, 1) + 'T08:31:00+08:00',
            'status': 'complete',
            'coverage': {'meituan_hq': 12, 'meituan_direct': 4, 'eleme': 16, 'ok_pairs': 32, 'expected_pairs': 32},
            'platform_summary': {
                '美团总部12店': {
                    'date': day,
                    'orders': 594,
                    'merchant_cost': 12832.99,
                    'activity_rate': 0.3138,
                    'avg_merchant_cost': 21.6,
                    'breakdown': [
                        {'name': '天天神券', 'merchant_cost': 5445.0, 'cost_share': 0.4243},
                        {'name': '神抢手一口价', 'merchant_cost': 3165.6, 'cost_share': 0.2467},
                    ],
                }
            },
            'warnings': [
                {
                    'level': 'P0',
                    'store': store,
                    'platform': platform,
                    'type': 'expiring',
                    'activity': '减配送费',
                    'end_date': ix.shift(day, 3),
                    'days_left': 2,
                    'message': f'{store}{platform}减配送费将于{ix.shift(day, 3)}到期（剩2天，未开自动延期）',
                }
            ],
            'changes': [
                {'store': store, 'platform': platform, 'activity': '减配送费', 'before': '立减4.1元', 'after': '立减3.5元'}
            ],
            'rows': [
                {
                    'store': store,
                    'platform': platform,
                    'source': 'meituan_direct',
                    'date': day,
                    'config_date': ix.shift(day, 1),
                    'status': 'ok',
                    'configs': {
                        'manjian': {'summary': '满60减1 | 满90减2 | 满150减3', 'end_date': '2027-01-02', 'auto_renew': True},
                        'delivery_discount': {'summary': '立减3.5元', 'end_date': ix.shift(day, 3), 'auto_renew': False},
                        'platform_voucher': {'summary': f'基础商补5-22元，全时段追补{topup}元', 'topup': topup, 'new_customer_topup': 0.0},
                    },
                    'expiring_soon': [
                        {'level': 'P0', 'activity': '减配送费', 'end_date': ix.shift(day, 3), 'days_left': 2}
                    ],
                    'diff': [{'activity': '减配送费', 'before': '立减4.1元', 'after': '立减3.5元'}],
                    'performance': {
                        'date': day,
                        'orders': 162,
                        'merchant_cost': cost,
                        'activity_rate': 0.3491,
                        'avg_merchant_cost': 24.56,
                        'breakdown': [
                            {'name': '天天神券', 'merchant_cost': 1558.0, 'cost_share': 0.3916},
                            {'name': '神抢手一口价', 'merchant_cost': 1193.4, 'cost_share': 0.3},
                        ],
                    },
                },
                {
                    'store': store,
                    'platform': '淘宝闪购',
                    'source': 'eleme_chain',
                    'date': day,
                    'config_date': ix.shift(day, 1),
                    'status': 'ok',
                    'configs': {
                        'manjian': {'summary': '满65减1', 'end_date': '2027-01-03', 'auto_renew': False},
                        'delivery_discount': {'summary': '0-4km减6元', 'end_date': '2026-12-31', 'auto_renew': False},
                        'platform_voucher': {'summary': '爆单红包·阶梯爆涨(9档商补5-22元)', 'end_date': '2026-12-31', 'auto_renew': False},
                        'platform_voucher_extra': {
                            'summary': '智能最高1.5元(1:1)；固定通用1元+新客1元',
                            'smart_max': 1.5,
                            'fixed_general': 1.0,
                            'new_customer_extra': 1.0,
                            'max_total_amount': 3.5,
                            'end_date': '2026-12-31',
                            'auto_renew': False,
                        },
                    },
                    'expiring_soon': [],
                    'diff': [],
                    'performance': None,
                },
            ],
        }
        p = self.prod / 'outputs/activity_audit/days' / (day + '.json')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False))
        (self.prod / 'outputs/activity_audit/latest.json').write_text(json.dumps(doc, ensure_ascii=False))

    def test_evidence_and_director_without_audit_keeps_original_behavior(self):
        with self.db:
            center.refresh(self.db, self.prod, hub, hub.now())
        investigate.process(self.db, hub, self.prod, None, lambda t: True)
        director.tick(self.db, hub, self.prod, True)
        view = hub.run({'action': '总经理'}, self.root, True)
        self.assertIsNone(view.get('activityAudit'))
        plan = next(iter(view['plans'].values()))
        self.assertEqual(len(plan['jobs']), 13)
        promo = next(j for j in plan['jobs'] if j['skill'] == 'promo-stack')
        self.assertEqual(promo['status'], '缺材料')

    def test_activity_audit_flows_into_evidence_manager_team_and_director(self):
        self._write_audit(self.day, store='望京', platform='美团', cost=3978.38, topup=2.0)
        self._write_audit(ix.shift(self.day, -7), store='望京', platform='美团', cost=3500.0, topup=1.5)
        # Re-write latest to target day
        latest = (self.prod / 'outputs/activity_audit/days' / (self.day + '.json')).read_text()
        (self.prod / 'outputs/activity_audit/latest.json').write_text(latest)

        with self.db:
            center.refresh(self.db, self.prod, hub, hub.now())
        investigate.process(self.db, hub, self.prod, None, lambda t: True)
        director.tick(self.db, hub, self.prod, True)
        view = hub.run({'action': '总经理'}, self.root, True)

        # 1. director 概览包含只读活动巡检、在线健康状态与跨门店对比矩阵
        audit = view.get('activityAudit')
        self.assertIsNotNone(audit)
        self.assertEqual(audit['date'], self.day)
        self.assertIn('望京', audit['stores'])
        self.assertEqual(audit['health']['expectedPairs'], 32)
        self.assertTrue(len(audit['health']['abnormal']) >= 1)
        self.assertEqual(len(audit['compare']['voucher']), 16)
        self.assertEqual(len(audit['compare']['delivery']), 16)
        self.assertEqual(len(audit['matrix']), 16)
        wj_voucher = next(r for r in audit['compare']['voucher'] if r['store'] == '望京')
        self.assertEqual(wj_voucher['mtTopup'], 2.0)
        self.assertEqual(wj_voucher['eleExtra'], '智能最高1.5元(1:1)；固定通用1元+新客1元')
        self.assertEqual(wj_voucher['eleExtraAmount'], 3.5)
        wj_delivery = next(r for r in audit['compare']['delivery'] if r['store'] == '望京')
        self.assertIn('3.5元', wj_delivery['mtSummary'])
        # 淘宝闪购只读建议能识别高追补
        ele_advice = activity_audit.advice_for(self.prod, '望京', '淘宝闪购', self.day, ticket_down=True)
        self.assertIn('淘宝爆单红包追加出资偏高', ele_advice)
        self.assertIn('不自动改动线上活动', ele_advice)

        # 2. evidence 仍保持 13 项，且望京美团 promo-stack 自动变为通过并包含拆项与对比
        wj_plan = next(p for p in view['plans'].values() if p['store'] == '望京' and p['platform'] == '美团')
        self.assertEqual(len(wj_plan['jobs']), 13)
        promo = next(j for j in wj_plan['jobs'] if j['skill'] == 'promo-stack')
        self.assertEqual(promo['status'], '通过')
        self.assertIn('天天神券', promo['detail'])
        self.assertIn('3,500.00 → 3,978.38', promo['detail'])
        self.assertIn('仅作只读分析参考，改动须老板确认', promo['detail'])

        # 3. 运营经理五岗联合调查自动包含活动巡检数据与只读建议
        cases = hub.run({'action': '老板工作台'}, self.root, True)['cases']
        wj_case = next(c for c in cases if c['scope'] == '望京' and c['platform'] == '美团')
        ops_step = wj_case['steps'][0]
        self.assertEqual(ops_step['role'], '运营经理')
        self.assertIn('活动巡检', ops_step['detail'])
        self.assertIn('不自动改动线上活动', ops_step['plan'])

        # 4. 运营经理每日排班也自动带入活动巡检摘要
        assignments = manager.view(self.db, {t['id']: t for t in hub.latest(self.db)})
        wj_assign = next(a for a in assignments if a['store'] == '望京' and a['platform'] == '美团')
        self.assertIn('减配送费', wj_assign['jobs'][0]['evidence'])
        self.assertIn('不自动改动线上活动', wj_assign['jobs'][0]['action'])


if __name__ == '__main__':
    unittest.main()
