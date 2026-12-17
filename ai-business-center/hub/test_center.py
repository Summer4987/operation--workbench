import tempfile
import unittest
from contextlib import closing
from pathlib import Path
import center
import insights as ix
import hub


def fixture(root):
    source=root.parent/'production'
    data=source/'business-report-dashboard/data'
    data.mkdir(parents=True)
    stamp=hub.now()[:10]+'T13:00:00+08:00'
    day=ix.shift(stamp[:10],-1)
    for prefix in ['','direct_']:
        (data/(prefix+'unified_reviews.csv')).write_text('store,platform,date,rating,negative\n')
        with (data/(prefix+'unified_daily.csv')).open('w') as f:
            f.write('store,platform,date,income,orders\n')
            if prefix:
                continue
            for s in ['望京','清河']:
                for p in ['美团','饿了么']:
                    for i in range(15):
                        count=40 if i<3 and s=='望京' else 80
                        f.write(f'{s}店,{p},{ix.shift(day,-i)},{count*20},{count}\n')
    with closing(hub.connect(root)) as db,db:
        return center.refresh(db,source,hub,stamp,['望京','清河'])


class TestCenter(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'private'
        self.b=fixture(self.root)

    def api(self,action,**kw):
        return hub.run(dict(action=action,**kw),self.root,True)

    def test_alerts(self):
        self.assertEqual(len(self.b['alerts']),2)
        self.assertEqual(len(self.api('列表')),2)
        self.assertEqual(self.b['trend'][-1]['orders'],240)
        self.assertIsNone(self.b['trend'][-1]['profit'])
        self.assertEqual(self.b['trend'][-1]['coverage']['profit'],0)
        with closing(hub.connect(self.root)) as db,db:
            center.refresh(db,self.root.parent/'production',hub,self.b['updated'],['望京','清河'])
        self.api('追踪异常',alert=self.b['alerts'][0])
        self.assertEqual(len(self.api('列表')),2)

    def test_recap_priority(self):
        import json, investigate, team
        source=self.root.parent/'production'
        path=source/'outputs/business_recap/latest.json'
        path.parent.mkdir(parents=True)
        stamp=self.b['updated']
        day=self.b['day']
        def report(d,period,name):
            return dict(day=d,period=period,stores=[dict(store='望京',diff=8),dict(store='望京',diff=None),
                dict(store=name,diff=-3,parts=[dict(platform='美团',diff=-4),dict(platform='淘宝闪购',diff=1)])])
        reports=[report(day,'全天','清河'),report(day,'午间','清河'),report(day,'晚间','望京')]
        path.write_text(json.dumps(dict(reports=reports)))
        with closing(hub.connect(self.root)) as db:
            for _ in range(2):
                with db:
                    b=center.refresh(db,source,hub,stamp,['望京','清河'])
                self.assertEqual(len(hub.latest(db)),3)
                self.assertEqual(len(b['alerts']),3)
                a=next(a for a in b['alerts'] if a['store']=='清河')
                self.assertEqual(a['platform'],'美团')
                self.assertIn('午间',a['evidence'])
                self.assertIn(a['task'],center.read(db,'manager'))
            investigate.finish(db,hub,investigate.claim(db,hub),source,None)
            self.assertEqual(hub.history(db,a['task'])[0]['status'],'待验收')
            reports.append(report(stamp[:10],'午间','清河'))
            path.write_text(json.dumps(dict(reports=reports)))
            with db:
                center.refresh(db,source,hub,stamp,['望京','清河'])
            self.assertEqual(len(investigate.claim(db,hub)),0)
            quick=next(t for t in hub.latest(db) if t['observed']==stamp[:10])
            self.assertEqual(quick['status'],'进行中')
            self.assertFalse(team.overdue([quick],stamp[:10]+'T22:00:00+08:00'))
            with db:
                center.write(db,'board',dict(day=quick['observed'],alerts=[dict(task=quick['id'])]))
            self.assertIn(quick['id'],[t['id'] for t in investigate.claim(db,hub)])
            self.assertEqual(len(hub.latest(db)),4)

    def test_track(self):
        d=self.api('记录决策',title='试点',reason='测试',goal='观察',scope='望京',platform='双平台',control='清河',
                   metric='orders',days='3',start=ix.shift(self.b['day'],-2))
        self.assertEqual(d['result']['diff'],-50)
        self.assertEqual(d['result']['n'],3)
        with self.assertRaises(ValueError):
            self.api('复盘',id=d['id'],content='旧数据',result={})
        r=self.api('复盘',id=d['id'],content='同步观察',result=d['result'])
        self.assertEqual(r['category'],'经验')
        with self.assertRaises(ValueError):
            self.api('复盘',id=d['id'],content='重复',result=d['result'])
        self.assertEqual(ix.evaluate(d,{},self.b['day'])['status'],'缺数据')

    def test_models(self):
        a=self.b['alerts'][0]
        with self.assertRaises(ValueError):
            hub.run(dict(action='模型分析',alert=a,mode='诊断'),self.root)
        j=self.api('模型分析',alert=a,mode='诊断')
        with self.assertRaises(ValueError):
            self.api('模型分析',alert=a,mode='诊断')
        k=self.api('模型分析',alert=a,mode='复核')
        self.assertNotEqual(j['provider'],k['provider'])
        class AI:
            @staticmethod
            def invoke(provider,prompt,timeout):
                assert '望京' not in prompt
                AI.usage_sink.append(dict(input_tokens=100,cached_input_tokens=40,output_tokens=20))
                return '核查'
        center.execute(j,AI)
        center.budget([j,k],{'Codex':[2,1,4]})
        self.assertEqual(j['cost'],.00024)
        self.assertNotIn('cost',k)
        self.assertEqual(j['reply'],'核查')
        self.assertEqual(len(self.api('驾驶舱')['calls']),2)


if __name__=='__main__':
    unittest.main()
