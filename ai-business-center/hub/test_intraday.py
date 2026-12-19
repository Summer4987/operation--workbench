import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import intraday as it


def row(a,b):
    return dict(total=(a+b,(a+b)*2500),channels={'美团':(a,a*2500),'淘宝闪购':(b,b*2500)})


class Watch(unittest.TestCase):
    def test_offset(self):
        x=it.explain('甲',row(40,20),row(25,40),None,{},datetime.now())
        self.assertTrue(x['risk'])
        self.assertIn('美团少了 15 单',x['reason'])
        self.assertIsNone(it.explain('乙',row(2,1),row(0,1),None,{},datetime.now()))

    def test_period(self):
        x=it.explain('甲',row(50,50),row(50,51),(80,96),{},datetime.now())
        self.assertEqual(x['trend'],'本段转弱')
        self.assertIsNone(it.explain('甲',row(50,50),row(50,51),(80,105),{},datetime.now()))
        x=it.explain('甲',row(50,50),row(30,50),(90,60),{},datetime.now())
        self.assertEqual(x['trend'],'正在追回')

    def test_price(self):
        x=it.explain('甲',row(10,10),dict(row(10,10),total=(20,30000)),None,{},datetime.now())
        self.assertIn('客单降低',x['reason'])

    def test_direct(self):
        def doc(day,time,count):
            stamp=day+' '+time
            rows=[dict(store=k+'店',orders=count,income=20*count) for k in it.DIRECT]
            return json.dumps(dict(generated_at=stamp,pospal=dict(status='ok',generated_at=stamp,
                today=dict(date=day,stores=rows))))
        with TemporaryDirectory() as d:
            folder=Path(d)
            (folder/'latest.json').write_text(doc('2026-12-15','12:31',30))
            before=folder/'2026-12-14.jsonl'
            before.write_text(doc('2026-12-14','12:24',50))
            now=datetime.fromisoformat('2026-12-15T12:35:00+08:00')
            self.assertNotIn('days',it.scan(folder,now,{},True))
            before.write_text(doc('2026-12-14','12:32',50))
            x=it.scan(folder,now,{},True)
            self.assertEqual((x['days'],len(x['alerts'])),(1,5))
            self.assertFalse(it.scan(folder,now.replace(hour=14),{},True)['alerts'])
            (folder/'2026-12-08.jsonl').write_text(doc('2026-12-08','12:32',30))
            self.assertEqual(it.scan(folder,now,{},True)['days'],7)

    def test_full_day_closed(self):
        import insights
        rows={('光谷',p,'2026-12-16'):dict(orders=0,income=0,negative=3,samples=3) for p in insights.PLATFORMS}
        rows['光谷','美团','2026-12-09']=dict(orders=30,income=800)
        self.assertFalse(insights.diagnose(rows,'光谷','美团','2026-12-16'))
        rows['光谷','淘宝闪购','2026-12-16']['orders']=1
        self.assertTrue(insights.diagnose(rows,'光谷','美团','2026-12-16'))
        with TemporaryDirectory() as d:
            folder=Path(d)
            for day,n in [(15,30),(16,0)]:
                date=f'2026-12-{day}'
                stamp=date+' 20:01'
                stores=[dict(store=k,orders=n,income=20*n) for k in it.DIRECT]
                raw=json.dumps(dict(generated_at=stamp,pospal=dict(status='ok',generated_at=stamp,today=dict(date=date,stores=stores))))
                (folder/(date+'.jsonl')).write_text(raw)
            (folder/'latest.json').write_text(raw)
            r=it.scan(folder,datetime(2026,12,16,20,3),{},True)
            self.assertEqual(set(r['closedStores']),it.DIRECT)
            self.assertFalse(r['alerts'] or r['recovered'] or r['pending'])

    def test_two_periods(self):
        from unittest.mock import patch
        now=datetime(2026,12,16,14,1)
        def point(day,hour,n):
            return now.replace(day=day,hour=hour),{'滨江':row(n//2,n-n//2)}
        with TemporaryDirectory() as d, patch.object(it,'frame') as frame, patch.object(it,'snapshots') as snapshots:
            folder=Path(d)
            (folder/'latest.json').write_text('{}')
            data={9:dict([point(9,13,47),point(9,14,49)]),
                  15:dict([point(15,13,55),point(15,14,61)]),
                  16:dict([point(16,13,38)])}
            snapshots.side_effect=lambda f,day,direct:data[day.day]
            def run(n):
                frame.return_value=point(16,14,n)
                return it.scan(folder,now,{},False)
            a,=run(44)['alerts']
            self.assertEqual((a['days'],a['orders'],a['trend']),(1,-17,'持续下滑'))
            self.assertEqual(run(47)['alerts'][0]['trend'],'正在追回')
            a,=run(38)['alerts']
            self.assertEqual(len(a['history']),2)
            self.assertEqual(run(61)['recovered'][0]['name'],'滨江')
            del data[15][now.replace(day=15)]
            self.assertTrue(run(61)['pending'])
            self.assertFalse(run(61)['recovered'])
            self.assertEqual(run(38)['alerts'][0]['days'],7)

    def test_close(self):
        import dispatch
        from unittest.mock import patch
        now=datetime(2026,12,15,23,59)
        with TemporaryDirectory() as d, patch.object(it,'frame') as frame, patch.object(it,'snapshots') as history:
            folder=Path(d)
            (folder/'latest.json').write_text('{}')
            for direct in (True,False):
                at=now.replace(hour=20,minute=1)
                history.return_value={at.replace(day=8):{'甲':row(50,50)}}
                frame.return_value=at,{'甲':row(20,20)}
                g=it.scan(folder,now,{},direct)
                self.assertTrue(g['closed'] and not g['stale'] and g['alerts'])
                b=dict(today='today',day='day',changes=[g],direct={},franchise={},chat={},recap=None,promotion={})
                self.assertFalse(list(dispatch.sources(b)))
                self.assertTrue(list(dispatch.sources(b,display=True)))
                self.assertNotIn('at',it.scan(folder,now.replace(day=16,hour=0),{},direct))
                frame.return_value=at.replace(hour=19,minute=31),{'甲':row(20,20)}
                g=it.scan(folder,now,{},direct)
                self.assertTrue(g['closing'] and g['stale'] and not g['closed'])

    def test_partial_closed_independent_platform(self):
        from unittest.mock import patch
        now=datetime(2026,12,16,15,5)
        with TemporaryDirectory() as d, patch.object(it,'frame') as frame, patch.object(it,'snapshots') as snapshots:
            folder=Path(d)
            (folder/'latest.json').write_text('{}')
            # 昨天五一广场 美团 25 单、淘宝 30 单；今天美团停业 0 单、淘宝涨到 40 单
            snapshots.side_effect=lambda f,day,direct:{
                datetime(day.year,day.month,day.day,15,1):{'五一广场':row(25,30)}
            } if day.day!=16 else {}
            frame.return_value=datetime(2026,12,16,15,1),{'五一广场':row(0,40)}
            r=it.scan(folder,now,{},False,closed_platforms={('五一广场','美团'):'依据记忆：美团当日停业'})
            # 不应因美团 0 单报整店下滑
            self.assertFalse(any(a['risk'] for a in r['alerts']))
            # 应独立评估淘宝闪购增长
            self.assertEqual(len(r['partialClosed']),1)
            pc=r['partialClosed'][0]
            self.assertEqual((pc['name'],pc['closedPlatform'],pc['openPlatform'],pc['openOrders']),('五一广场','美团','淘宝闪购',40))
            self.assertEqual(pc['comparisons'][0]['deltaOrders'],10)
            # 若淘宝闪购自身大幅下滑（30 -> 15），则仅按淘宝独立预警
            frame.return_value=datetime(2026,12,16,15,1),{'五一广场':row(0,15)}
            r2=it.scan(folder,now,{},False,closed_platforms={('五一广场','美团'):'依据记忆：美团当日停业'})
            self.assertEqual(len(r2['alerts']),1)
            self.assertTrue(r2['alerts'][0]['risk'])
            self.assertEqual(r2['alerts'][0]['independentPlatform'],'淘宝闪购')
            self.assertEqual(r2['alerts'][0]['orders'],-15)

    def test_weekend_uses_last_week_only(self):
        from unittest.mock import patch
        # 2026-12-19 is Saturday, 2026-12-20 is Sunday; 2026-12-21 is Monday
        self.assertEqual(it.compare_days(datetime(2026,12,19).date()),(7,))
        self.assertEqual(it.compare_days(datetime(2026,12,20).date()),(7,))
        self.assertEqual(it.compare_days(datetime(2026,12,21).date()),(7,1))
        for weekend_day, last_week_day, prev_day in [(19, 12, 18), (20, 13, 19)]:
            now=datetime(2026,12,weekend_day,14,5)
            with TemporaryDirectory() as d, patch.object(it,'frame') as frame, patch.object(it,'snapshots') as snapshots:
                folder=Path(d)
                (folder/'latest.json').write_text('{}')
                # 前一天(周五/周六) 80单，上周同日 40单；今天 40单 -> 周末只比上周，不应因比前一天少40单报警
                by_day={
                    prev_day:{datetime(2026,12,prev_day,14,1):{'滨江':row(40,40)}},
                    last_week_day:{datetime(2026,12,last_week_day,14,1):{'滨江':row(20,20)}},
                    weekend_day:{},
                }
                snapshots.side_effect=lambda f,day,direct:by_day.get(day.day,{})
                frame.return_value=datetime(2026,12,weekend_day,14,1),{'滨江':row(20,20)}
                res=it.scan(folder,now,{},False)
                self.assertEqual(res['compareDays'],[7])
                self.assertEqual([c['days'] for c in res['comparisons']],[7])
                self.assertFalse(res['alerts'])
                self.assertFalse(res['recovered'])
                self.assertFalse(res['pending'])
                # 当较上周同日明显下滑时，以 days=7 触发
                frame.return_value=datetime(2026,12,weekend_day,14,1),{'滨江':row(8,8)}
                res_drop=it.scan(folder,now,{},False)
                self.assertEqual(len(res_drop['alerts']),1)
                self.assertEqual(res_drop['alerts'][0]['days'],7)
                self.assertTrue(res_drop['alerts'][0]['reason'].startswith('较上周同期，'))
                # 单平台未营业独立核算在周末也只保留上周同日对比
                frame.return_value=datetime(2026,12,weekend_day,14,1),{'滨江':row(0,25)}
                res_pc=it.scan(folder,now,{},False,closed_platforms={('滨江','美团'):'美团当日停业'})
                self.assertEqual(len(res_pc['partialClosed']),1)
                self.assertEqual([c['days'] for c in res_pc['partialClosed'][0]['comparisons']],[7])
                self.assertEqual(res_pc['partialClosed'][0]['comparisons'][0]['deltaOrders'],5)

class Checks(unittest.TestCase):
    def test_evidence(self):
        import fieldcheck
        x=({'牛肉饭'},False,20,30)
        y=({'鸡肉饭'},False,32,32)
        report=''.join(fieldcheck.compare([x]*5+[y]*6,[x]*5))
        self.assertIn('少了 6 笔',report)
        self.assertIn('实付中位数',report)
        self.assertIn('送达的中位数',report)
        self.assertNotIn('实付中位数',''.join(fieldcheck.compare([x]*5,[({'牛肉饭'},False,None,None)]*5)))
        with self.assertRaises(ValueError):
            fieldcheck.sample(dict(store='甲店',platform='美团',date='2026-01-01'),'乙','2026-01-01',660,750)

    def test_order_identity(self):
        import fieldcheck
        from unittest.mock import patch
        doc=dict(store='甲店',date='2026-01-01',platform='美团',captured_at='2026-01-01T14:00',
                 total=2,pages=[dict(text='#5\n#5\n')])
        row=dict(id='a',number=5,order_time='01-01 11:11',items=[],canceled=False)
        with patch('fieldcheck.evidence.parse_record',return_value=[row,dict(row,id='b')]):
            self.assertEqual(len(fieldcheck.sample(doc,'甲','2026-01-01',660,750)),2)
        with patch('fieldcheck.evidence.parse_record',return_value=[row,row]):
            with self.assertRaises(ValueError):
                fieldcheck.sample(doc,'甲','2026-01-01',660,750)
