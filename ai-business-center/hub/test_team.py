import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import hub
import team
import center
import dialogue
import investigate
import insights as ix
from test_center import fixture


class Team(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'private'
        self.source=self.root.parent/'production'
        self.board=fixture(self.root)
        self.day=self.board['day']
        self.db=hub.connect(self.root)
        self.addCleanup(self.db.close)
        self.sent=[]

    def api(self,action,**kw):
        return hub.run(dict(action=action,**kw),self.root,True)

    def run_jobs(self,model=None):
        investigate.process(self.db,hub,self.source,model,lambda msg:self.sent.append(msg) or True)

    def test_task(self):
        b=dict(scope='清河',platform='美团',focus='菜品优化')
        with self.assertRaises(ValueError):
            hub.run(dict(action='联合调查',**b),self.root)
        t=self.api('联合调查',**b)
        self.assertEqual(t,self.api('联合调查',**b))
        self.run_jobs()
        data=self.api('老板工作台')
        c=next(x for x in data['cases'] if x['id']==t['id'])
        self.assertEqual(len(c['steps']),6)
        self.assertTrue(c['risk'])
        self.assertEqual(c['status'],'待验收')
        a=dict(id=t['id'],rev=c['version'],step=c['steps'][2]['id'])
        u=self.api('岗位跟进',**a)
        self.assertEqual(u,self.api('岗位跟进',**a))
        self.assertEqual(u['parent'],t['id'])
        a.update(start=hub.now()[:10],goal='观察',reason='模拟')
        d=self.api('关联实施',**a)
        self.assertTrue(d['id'])
        with self.assertRaises(ValueError):
            self.api('关联实施',**a)

    def test_clock(self):
        day=hub.now()[:10]
        def tick(time):
            with patch.object(hub,'now',return_value=day+'T'+time+':00+08:00'):
                team.tick(self.db,hub,self.source,self.sent.append)
        tick('20:58')
        self.assertFalse(self.sent)
        tick('21:01')
        tick('21:31')
        self.assertEqual(len(self.sent),1)
        self.assertNotIn('望京',self.sent[0])
        v=self.api('老板工作台')
        self.assertEqual(len(v['runs']),7)
        self.assertEqual(v['runs']['21:00']['notice'],'发送待核实')

    def test_owner_route(self):
        def send(text):
            return dialogue.conversation(hub,self.root,dict(channel='owner',event=text,text=text))
        self.assertNotIn('只读调查',send('不要联合调查清河').get('text',''))
        self.assertIn('不改店铺设置',send('最近清河生意不好，帮我查清楚，给我一个改善方案')['text'])
        self.run_jobs()
        self.assertIn('技术值守',send('清河美团团队报告')['text'])
        self.assertIn('老板工作台',send('老板日报')['text'])

    def test_backfill(self):
        self.run_jobs()
        old=hub.latest(self.db)
        with self.db:
            center.write(self.db,'team-cases',{})
        team.backfill(self.db,hub,self.source,None)
        self.assertEqual(hub.latest(self.db),old)
        self.assertEqual(len(self.api('老板工作台')['cases']),2)

    def test_review(self):
        c=dict(scope='望京',platform='美团',start=self.day)
        rows={('望京','美团',ix.shift(self.day,i)):dict(orders=1 if i<0 else 2,profit=3) for i in range(-14,14)}
        team.review(c,rows,ix.shift(self.day,13))
        self.assertIn('14 → 28',c['checks'][2]['detail'])
        del rows['望京','美团',self.day]
        team.review(c,rows,ix.shift(self.day,6))
        self.assertEqual([x['status'] for x in c['checks']],['缺数据','缺数据','观察中'])

    def test_fallback(self):
        calls=[]
        class Model:
            @staticmethod
            def invoke(provider,prompt,timeout):
                calls.append(provider)
                if provider=='Codex':
                    raise ValueError()
                return '{"0":2,"1":4}'
        self.run_jobs(Model)
        self.assertEqual(calls,['Codex','Antigravity'])
        self.assertIn('Antigravity',self.api('老板工作台')['cases'][0]['model'])
        self.assertEqual(len(center.read(self.db,'jobs')),2)

    def test_confirmation(self):
        self.run_jobs()
        cs=center.read(self.db,'team-cases')
        c=next(iter(cs.values()))
        check=dict(days=3,end=self.day,status='待复盘',detail='模拟')
        c['checks']=[check]
        with self.db:
            center.write(self.db,'team-cases',cs)
        body=dict(id=c['id'],rev=c['rev'],check=check,note='保留观察')
        self.assertEqual(self.api('确认节点',**body)['status'],'已复盘')
        with self.assertRaises(ValueError):
            self.api('确认节点',**body)
        c=center.read(self.db,'team-cases')[c['id']]
        team.review(c,{},self.day)
        self.assertEqual(c['checks'][0]['note'],'保留观察')

    def test_split(self):
        y=self.day
        r=self.board['profiles'][0]
        m=r['channels'][0]
        doc=dict(rows=[dict(store=r['store'],platform=m['name'],date=y,status='ok',order_count=m['day']['orders'],income=2)])
        with patch.object(team,'margin',return_value=doc):
            body=team.daily(self.source,self.board,ix.shift(y,1),'09:30',{})
            self.assertIn('仅收入不同 1',body)
            self.assertIn('缺数据或重复 3',body)

    def test_mismatch(self):
        doc=dict(rows=[dict(store='滨江店',date=self.day,platform='美团',status='ok',order_count=27,income=901.76)])
        self.assertFalse(team.reconcile(doc,'滨江','美团',self.day,dict(orders=28,income=924.89))[1])
        self.assertFalse(team.product({},dict())[1])
        self.assertIn('2 → 1',team.product({'饭':(1,.5)},{'饭':(2,.4)})[0])

    def test_manager_review(self):
        import manager
        data=self.api('老板工作台')['assignments']
        self.assertEqual(len(data),2)
        self.assertIn('产品经理',[j['role'] for j in data[0]['jobs']])
        day=ix.shift(self.day,1)
        board=dict(day=day,issues=[],alerts=[])
        with self.db:
            manager.schedule(self.db,hub,board,{},hub.now(),self.source)
        self.assertIn('缺日报',self.api('老板工作台')['assignments'][0]['result'])
        rows={('望京',p,d):dict(orders=30,income=300) for p in ix.PLATFORMS for d in (day,ix.shift(day,-7))}
        with self.db:
            manager.schedule(self.db,hub,board,rows,hub.now(),self.source)
        self.assertTrue(all(w['done'] and w['initial'] for w in self.api('老板工作台')['assignments']))

    def test_conversion(self):
        rows={('望京','美团',d):dict(orders=n,income=20*n,order_conversion=c) for d,n,c in
              [(self.day,16,.15),(ix.shift(self.day,-7),20,.20)]}
        self.assertEqual(ix.diagnose(rows,'望京','美团',self.day)[0]['code'],'conversion')
        rows['望京','美团',self.day]['order_conversion']=None
        self.assertFalse(ix.diagnose(rows,'望京','美团',self.day))
