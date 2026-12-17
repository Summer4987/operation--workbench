"""Tests for scheduled re-checks, long-term store watches, deduplication and auto-conclusions."""
import csv
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import center
import hub
import insights as ix
import watches


def _write_daily(root, rows):
    data_dir = root / 'business-report-dashboard/data'
    data_dir.mkdir(parents=True, exist_ok=True)
    fields = [
        'store', 'platform', 'date', 'orders', 'income',
        'impressions', 'visit_conversion', 'order_conversion',
        'new_customer_orders', 'old_customer_orders',
        'new_customer_order_conversion', 'old_customer_order_conversion',
    ]
    with (data_dir / 'unified_daily.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    for name in ('direct_unified_daily.csv', 'unified_reviews.csv', 'direct_unified_reviews.csv'):
        p = data_dir / name
        if not p.exists():
            p.write_text('store,platform,date,orders,income\n' if 'daily' in name else 'store,platform,date,rating,negative\n', encoding='utf-8-sig')


def _make_full_day_rows(day, overrides=None):
    overrides = overrides or {}
    out = []
    for offset in (7, 0):
        d = ix.shift(day, -offset)
        for s in ix.STORES:
            for p in ix.PLATFORMS:
                base = {
                    'store': s + '店',
                    'platform': p,
                    'date': d,
                    'orders': 50,
                    'income': 1500.0,
                    'impressions': 1000,
                    'visit_conversion': 0.25,
                    'order_conversion': 0.20,
                    'new_customer_orders': 15,
                    'old_customer_orders': 35,
                    'new_customer_order_conversion': 0.14,
                    'old_customer_order_conversion': 0.50,
                }
                if (s, p, d) in overrides:
                    base.update(overrides[(s, p, d)])
                out.append(base)
    return out


class WatchesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.hub_root = self.base / 'hub-private'
        self.prod_root = self.base / 'production'
        self.orig_now = hub.now

    def tearDown(self):
        hub.now = self.orig_now
        self.tmp.cleanup()

    def _run(self, body, owner=True):
        return hub.run(body, root=self.hub_root, owner=owner)

    def test_create_backfill_adjust_eval_and_close_with_memory(self):
        hub.now = lambda: '2026-12-17T15:00:00+08:00'
        rows = []
        for d in ('2026-12-14', '2026-12-15', '2026-12-16'):
            rows.extend(_make_full_day_rows(d, {
                ('滨江', '美团', d): {
                    'orders': 42, 'income': 1300.0,
                    'order_conversion': 0.16,
                    'new_customer_order_conversion': 0.095,
                    'old_customer_order_conversion': 0.51,
                }
            }))
        # Deduplicate by (store, platform, date)
        dedup = {}
        for r in rows:
            dedup[(r['store'], r['platform'], r['date'])] = r
        _write_daily(self.prod_root, list(dedup.values()))

        with closing(hub.connect(self.hub_root)) as db, db:
            center.refresh(db, self.prod_root, hub, '2026-12-17T08:40:00+08:00')

        # Create a 7-day long-term observation starting 12-14
        w = self._run({
            'action': '创建监测',
            'kind': 'observe',
            'scope': '滨江',
            'platform': '美团',
            'category': 'orders_conv',
            'title': '新客转化7天观察',
            'start': '2026-12-14',
            'days': 7,
            'question': '满7天确认新客转化能否回到 13.03%',
            'condition': '新客转化 >= 13.03%',
        })
        self.assertEqual(w['status'], '观察中')
        self.assertEqual(w['targetDay'], '2026-12-20')
        self.assertEqual(w['resultDate'], '2026-12-21')
        self.assertEqual(w['summary']['collectedDays'], 3)
        self.assertAlmostEqual(w['summary']['newConvAvg'], 9.5, places=1)
        self.assertAlmostEqual(w['summary']['newConvPrevAvg'], 14.0, places=1)

        # Dashboard returns enriched schedule with explicit countdown, baseline, focusMetric & targetValue
        dash = self._run({'action': '驾驶舱'})
        self.assertEqual(len(dash['watches']), 1)
        w0 = dash['watches'][0]
        sc = w0['schedule']
        self.assertIn('明天 08:35', sc['nextUpdateLabel'])
        self.assertIn('12-21 08:35', sc['resultAtLabel'])
        self.assertEqual(sc['progressText'], '已收齐 3/7 天')
        self.assertEqual(w0['focusMetric'], 'newConv')
        self.assertAlmostEqual(w0['targetValue'], 13.03, places=2)
        self.assertEqual(len(w0['timelineDays']), 7)
        self.assertIsInstance(w0['preDaily'], list)

        # Updating focusMetric and targetValue persists cleanly
        w_upd = self._run({
            'action': '更新监测',
            'id': w['id'],
            'focusMetric': 'orders',
            'targetValue': 55,
        })
        self.assertEqual(w_upd['focusMetric'], 'orders')
        self.assertAlmostEqual(w_upd['targetValue'], 55.0, places=2)
        self._run({'action': '更新监测', 'id': w['id'], 'focusMetric': 'newConv', 'targetValue': 13.03})

        # Adjust watch: record offline action + extend 2 days
        w2 = self._run({
            'action': '更新监测',
            'id': w['id'],
            'extendDays': 2,
            'actionDate': '2026-12-17',
            'actionNote': '上线新客专享券',
        })
        self.assertEqual(w2['days'], 9)
        self.assertEqual(w2['targetDay'], '2026-12-22')
        self.assertEqual(len(w2['actions']), 1)
        self.assertEqual(w2['actions'][0]['note'], '上线新客专享券')

        # Request immediate stage evaluation and run worker processing (rule fallback when ai=None)
        self._run({'action': '立即评估监测', 'id': w['id']})
        with closing(hub.connect(self.hub_root)) as db:
            ran = watches.process_pending(db, hub, self.prod_root, None)
        self.assertEqual(ran, 1)
        dash2 = self._run({'action': '驾驶舱'})
        w3 = dash2['watches'][0]
        self.assertFalse(w3['pendingEval'])
        self.assertEqual(w3['status'], '观察中')  # Mid-window stage check keeps status 观察中
        self.assertTrue(w3['needsAttention'])
        self.assertIn('新客转化率均值 9.50%', w3['summary']['conclusion'])
        self.assertEqual(dash2['watchAttention'], 1)

        # Close watch and save to long-term memory
        closed = self._run({
            'action': '结束监测',
            'id': w['id'],
            'note': '新客转化持续偏低，决定切新方案',
            'saveMemory': True,
        })
        self.assertEqual(closed['status'], '已结束')
        self.assertTrue(closed.get('memory'))
        self.assertEqual(closed['memory']['category'], '经验')

    def test_alert_deduplication_and_scope_isolation(self):
        # Watch created on 12-16, next morning 12-17 09:00 scans 12-16 report
        hub.now = lambda: '2026-12-16T15:00:00+08:00'
        # Day 12-16: 滨江 美团 has conversion drop AND negative profit; 滨江 淘宝闪购 also has conversion drop
        rows = _make_full_day_rows('2026-12-16', {
            ('滨江', '美团', '2026-12-16'): {
                'orders': 30, 'income': 900.0,
                'order_conversion': 0.10,  # -10pp vs 20%
                'new_customer_order_conversion': 0.08,
            },
            ('滨江', '淘宝闪购', '2026-12-16'): {
                'orders': 30, 'income': 900.0,
                'order_conversion': 0.10,  # -10pp vs 20%
            },
        })
        _write_daily(self.prod_root, rows)
        # Add negative profit on 滨江 美团 12-16
        margin_dir = self.prod_root / 'outputs/order_margin/days'
        margin_dir.mkdir(parents=True, exist_ok=True)
        (margin_dir / '2026-12-16.json').write_text(json.dumps({
            'date': '2026-12-16',
            'rows': [{'store': '滨江店', 'platform': '美团', 'date': '2026-12-16', 'status': 'ok', 'profit': -50.0}],
        }, ensure_ascii=False))

        # First create an active watch for 滨江 · 美团 · orders_conv on 12-16
        w = self._run({
            'action': '创建监测',
            'kind': 'observe',
            'scope': '滨江',
            'platform': '美团',
            'category': 'orders_conv',
            'title': '美团新客转化监测',
            'start': '2026-12-16',
            'days': 3,
            'question': '观察新客转化能否恢复',
        })
        # Also create a watch on 12-17 starting 12-17 for 望京 to verify yesterday's alert does NOT raise red badge
        hub.now = lambda: '2026-12-17T09:00:00+08:00'
        w_new = self._run({
            'action': '创建监测',
            'kind': 'scheduled',
            'scope': '万象城',
            'platform': '美团',
            'category': 'orders_conv',
            'title': '次日复查不误报昨日旧预警',
            'start': '2026-12-17',
            'days': 1,
            'question': '明天再看',
        })
        self.assertFalse(watches.record_suppressed(w_new, {'day': '2026-12-16', 'platform': '美团', 'code': 'recap', 'title': '昨日旧预警'}, '2026-12-17T09:00:00+08:00'))
        self.assertFalse(w_new['needsAttention'])

        # Run center.refresh (auto-assign active after 08:35)
        with closing(hub.connect(self.hub_root)) as db, db:
            board = center.refresh(db, self.prod_root, hub, '2026-12-17T09:00:00+08:00')

        tasks = self._run({'action': '列表'})
        # 1) 滨江 美团 conversion alert MUST be suppressed (no inbox task!)
        mt_conv_tasks = [t for t in tasks if t['scope'] == '滨江' and t['title'].startswith('美团 · ') and t.get('signal') == 'conversion']
        self.assertEqual(mt_conv_tasks, [])
        # 2) 滨江 淘宝闪购 conversion alert (different platform) MUST still enter inbox!
        tb_conv_tasks = [t for t in tasks if t['scope'] == '滨江' and t['title'].startswith('淘宝闪购 · ') and t.get('signal') == 'conversion']
        self.assertEqual(len(tb_conv_tasks), 1)
        # 3) 滨江 美团 profit alert (different category) MUST still enter inbox!
        mt_profit_tasks = [t for t in tasks if t['scope'] == '滨江' and t['title'].startswith('美团 · ') and t.get('signal') == 'profit']
        self.assertEqual(len(mt_profit_tasks), 1)

        # Verify suppressed alert was merged into the watch and flagged on board['alerts']
        dash = self._run({'action': '驾驶舱'})
        watch_now = next(x for x in dash['watches'] if x['id'] == w['id'])
        self.assertEqual(len(watch_now['suppressed']), 1)
        self.assertEqual(watch_now['suppressed'][0]['code'], 'conversion')
        self.assertTrue(watch_now['needsAttention'])
        sup_alert = next(a for a in board['alerts'] if a['store'] == '滨江' and a['platform'] == '美团' and a['code'] == 'conversion')
        self.assertTrue(sup_alert.get('suppressedByWatch'))
        self.assertEqual(sup_alert.get('watchId'), w['id'])

        # Close the watch -> next refresh should resume pushing 滨江 美团 conversion into inbox
        self._run({'action': '结束监测', 'id': w['id'], 'note': '已结束'})
        with closing(hub.connect(self.hub_root)) as db, db:
            center.refresh(db, self.prod_root, hub, '2026-12-17T09:35:00+08:00')
        tasks_after = self._run({'action': '列表'})
        mt_conv_after = [t for t in tasks_after if t['scope'] == '滨江' and t['title'].startswith('美团 · ') and t.get('signal') == 'conversion']
        self.assertEqual(len(mt_conv_after), 1)

    def test_scheduled_watch_due_triggers_conclusion_and_source_auto_close(self):
        hub.now = lambda: '2026-12-17T15:00:00+08:00'
        rows16 = _make_full_day_rows('2026-12-16')
        _write_daily(self.prod_root, rows16)
        with closing(hub.connect(self.hub_root)) as db, db:
            center.refresh(db, self.prod_root, hub, '2026-12-17T09:00:00+08:00')

        # Create a source investigation task and verify follow-up suggestion + auto-close on handoff
        t = self._run({'action': '联合调查', 'scope': '万象城', 'platform': '美团', 'focus': '经营改善'})
        with closing(hub.connect(self.hub_root)) as db, db:
            t_claimed = hub.change(db, {'action': '领取', 'id': t['id'], 'rev': t['rev'], 'actor': '经营调查员'})
            t_sub = hub.change(db, {'action': '提交', 'id': t['id'], 'rev': t_claimed['rev'], 'actor': '经营调查员', 'delivery': '初次诊断报告'})
        t_back = self._run({
            'action': '退回', 'id': t['id'], 'rev': t_sub['rev'], 'sha': t_sub['sha'],
            'note': '设定一个定时任务，明天再确认一下新客转化能否恢复，如果没有的话，我们明天新增新客定向的活动',
        })
        with closing(hub.connect(self.hub_root)) as db, db:
            t_c2 = hub.change(db, {'action': '领取', 'id': t['id'], 'rev': t_back['rev'], 'actor': '经营调查员'})
            hub.change(db, {'action': '提交', 'id': t['id'], 'rev': t_c2['rev'], 'actor': '经营调查员', 'delivery': '复查建议'})

        detail = self._run({'action': '查看', 'id': t['id']})
        sug = detail.get('watchSuggestion')
        self.assertIsNotNone(sug)
        self.assertEqual(sug['kind'], 'scheduled')
        self.assertEqual(sug['days'], 1)
        self.assertEqual(sug['start'], '2026-12-17')

        # Convert to watch with closeSource=True -> inbox task auto-closed
        w = self._run({'action': '创建监测', **sug, 'closeSource': True})
        self.assertTrue(w['closedSource'])
        after_t = self._run({'action': '查看', 'id': t['id']})['history'][0]
        self.assertEqual(after_t['status'], '已验收')

        # Next day 12-18 08:40: 12-17 complete report arrives -> pendingEval -> worker generates conclusion
        hub.now = lambda: '2026-12-18T08:40:00+08:00'
        rows17 = _make_full_day_rows('2026-12-17', {
            ('万象城', '美团', '2026-12-17'): {
                'orders': 55, 'income': 1680.0, 'new_customer_order_conversion': 0.145,
            },
        })
        dedup = {(r['store'], r['platform'], r['date']): r for r in rows16 + rows17}
        _write_daily(self.prod_root, list(dedup.values()))
        with closing(hub.connect(self.hub_root)) as db, db:
            center.refresh(db, self.prod_root, hub, '2026-12-18T08:40:00+08:00')
        with closing(hub.connect(self.hub_root)) as db:
            ran = watches.process_pending(db, hub, self.prod_root, None)
        self.assertEqual(ran, 1)
        dash = self._run({'action': '驾驶舱'})
        w_done = next(x for x in dash['watches'] if x['id'] == w['id'])
        self.assertEqual(w_done['status'], '待看结论')
        self.assertTrue(w_done['needsAttention'])
        self.assertIn('14.50%', w_done['summary']['conclusion'])
        self.assertIn('适用范围：万象城', w_done['experienceDraft'])

        # Ready watch automatically appears in evolution experience drafts and can be saved once.
        evo = self._run({'action': '内核进化'})
        watch_drafts = [d for d in evo['drafts'] if d.get('kind') == 'watch' and d['id'] == w['id']]
        self.assertEqual(len(watch_drafts), 1)
        saved = self._run({'action': '沉淀监测经验', 'id': w['id'], 'closeWatch': True})
        self.assertTrue(saved['id'].startswith('M'))
        self.assertEqual(saved['category'], '经验')
        evo2 = self._run({'action': '内核进化'})
        self.assertFalse(any(d['id'] == w['id'] for d in evo2['drafts']))
        dash2 = self._run({'action': '驾驶舱'})
        w_closed = next(x for x in dash2['watches'] if x['id'] == w['id'])
        self.assertEqual(w_closed['status'], '已结束')
        self.assertEqual(w_closed['memoryId'], saved['id'])

    def test_suggest_from_followup_seven_day_observe(self):
        task = {'id': 'T123', 'scope': '滨江', 'title': '美团 · 经营改善 · 2026-12-16', 'signal': 'snapshot', 'observed': '2026-12-16', 'rev': 5, 'sha': 'abc'}
        sug = watches.suggest_from_followup(task, '那你持续观察，满7天后向我推送结论', '2026-12-17')
        self.assertIsNotNone(sug)
        self.assertEqual(sug['kind'], 'observe')
        self.assertEqual(sug['days'], 7)
        self.assertEqual(sug['platform'], '美团')
        self.assertEqual(sug['start'], '2026-12-16')


if __name__ == '__main__':
    unittest.main()
