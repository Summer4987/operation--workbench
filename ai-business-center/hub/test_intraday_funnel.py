import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

import dispatch
import hub
import intraday_funnel
import intraday_funnel_probe as probe


class IntradayFunnelTest(unittest.TestCase):
    def test_qualifies_only_for_sharp_drops(self):
        # Normal / minor fluctuations never qualify
        self.assertFalse(intraday_funnel.qualifies_for_probe({'name': '滨江', 'risk': False, 'orders': -2, 'income': -60}))
        self.assertFalse(intraday_funnel.qualifies_for_probe({'name': '滨江', 'risk': True, 'orders': -4, 'income': -120}))
        # Zero-order closed platform or after closing never qualify
        self.assertFalse(intraday_funnel.qualifies_for_probe({'name': '五一广场', 'risk': True, 'zero': True, 'orders': -20, 'income': -500}))
        self.assertFalse(intraday_funnel.qualifies_for_probe({'name': '滨江', 'risk': True, 'closed': True, 'orders': -15, 'income': -400}))
        # Sharp order drop >= 8 qualifies
        self.assertTrue(intraday_funnel.qualifies_for_probe({'name': '滨江', 'risk': True, 'orders': -8, 'income': -180}))
        # Sharp income drop >= 250 qualifies
        self.assertTrue(intraday_funnel.qualifies_for_probe({'name': '滨江', 'risk': True, 'orders': -6, 'income': -260}))
        # >= 30% drop with >= 5 orders lost qualifies
        self.assertTrue(intraday_funnel.qualifies_for_probe(
            {'name': '滨江', 'risk': True, 'orders': -5, 'income': -130},
            comparison_rows=[['滨江', 10, 15, 260, 390]],
        ))

    def test_json_and_text_extractors(self):
        payload = {
            'data': {
                'list': [
                    {'shopName': '熊小小牛排饭（滨江店）', 'exposureCnt': 1520, 'visitCnt': 210, 'orderCount': 36},
                    {'shopName': '熊小小牛排饭（望京店）', 'exposureCnt': 2000, 'visitCnt': 400, 'orderCount': 90},
                ]
            }
        }
        hit = probe.extract_funnel_from_json(payload, '滨江')
        self.assertIsNotNone(hit)
        self.assertEqual(hit['impressions'], 1520)
        self.assertEqual(hit['visits'], 210)
        self.assertAlmostEqual(hit['visit_rate'], round(210 / 1520, 4))
        self.assertAlmostEqual(hit['order_rate'], round(36 / 210, 4))

        txt_hit = probe.extract_funnel_from_text('今日概况 曝光人数 1,280 进店转化率 12.5% 下单转化率 18.2%')
        self.assertEqual(txt_hit['impressions'], 1280)
        self.assertAlmostEqual(txt_hit['visit_rate'], 0.125)
        self.assertAlmostEqual(txt_hit['order_rate'], 0.182)

    def test_cooldown_hours_and_max_one_auto_trigger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spawned = []
            # Outside hours -> auto blocked
            r0 = intraday_funnel.trigger_probe(root, '滨江', '美团', '2026-12-16T22:10:00+08:00', manual=False, spawn=spawned.append)
            self.assertFalse(r0['triggered'])
            self.assertEqual(r0['status'], 'outside_hours')

            # Inside hours -> auto triggers at most 1 sharp-drop store and skips mild ones
            brief = {
                'changes': [{
                    'stale': False, 'closed': False, 'reviewOnly': False,
                    'alerts': [
                        {'name': '清河', 'risk': True, 'orders': -4, 'income': -100, 'reason': '美团少了 4 单'},
                        {'name': '滨江', 'risk': True, 'orders': -12, 'income': -340, 'reason': '美团少了 12 单'},
                        {'name': '丽泽', 'risk': True, 'orders': -10, 'income': -280, 'reason': '美团少了 10 单'},
                    ],
                }]
            }
            res = intraday_funnel.auto_trigger_for_brief(root, brief, '2026-12-16T12:30:00+08:00', spawn=spawned.append)
            self.assertTrue(res and res['triggered'])
            self.assertEqual(res['store'], '滨江')
            self.assertEqual(len(spawned), 1)

            # Write a recent ok reading -> cooldown blocks repeated auto trigger
            probe.save_day_doc(root, {
                'date': '2026-12-16',
                'attempts': 1,
                'items': {
                    '滨江|美团': {
                        'store': '滨江', 'platform': '美团', 'status': 'ok',
                        'captured_at': '2026-12-16T12:25:00+08:00',
                        'impressions': 1420, 'visits': 182, 'visit_rate': 0.1282, 'orders': 34, 'order_rate': 0.1868,
                    }
                },
            })
            r2 = intraday_funnel.trigger_probe(root, '滨江', '美团', '2026-12-16T12:40:00+08:00', manual=False, spawn=spawned.append)
            self.assertFalse(r2['triggered'])
            self.assertEqual(r2['status'], 'cooldown')

            # Format live clue against yesterday baseline
            clue = intraday_funnel.format_live_clue(
                intraday_funnel.get_item(root, '2026-12-16', '滨江', '美团'),
                {'day': {'visit_conversion': 0.132, 'order_conversion': 0.235}},
            )
            self.assertIn('盘中实测(12:25)', clue)
            self.assertIn('曝光 1,420', clue)
            self.assertIn('下单转化偏低', clue)

            # Dispatch feedback integrates live capture
            b = {'today': '2026-12-16', 'promotion': {}, 'changes': [{'alerts': [{'name': '滨江', 'risk': True, 'orders': -12, 'income': -340, 'reason': '美团少了 12 单'}]}]}
            board = {'profiles': [{'store': '滨江', 'channels': [{'name': '美团', 'day': {'visit_conversion': 0.132, 'order_conversion': 0.235}, 'week': {}}]}]}
            dispatch._enrich_ops_feedback(b, board, root)
            fb = b['changes'][0]['alerts'][0]['opsFeedback']
            self.assertTrue(fb['probeEligible'])
            self.assertTrue(any('盘中实测(12:25)' in c for c in fb['clues']))

    def test_owner_only_manual_probe_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            priv = Path(tmp) / 'private'
            with self.assertRaises(ValueError):
                hub.run({'action': '盘中流量核查', 'scope': '滨江', 'platform': '美团'}, priv, owner=False)


if __name__ == '__main__':
    unittest.main()
