import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime
import json
import hub
import center
import promotion
import dispatch
import diagnosis
from test_center import fixture


class Workbench(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.private=self.root/'private'
        self.db=hub.connect(self.private)
        self.addCleanup(self.db.close)

    def test_periods(self):
        def at(t):
            return datetime.fromisoformat('2026-01-02T'+t+':00+08:00')
        for t in ['10:30','12:29','17:00','19:59']:
            self.assertIsNone(promotion.closed_period(at(t)))
        self.assertEqual(promotion.closed_period(at('12:30')),('2026-01-02','lunch'))
        self.assertEqual(promotion.closed_period(at('20:00')),('2026-01-02','dinner'))
        self.assertEqual(promotion.closed_period(at('10:29')),('2026-01-01','dinner'))
        path=self.root/'outputs/bid_ai'
        path.mkdir(parents=True)
        for meal,time,amount in [('lunch','13:15',9000),('dinner','20:15',13000)]:
            row=dict(name='滨江店',lastSnapshot=[amount,amount+1000,60],edits=[[704,10]])
            (path/('2026-01-01-'+meal+'-review.json')).write_text(json.dumps(
                dict(at='2026-01-01T'+time,meal=meal,rows={'mt:test':row})))
        def read():
            return promotion.recap(self.root,self.root,at('08:00'))['reports']['美团']
        self.assertEqual(read()['spend'],4000)
        self.assertEqual(read()['rows'][0]['edits'],1)
        (path/'2026-01-01-lunch-review.json').unlink()
        self.assertFalse(read()['rows'])
        f=self.root/promotion.FILES['淘宝闪购']
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(dict(generatedAt=int(at('12:30').timestamp()*1000),day='2026-01-02',
             stores=[dict(name='清河店',shopId='1',spend=800,expected=2000,simulation=True)])))
        result=promotion.recap(self.root,self.root,at('12:45'))
        self.assertFalse(result['at'])
        self.assertEqual(result['reports']['淘宝闪购']['spend'],800)

    def test_no_pace_inference(self):
        path=self.root/'outputs/bid_ai'
        path.mkdir(parents=True)
        row=dict(name='清河店',lastSnapshot=[150,10000,60],edits=[],points=[])
        second=dict(row,name='望京店',points=[[633,150,300,60]])
        (path/'2026-01-02-lunch-review.json').write_text(json.dumps(
            dict(at='2026-01-02T13:15',meal='lunch',rows={'el:one':row,'el:two':second})))
        r=promotion.recap(self.root,self.root,datetime.fromisoformat('2026-01-02T14:00+08:00'))
        x=r['reports']['淘宝闪购']
        self.assertEqual(x['plan'],20000)
        self.assertEqual({a['label'] for a in x['rows']},{'盘中记录提前结束','缺盘中记录'})
        for a in x['rows']:
            self.assertIn('手动推广计划',dispatch.solve(('d','午餐推广','清河','淘宝闪购','推广经理'),a)[1])

    def test_jobs(self):
        stamp=hub.now()
        b=dict(today=stamp[:10],day='y',changes=[dict(alerts=[dict(risk=True,name='清河',zero=True,reason='零单',action='查营业')])],
               chat={},direct={},franchise={},promotion={},recap=None)
        with patch('dispatch.read',side_effect=lambda *_:json.loads(json.dumps(b))):
            for _ in range(2):
                dispatch.process(self.db,self.root,stamp)
            x=dispatch.view(self.db,self.root,stamp)['assignments']
            self.assertEqual(len(x),1)
            self.assertEqual(x[0]['rev'],1)
            b['changes'][0]['alerts'][0]['reason']='新情况'
            self.assertFalse(dispatch.view(self.db,self.root,stamp)['assignments'])
            dispatch.process(self.db,self.root,stamp)
            self.assertEqual(dispatch.view(self.db,self.root,stamp)['assignments'][0]['rev'],2)

    def test_every_signal(self):
        board=fixture(self.private)
        root=self.root/'production'
        f=root/'business-report-dashboard/data/unified_daily.csv'
        lines=f.read_text().splitlines()
        for i,l in enumerate(lines):
            if board['day'] in l:
                fields=l.split(',')
                fields[3]=str(int(fields[4])*12)
                lines[i]=','.join(fields)
        f.write_text('\n'.join(lines))
        for _ in range(2):
            with self.db:
                b=center.refresh(self.db,root,hub,board['updated'],['望京','清河'])
            self.assertEqual(len(b['alerts']),6)
            self.assertEqual(len(set(a['task'] for a in b['alerts'])),6)
            self.assertTrue(all(a['analysis']['plan'] for a in b['alerts']))
            self.assertEqual(len(hub.latest(self.db)),6)

    def test_analysis_before_auto_assign_time(self):
        board=fixture(self.private)
        root=self.root/'production'
        early=board['updated'][:10]+'T08:20:00+08:00'
        with self.db:
            b=center.refresh(self.db,root,hub,early,['望京','清河'])
        self.assertTrue(b['alerts'])
        self.assertTrue(all(a.get('analysis',{}).get('plan') for a in b['alerts']))
        self.assertTrue(all('task' not in a for a in b['alerts']))
        ready_time=board['updated'][:10]+'T08:40:00+08:00'
        with self.db:
            b2=center.refresh(self.db,root,hub,ready_time,['望京','清河'])
        self.assertTrue(b2['alerts'])
        self.assertTrue(all('task' in a for a in b2['alerts']))

    def test_tail(self):
        a=dict(orders=30,income=1200)
        x=dict(at='2026-01-01T21:30',n=30,middle=30,income=1200,tail=10,maxIncome=360)
        with patch('evidence.orders',side_effect=[x,dict(x,tail=0,maxIncome=40)]):
            lead,plan,_=diagnosis.ticket(self.root,'望京','美团',['a','b'],a,dict(a,income=900))
            self.assertIn('大额订单',lead)
            self.assertIn('大单单列',plan)
