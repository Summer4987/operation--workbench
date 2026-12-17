from datetime import datetime,timedelta
import unittest
from scripts import promo_safety as s,opening_ai as o
from unittest.mock import patch

class Safety(unittest.TestCase):
    def test_alert_once_and_recovery(self):
        t=datetime(2026,12,17,16,30)
        r={'淘宝闪购':dict(missing=[],failed=[],problem='读取失败',active=13,paused=3,confirmed=13)}
        state={}
        def poll(m):return s.evaluate(t+timedelta(minutes=m),r,state)
        self.assertEqual(poll(0),[])
        self.assertIn('升级',poll(10)[0])
        self.assertEqual(poll(11),[])
        r['淘宝闪购']['problem']=''
        self.assertIn('恢复',poll(13)[0])
        self.assertEqual(poll(14),[])
        self.assertIn('13/13',poll(51)[0])
        self.assertEqual(poll(52),[])

    def test_transient_stores_do_not_report_an_unannounced_recovery(self):
        t=datetime(2026,12,17,18,30)
        state={}
        for m,names in [(0,['甲']),(6,['乙']),(10,['乙']),(11,[])]:
            r={'美团':dict(missing=[],failed=names,problem='')}
            self.assertFalse(s.evaluate(t+timedelta(minutes=m),r,state))
        self.assertFalse(state['incidents'])

    def test_day_type_floor_and_chase(self):
        self.assertTrue(o.workday(datetime(2026,12,13).date(),{'2026-12-13':'上班'}))
        self.assertFalse(o.workday(datetime(2026,12,14).date(),{'2026-12-14':'休'}))
        inp={'el:1':['el',60,None,4,1.6,[],None,None,4,[],0,None,50,True]}
        with patch.object(o.ai,'invoke',return_value='{"0":-1}'):
            self.assertEqual(o.plan(datetime.now(),'lunch',inp,False)['rows']['el:1']['bid'],60)
            inp['el:1'][13]=False
            inp['el:1'][1]=50
            self.assertEqual(o.plan(datetime.now(),'lunch',inp,False)['rows']['el:1']['bid'],50)

    def test_resumed_is_not_success_or_stuck(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        t=datetime(2026,12,17,17,21)
        stamp=int(t.timestamp()*1000)
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)/s.FILES['淘宝闪购'][0]
            folder.mkdir()
            rows=[dict(shopId=str(i),name='甲',paused=i>0) for i in range(16)]
            (folder/s.FILES['淘宝闪购'][1]).write_text(json.dumps(dict(day=str(t.date()),mode='live',generatedAt=stamp,stores=rows)))
            doc=dict(lastSnapshot=dict(day=str(t.date()),status='running',accountId='a',storeId='0',planId='p'),
                     resumedDinner=dict(key='a|0|p|2026-12-17|dinner',at=stamp-120000))
            file=folder/'state-0.json'
            file.write_text(json.dumps(doc))
            r=s.inspect(Path(tmp),'淘宝闪购',t)
            self.assertEqual((r['confirmed'],r['missing'],r['resumed']),(0,[],['甲']))
            self.assertIn('已按现价恢复',s.evaluate(t,{'淘宝闪购':r},{})[0])
            doc['resumedDinner']['key']='wrong'
            file.write_text(json.dumps(doc))
            self.assertEqual(s.inspect(Path(tmp),'淘宝闪购',t)['missing'],['甲'])

    def test_lunch_opening_inspection_and_post_1020_escalation(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        t = datetime(2026, 12, 17, 10, 21)
        stamp = int(t.timestamp() * 1000)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / s.FILES['美团'][0]
            folder.mkdir()
            rows = [dict(id=str(i), name=f'店{i}', status='running', paused=i > 1) for i in range(16)]
            (folder / s.FILES['美团'][1]).write_text(json.dumps(dict(
                day='2026-12-17', on=True, readOnly=False, generatedAt=stamp - 30000, stores=rows
            )))
            (folder / 'state-0.json').write_text(json.dumps(dict(
                lastSnapshot=dict(day='2026-12-17', accountId='a', storeId='0', planId='p'),
                openingBids={'a|0|p|2026-12-17|lunch': dict(bid=50, target=50, at=stamp - 300000)},
            )))
            (folder / 'state-1.json').write_text(json.dumps(dict(
                lastSnapshot=dict(day='2026-12-17', accountId='a', storeId='1', planId='p'),
                openingBids={},
            )))
            r = s.inspect(Path(tmp), '美团', t)
            self.assertEqual((r['confirmed'], r['active'], r['paused'], r['missing']), (1, 2, 14, ['店1']))
            state = {}
            self.assertEqual(s.evaluate(t, {'美团': r}, state), [])
            alerts = s.evaluate(t + timedelta(minutes=10), {'美团': r}, state)
            self.assertEqual(len(alerts), 1)
            self.assertIn('午餐开场记录未确认：店1', alerts[0])

    def test_dinner_summary_sends_early_from_1710_when_all_confirmed(self):
        ok_reports = {
            '美团': dict(missing=[], failed=[], problem='', active=15, paused=1, confirmed=15, resumed=[]),
            '淘宝闪购': dict(missing=[], failed=[], problem='', active=13, paused=3, confirmed=13, resumed=[]),
        }
        # Before 17:10: do not send yet
        state = {}
        self.assertEqual(s.evaluate(datetime(2026, 12, 17, 17, 9), ok_reports, state), [])
        # At 17:10 with all active stores confirmed: send immediately, and never duplicate at 17:21
        msgs = s.evaluate(datetime(2026, 12, 17, 17, 10), ok_reports, state)
        self.assertEqual(len(msgs), 1)
        self.assertIn('【晚餐推广就位提醒】', msgs[0])
        self.assertIn('15/15', msgs[0])
        self.assertEqual(s.evaluate(datetime(2026, 12, 17, 17, 21), ok_reports, state), [])

        # With root provided, dinner readiness merges budget success + opening verification + balance
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pb = root / 'outputs/promo_budget_result'
            pb.mkdir(parents=True)
            (pb / 'latest_晚餐.json').write_text(json.dumps({
                'period': '晚餐', 'generated_at': '2026-12-17 16:27:30',
                'platforms': {
                    'meituan': {'total': 15, 'success_count': 15, 'failed_count': 0, 'skipped_count': 0},
                    'eleme': {'total': 16, 'success_count': 16, 'failed_count': 0, 'skipped_count': 0},
                },
            }))
            bf = root / 'outputs/bid_funds'
            bf.mkdir(parents=True)
            (bf / '2026-12-17-dinner.json').write_text(json.dumps({
                'at': int(datetime(2026, 12, 17, 17, 9).timestamp() * 1000),
                'rows': {'mt:1': {'name': '安贞店', 'autoFunded': False, 'value': 30000, 'need': 5000, 'status': ''}},
            }))
            merged = s.evaluate(datetime(2026, 12, 17, 17, 10), ok_reports, {}, root=root)
            self.assertEqual(len(merged), 1)
            self.assertIn('【晚餐推广设置】', merged[0])
            self.assertIn('全部成功（美团 15/15，淘宝闪购 16/16，已提交并读回）', merged[0])
            self.assertIn('【调价与开场就位】', merged[0])
            self.assertIn('【晚餐推广余额】', merged[0])
            self.assertIn('晚餐推广设置成功，双平台调价工作已就位', merged[0])

        # If any store is still unconfirmed at 17:10, wait until confirmed or fallback at 17:21
        partial = {
            '美团': dict(missing=['丽泽店'], failed=[], problem='', active=15, paused=1, confirmed=14, resumed=[]),
            '淘宝闪购': dict(missing=[], failed=[], problem='', active=13, paused=3, confirmed=13, resumed=[]),
        }
        state2 = {}
        self.assertEqual(s.evaluate(datetime(2026, 12, 17, 17, 10), partial, state2), [])
        self.assertEqual(s.evaluate(datetime(2026, 12, 17, 17, 20), partial, state2), [])
        fallback = s.evaluate(datetime(2026, 12, 17, 17, 21), partial, state2)
        self.assertEqual(len(fallback), 1)
        self.assertIn('未确认：丽泽店', fallback[0])

    def test_meituan_lunch_verified_recovery_requires_matching_live_evidence(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        now = datetime(2026, 12, 17, 11, 57)
        at = int(now.timestamp() * 1000)
        read = at - 120000
        saved = at - 3400000
        identity = 'a|123|manual|2026-12-17'
        label = '当前时段：午餐时段（10:00-14:00）'
        row = dict(id='abc', name='甲', bound=True, storeName='甲店', pending=0,
                   status='running', promotionStatus='running', bid=110, snapshotAt=read, resultAt=read+100)
        snap = dict(day='2026-12-17', accountId='a', storeId='123', planId='manual',
                    storeName='甲店', status='running', bidScope=label, bid=110, capturedAt=read, dataUpdatedAt=read-12000)
        event = dict(type='verified', at=saved, scope=label, opening=False, after=110)
        ledger = dict(lastAdjustmentAt=saved-2)
        doc = dict(lastSnapshot=snap, grant=dict(identity=identity), logs=[event],
                   ledgers={identity+'|'+label: ledger}, fleetResult=dict(ok=True, at=read+100))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/s.FILES['美团'][0]
            folder.mkdir()
            def inspect():
                rows = [row] + [dict(id=str(i), paused=True) for i in range(15)]
                (folder/s.FILES['美团'][1]).write_text(json.dumps(dict(
                    day=snap['day'], on=True, generatedAt=at, stores=rows)))
                (folder/'state-abc.json').write_text(json.dumps(doc))
                return s.inspect(Path(tmp), '美团', now)
            report = inspect()
            self.assertEqual((report['confirmed'], report['missing'], report['resumed']), (0, [], ['甲']))
            state = {'incidents': {'美团午餐': dict(start=at//1000-700, alert=at//1000-100)}}
            self.assertIn('盘中已回读：甲', s.evaluate(now, {'美团':report}, state)[0])
            self.assertEqual(s.evaluate(now, {'美团':report}, state), [])
            for obj, key, value in [
                (row,'resultAt',read-5000), (snap,'dataUpdatedAt',at-901000),
                (row,'pending',1), (row,'openingPending',True), (row,'bound',False),
                (ledger,'pending',{'bid':110}), (snap,'storeId','wrong'), (snap,'status','stopped'),
                (event,'simulation',True), (event,'opening',True), (event,'after',100),
                (event,'scope','晚餐时段'), (doc,'logs',[]), (doc,'state','reconcile'),
                (doc,'openingBids',{identity+'|lunch':dict(target=80,bid=90,at=saved)}),
                (doc['fleetResult'],'ok',False), (doc['grant'],'identity','other')]:
                with self.subTest(key=key), patch.dict(obj, {key:value}):
                    self.assertEqual(inspect()['missing'], ['甲'])
            row['snapshotAt'] = snap['capturedAt'] = at-901000
            self.assertEqual(inspect()['missing'], ['甲'])
