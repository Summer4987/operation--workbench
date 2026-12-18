"""End-to-end tests for unified approval queue, hard guardrails, execution linkage, and chat boundaries."""
import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import approvals
import center
import dialogue
import hub
import watches

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import execute_approved_action as executor


class ApprovalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.hub_root = self.base / 'hub-private'
        self.prod_root = self.base / 'production'
        self.prod_root.mkdir(parents=True, exist_ok=True)
        self.orig_now = hub.now
        hub.now = lambda: '2026-12-17T20:00:00+08:00'

    def tearDown(self):
        hub.now = self.orig_now
        self.tmp.cleanup()

    def _run(self, body, owner=True):
        return hub.run(body, root=self.hub_root, owner=owner)

    def test_guardrails_reject_unsafe_proposals(self):
        # Paused Eleme store fixture
        fleet = self.prod_root / 'outputs/eleme_bid_fleet/latest.json'
        fleet.parent.mkdir(parents=True, exist_ok=True)
        fleet.write_text(json.dumps({'day': '2026-12-17', 'stores': [
            {'shopId': '544830199', 'name': '望京店', 'paused': True},
            {'shopId': '545055537', 'name': '滨江店', 'paused': False, 'budget': 15000},
        ]}, ensure_ascii=False))

        # 1. Paused store budget adjust blocked
        with self.assertRaises(ValueError):
            self._run({'action': '提交审批', 'kind': 'budget_adjust', 'scope': '望京', 'platform': '淘宝闪购',
                       'period': '晚餐', 'targetBudget': 180, 'reason': '测试暂停店加预算'})
        # 2. Over delta >100 yuan blocked
        with self.assertRaises(ValueError):
            self._run({'action': '提交审批', 'kind': 'budget_adjust', 'scope': '滨江', 'platform': '淘宝闪购',
                       'period': '晚餐', 'beforeBudget': 150, 'targetBudget': 280, 'reason': '大幅加预算'})
        # 3. Activity subsidy delta >2 yuan blocked, and non-whitelisted activity types (e.g. 满减/折扣) blocked
        with self.assertRaises(ValueError):
            self._run({'action': '提交审批', 'kind': 'activity_adjust', 'scope': '滨江', 'platform': '美团',
                       'activityType': '神券/追加补贴', 'beforeValue': 1.5, 'afterValue': 4.0, 'reason': '大幅加券'})
        for forbidden_act in ('满减档位', '折扣力度', '一口价'):
            with self.assertRaises(ValueError):
                self._run({'action': '提交审批', 'kind': 'activity_adjust', 'scope': '滨江', 'platform': '美团',
                           'activityType': forbidden_act, 'beforeValue': 2.0, 'afterValue': 3.0, 'reason': '白名单外活动应拦截'})
        # 4. Removed budget_retry and disabled review_reply are both blocked
        with self.assertRaises(ValueError):
            self._run({'action': '提交审批', 'kind': 'budget_retry', 'scope': '全品牌', 'platform': '双平台',
                       'period': '晚餐', 'reason': '已移除补跑入口'})
        with self.assertRaises(ValueError):
            self._run({'action': '提交审批', 'kind': 'review_reply', 'scope': '滨江', 'platform': '美团',
                       'reviewDay': '2026-12-16', 'actionMode': '回复差评',
                       'replyText': '非常抱歉让您久等了，门店已立即复盘出餐流程，期待下次给您满意体验。', 'reason': '已关闭差评自动回复'})

    def test_budget_adjust_full_lifecycle_watch_linkage_and_rollback(self):
        # Propose valid budget adjust
        item = self._run({
            'action': '提交审批', 'kind': 'budget_adjust', 'scope': '滨江', 'platform': '淘宝闪购',
            'period': '晚餐', 'beforeBudget': 150, 'targetBudget': 180, 'reason': '晚高峰消耗偏快，补足30元预算',
        })
        self.assertEqual(item['status'], '待审批')
        self.assertTrue(item['rollbackPlan']['supported'])

        # Non-owner cannot approve
        with self.assertRaises(ValueError):
            self._run({'action': '批准执行', 'id': item['id'], 'fingerprint': item['fingerprint'], 'actor': 'AI助手'}, owner=False)
        # Wrong fingerprint rejected
        with self.assertRaises(ValueError):
            self._run({'action': '批准执行', 'id': item['id'], 'fingerprint': 'bad-fp'}, owner=True)

        # Owner approves on web workbench
        approved = self._run({'action': '批准执行', 'id': item['id'], 'fingerprint': item['fingerprint'], 'note': '同意上调30元'})
        self.assertEqual(approved['status'], '已批准待执行')

        # Worker executes and verifies readback -> auto-attaches a 7-day watch with action marker
        with closing(hub.connect(self.hub_root)) as db:
            ran = approvals.process_queue(
                db, hub, self.prod_root,
                runner=lambda target, root: {
                    'state': 'verified', 'method': 'mock-readback',
                    'detail': '回读确认为 180 元', 'beforeObserved': 150, 'afterObserved': 180,
                },
            )
        self.assertEqual(ran, 1)
        view = self._run({'action': '审批列表'})
        done = next(x for x in view['items'] if x['id'] == item['id'])
        self.assertEqual(done['status'], '已核实生效')
        self.assertTrue(done['watchId'].startswith('W'))

        # Verify auto-created watch has action marker
        dash = self._run({'action': '驾驶舱'})
        w = next(x for x in dash['watches'] if x['id'] == done['watchId'])
        self.assertEqual(w['scope'], '滨江')
        self.assertEqual(w['days'], 7)
        self.assertTrue(any(a.get('approvalId') == item['id'] for a in w['actions']))

        # One-click rollback creates a reverse pending approval
        rb = self._run({'action': '发起回滚', 'id': item['id']})
        self.assertEqual(rb['status'], '待审批')
        self.assertEqual(rb['params']['targetBudget'], 150)
        self.assertEqual(rb['rollbackOf'], item['id'])

    def test_review_reply_disabled_and_legacy_items_cancelled(self):
        # 1. Manual sync action is rejected
        with self.assertRaises(ValueError):
            self._run({'action': '同步待回复差评'})

        # 2. Seed legacy pending & approved review_reply items and verify cancellation + execution block
        self._run({'action': '审批列表'})
        with closing(hub.connect(self.hub_root)) as db, db:
            approvals.save(db, [
                {
                    'id': 'A0000000001', 'kind': 'review_reply', 'kindLabel': '差评自动回复',
                    'status': '待审批', 'scope': '金融城', 'platform': '美团',
                    'fingerprint': 'fp1', 'auditLog': [],
                },
                {
                    'id': 'A0000000002', 'kind': 'review_reply', 'kindLabel': '差评自动回复',
                    'status': '已批准待执行', 'scope': '万象城', 'platform': '美团',
                    'fingerprint': 'fp2', 'auditLog': [],
                },
            ])

        # Owner cannot approve legacy review_reply item
        with self.assertRaises(ValueError):
            self._run({'action': '批准执行', 'id': 'A0000000001', 'fingerprint': 'fp1'})

        # Executor refuses review_reply directly even in dry-run
        res_exec = executor.run_approval(
            {'id': 'A0000000002', 'kind': 'review_reply', 'status': '执行中', 'approvedBy': '老板'},
            self.prod_root, dry_run=True,
        )
        self.assertEqual(res_exec['state'], 'failed')
        self.assertEqual(res_exec['method'], 'disabled')

        # Worker queue auto-cancels disabled kind instead of executing
        with closing(hub.connect(self.hub_root)) as db:
            ran = approvals.process_queue(db, hub, self.prod_root)
            self.assertEqual(ran, 0)
            cancelled = approvals.cancel_review_reply_approvals(db, hub.now())
            self.assertEqual(cancelled, ['A0000000001'])

        view = self._run({'action': '审批列表'})
        self.assertEqual(view['pending'], 0)
        self.assertEqual(view['running'], 0)
        self.assertTrue(all(x['status'] == '已取消' for x in view['items']))

    def test_expiry_and_executor_idempotency(self):
        item = self._run({
            'action': '提交审批', 'kind': 'activity_adjust', 'scope': '朝阳门', 'platform': '美团',
            'activityType': '神券/追加补贴', 'beforeValue': 1.5, 'afterValue': 2.0, 'reason': '提升老客转化',
        })
        # Dry-run executor verifies guardrails cleanly without writing to live platforms
        stub = dict(item, status='执行中', approvedBy='老板')
        import activity_executor
        self.assertIsNotNone(activity_executor._validate_guardrails('满减档位', 5, 6))
        self.assertIsNotNone(activity_executor._validate_guardrails('神券/追加补贴', 1.0, 3.5))
        self.assertIsNone(activity_executor._validate_guardrails('神券/追加补贴', 1.5, 2.0))
        # Non-macmini real execution must refuse safely
        res_guard = executor.run_approval(stub, self.prod_root, dry_run=False)
        self.assertEqual(res_guard['state'], 'manual_required')

        # Auto-sync unreplied negative reviews is disabled and adds nothing
        rp = self.prod_root / 'outputs/review_pages/latest.json'
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps({
            'scopes': {
                'eleme_headquarters': {
                    'platform': '饿了么', 'account_type': 'headquarters', 'reviews_status': 'ready',
                    'records': [
                        {'review_id': '99001122', 'platform': '饿了么', 'store': '中关村', 'store_id': '1319765091',
                         'date': '2026-12-16', 'rating': 2.0, 'content': '饭有点凉了，而且送达太慢了', 'replied': False, 'negative': True, 'source_account': 'eleme_headquarters'},
                    ],
                },
            }
        }, ensure_ascii=False))
        with closing(hub.connect(self.hub_root)) as db:
            self.assertEqual(approvals.sync_unreplied_reviews(db, hub, self.prod_root, hub.now()), 0)

        # Advance clock > 24h -> auto-expires
        hub.now = lambda: '2026-12-19T00:01:00+08:00'
        with self.assertRaises(ValueError):
            self._run({'action': '批准执行', 'id': item['id'], 'fingerprint': item['fingerprint']})

    def test_chat_allows_watch_creation_and_blocks_approval_execution(self):
        # Chat approval execution MUST be refused
        res_block = dialogue.conversation(hub, self.hub_root, {'channel': 'owner', 'event': 'e1', 'text': '批准 A1234567890'})
        self.assertIn('网页工作台', res_block['text'])

        # Chat watch creation succeeds
        res_watch = dialogue.conversation(hub, self.hub_root, {'channel': 'owner', 'event': 'e2', 'text': '盯着朝阳门美团老客转化7天'})
        self.assertIn('已创建监测观察', res_watch['text'])
        self.assertIn('朝阳门', res_watch['text'])
        dash = self._run({'action': '驾驶舱'})
        self.assertTrue(any(w['scope'] == '朝阳门' and w['days'] == 7 for w in dash['watches']))

        # Chat pending approval query works read-only
        self._run({
            'action': '提交审批', 'kind': 'activity_adjust', 'scope': '滨江', 'platform': '美团',
            'activityType': '减配送费', 'beforeValue': 1.0, 'afterValue': 2.0, 'reason': '测试待审批查询',
        })
        res_list = dialogue.conversation(hub, self.hub_root, {'channel': 'owner', 'event': 'e3', 'text': '待审批'})
        self.assertIn('待你审批 1 项', res_list['text'])

    def test_suggest_from_task_for_activity_budget_and_review(self):
        # 1. Valid activity adjustment within +-2 yuan -> ready=True
        t_act = {
            'id': 'T1111111111', 'kind': 'task', 'scope': '安贞', 'title': '美团 · 经营复盘优先排查',
            'signal': 'recap', 'observed': '2026-12-16',
            'feedback': '我把神券追加补贴从1.5元调整至2元试试',
            'delivery': '核心回答：建议将美团神券追加补贴从1.5元调至2元，观察7天老客转化变化。',
        }
        sug = approvals.suggest_from_task(self.prod_root, t_act, '2026-12-17')
        self.assertIsNotNone(sug)
        self.assertTrue(sug['ready'])
        self.assertEqual(sug['kind'], 'activity_adjust')
        self.assertEqual(sug['payload']['activityType'], '神券/追加补贴')
        self.assertEqual(sug['payload']['beforeValue'], 1.5)
        self.assertEqual(sug['payload']['afterValue'], 2.0)

        # 2. Activity adjustment exceeding +-2 yuan -> suppressed (None)
        t_over = dict(t_act, feedback='把神券从1元提到5元', delivery='核心回答：建议把神券从1元提到5元')
        self.assertIsNone(approvals.suggest_from_task(self.prod_root, t_over, '2026-12-17'))

        # 3. Non-allowlisted activity (满减) -> suppressed (None)
        t_forbid = dict(t_act, feedback='把满减从20减5改成20减8', delivery='核心回答：建议满减从5元调至8元')
        self.assertIsNone(approvals.suggest_from_task(self.prod_root, t_forbid, '2026-12-17'))

        # 4. Budget adjustment -> ready=True
        t_bud = {
            'id': 'T2222222222', 'kind': 'task', 'scope': '滨江', 'title': '淘宝闪购 · 推广分析',
            'signal': 'orders', 'observed': '2026-12-16',
            'feedback': '把晚餐预算从150元调至180元',
            'delivery': '核心回答：淘宝闪购晚高峰消耗偏快，建议晚餐预算从150元调至180元。',
        }
        sug_b = approvals.suggest_from_task(self.prod_root, t_bud, '2026-12-17')
        self.assertIsNotNone(sug_b)
        self.assertTrue(sug_b['ready'])
        self.assertEqual(sug_b['kind'], 'budget_adjust')
        self.assertEqual(sug_b['payload']['targetBudget'], 180)
        self.assertEqual(sug_b['payload']['period'], '晚餐')

        # 5. Review reply suggestion is disabled -> returns None
        t_rev = {
            'id': 'T3333333333', 'kind': 'task', 'scope': '朝阳门', 'title': '美团 · 差评排查',
            'signal': 'review', 'observed': '2026-12-16',
            'feedback': '给我写一段差评回复文案',
            'delivery': '核心回答：建议及时诚恳回复。\n回复建议：非常抱歉让您久等了，已立即复盘出餐流程并加强高峰备餐衔接，期待下次给您满意体验。',
        }
        self.assertIsNone(approvals.suggest_from_task(self.prod_root, t_rev, '2026-12-17'))

        # 6. hub.run('查看') exposes approvalSuggestion for signal task
        created = self._run({'action': '建单', 'scope': '安贞', 'title': '美团 · 转化排查', 'goal': '排查转化'}, owner=True)
        with closing(hub.connect(self.hub_root)) as db, db:
            t_claim = hub.change(db, {'action': '领取', 'id': created['id'], 'rev': created['rev'], 'actor': '经营调查员'}, extra={'signal': 'conversion', 'observed': '2026-12-16'})
            hub.change(db, {'action': '提交', 'id': t_claim['id'], 'rev': t_claim['rev'], 'actor': '经营调查员',
                            'delivery': '核心回答：建议将门店新客立减从2元调至3元观察效果。'})
        viewed = self._run({'action': '查看', 'id': created['id']})
        self.assertIsNotNone(viewed.get('approvalSuggestion'))
        self.assertTrue(viewed['approvalSuggestion']['ready'])
        self.assertEqual(viewed['approvalSuggestion']['payload']['activityType'], '门店新客立减')


if __name__ == '__main__':
    unittest.main()
