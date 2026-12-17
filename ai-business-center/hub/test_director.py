from pathlib import Path
import json
import unittest
import tempfile
from unittest.mock import patch
import hub,center,team,director,dialogue,evidence,investigate,materials,reliability,insights as ix
from test_center import fixture

class Kernel(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/'private'
        self.prod=self.root.parent/'production'
        self.day=fixture(self.root)['day']
        self.db=hub.connect(self.root)
        self.addCleanup(self.db.close)
    def api(self,a,**kwargs):
        return hub.run(dict(action=a,**kwargs),self.root,True)
    def run_board(self):
        director.tick(self.db,hub,self.prod,True)
        return self.api('总经理')
    def test_skills_and_reminders(self):
        investigate.process(self.db,hub,self.prod,None,lambda t:True)
        data=self.run_board()
        self.assertGreaterEqual(len(data['skills']),79)
        self.assertEqual(len(data['plans']),2)
        p=next(iter(data['plans'].values()))
        self.assertEqual(len(p['jobs']),13)
        self.assertEqual(p['state'],'待验收')
        self.assertTrue(p['passed']<len(p['jobs']))
        b=dict(id=p['id'],rev=p['rev'],option=p['options'][0]['title'],version=p['version'],goal='核实主餐')
        with self.assertRaises(ValueError):
            hub.run(dict(action='选择核查方案',**b),self.root)
        with self.assertRaises(ValueError):
            self.api('选择核查方案',**dict(b,rev=0))
        u=self.api('选择核查方案',**b)
        self.run_board()
        self.run_board()
        self.assertEqual(hub.history(self.db,u['id'])[0]['status'],'待接手')
        self.assertEqual(hub.history(self.db,u['id'])[0]['rev'],3)
        with self.assertRaises(ValueError):
            self.api('选择核查方案',**b)
        self.assertIn('经营日报',team.chat(self.db,hub,'总经理',[]))
    def test_materials(self):
        v=dict(gross=131,subsidy=10,commission=8,delivery=2,refund=13,adjustment=-1,received=116,batch='日结甲')
        def add(k,v,n):
            self.api('补充材料',kind=k,data=json.dumps(v),scope='望京',platform='美团',day=self.day,version=n)
        add('结算批次',v,0)
        with self.assertRaises(ValueError):
            add('结算批次',v,0)
        with self.assertRaises(ValueError):
            add('结算批次',dict(v,received=float('nan')),1)
        item=dict(name='主餐',price=31,category='饭',variants=['大份'],picture=True)
        add('新品计划',dict(item,cost=11),1)
        add('菜单',dict(required=['主餐'],complete=True,items=[dict(item,available=True)]),2)
        data=self.run_board()
        self.assertEqual(data['accounts']['settlements'][0]['gap'],1)
        self.assertTrue(any('一致' in x['result'] for x in data['accounts']['products']))
        self.assertTrue(all(x['estimate']==None for x in data['accounts']['results']))
    def test_realtime_scope(self):
        path=self.prod/'outputs/realtime_order_income/latest.json'
        path.parent.mkdir(parents=True)
        doc=dict(generated_at=self.day+'T20:00',items=[dict(store='望京店',platform=p,income=20,orders=1) for p in ix.PLATFORMS],status='ok',target_stores=['望京'])
        path.write_text(json.dumps(doc))
        self.assertIn('2/2',team.live(self.prod,self.day))
        doc['items'].pop()
        path.write_text(json.dumps(doc))
        self.assertIn('待核实',team.live(self.prod,self.day))
    def test_incidents(self):
        events=[dict(task_id='ops.morning_collection',failure_type='timeout',created_at=self.day+f' 09:0{i}:00',status=x)
                for i,x in enumerate(['failed','failed','success','failed','success'])]
        items,total,days=reliability.incidents(events+events,self.day)
        self.assertEqual((len(items),total,days),(2,5,1))
        self.assertEqual(items[0]['minutes'],2)
        split=[dict(events[0],step='采集'),dict(events[2],step='初始化')]
        self.assertFalse(reliability.incidents(split,self.day)[0][0]['later'])
        f=self.prod/'outputs/task_runs/latest.json'
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(dict(events=events)))
        self.run_board()
        self.run_board()
        self.assertEqual(len([x for x in hub.latest(self.db) if x.get('fault')]),1)
    def test_privacy_and_expiry(self):
        a=dict(content='望京暂停上架，有效期至2025-12-01',source='测试',scope='望京',title='望京计划',category='推广经验')
        self.api('记忆',**a)
        self.assertFalse(dialogue.shared(hub.latest(self.db),'望京')['memories'])
        path=self.prod/'outputs/customer_messages'/self.day/'snapshot.json'
        path.parent.mkdir(parents=True)
        c=dict(store='望京店',platform='美团',date=self.day,status='ready',list_complete=True,sessions=[dict(history_complete=True,messages=[
            dict(on_target_date=True,role='customer',content='秘密名字 缺货怎么处理')])])
        path.write_text(json.dumps(dict(target_date=self.day,scopes={'望京店|美团':c})))
        text=evidence.chats(self.prod,'望京','美团',self.day)
        self.assertNotIn('秘密',text)
        self.assertIn('缺货 1',text)
    def test_checkpoints(self):
        row=dict(orders=12,profit=11)
        rows={('望京','美团',ix.shift(self.day,-i)):row for i in range(28)}
        c=dict(scope='望京',platform='美团',start=ix.shift(self.day,-13),decision='模拟')
        team.review(c,rows,self.day)
        self.assertEqual([x['status'] for x in c['checks']],['待复盘']*3)
        rows.pop(('望京','美团',self.day))
        team.review(c,rows,self.day)
        self.assertEqual(c['checks'][-1]['status'],'缺数据')
    def test_eleme_repair(self):
        issue=dict(name='淘宝闪购调价',category='范围',day=hub.now()[:10],platform='淘宝闪购')
        with self.db:
            task,text=reliability.repair(self.db,hub,issue,hub.now())
            repeated,_=reliability.repair(self.db,hub,issue,hub.now())
        self.assertEqual(task['id'],repeated['id'])
        self.assertTrue(task['systemWork'])
        self.assertIn('淘宝闪购调价',text)
        self.assertIn('上餐价格',text)

    def test_emergency_review(self):
        import worker
        from types import SimpleNamespace
        f=self.prod/'outputs/ai_watch/auto_state.json'
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(dict(fallback=[dict(ref='alpha',category='网络',day=hub.now()[:10],name='实时采集',stage='超时')])))
        with self.db:
            for _ in range(2):
                reliability.fallback(self.db,hub,self.prod,hub.now())
        jobs=center.read(self.db,'jobs')
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs[0]['provider'],'Antigravity')
        ai=SimpleNamespace(invoke=lambda *args,**kw:'核对最后一次完整记录')
        center.execute(jobs[0],ai)
        with self.db:
            reliability.finish_review(self.db,hub,jobs[0])
        sent=[]
        for _ in range(2):
            reliability.notify(self.db,hub,lambda s:sent.append(s))
        self.assertEqual(len(sent),1)

    def test_technical_escalation_before_review(self):
        day=hub.now()[:10]
        file=self.prod/'outputs/ai_watch/auto_state.json'
        file.parent.mkdir(parents=True)
        case=dict(day=day,category='执行',clue='错列',name='实时单量和营业额采集',stage='现场未核实恢复')
        file.write_text(json.dumps(dict(fallback=[
            dict(case,ref='private1'),dict(case,ref='private2'),
            dict(case,ref='private3',category='验证'),
            dict(case,ref='private4',name='订单毛利统计',clue='敏感内容',stage='敏感内容')])))
        with self.db:
            center.write(self.db,'jobs',[dict(day=day,ref=str(i)) for i in range(6)])
            for _ in range(2):
                reliability.fallback(self.db,hub,self.prod,hub.now())
        repairs=[t for t in hub.latest(self.db) if t.get('repair')]
        self.assertEqual(len(repairs),2)
        self.assertTrue(all(hub.tv.system(t) and t['status']=='待领取' for t in repairs))
        self.assertEqual(len(center.read(self.db,'jobs')),6)
        sent=[]
        def send(text):
            sent.append(text)
            if len(sent)==1:
                raise TimeoutError
            return True
        reliability.notify(self.db,hub,send)
        reliability.notify(self.db,hub,send)
        self.assertEqual(len(sent),2)
        self.assertIn('错列',sent[0])
        for msg in sent:
            for key in ('技术修复单','原因','影响','下一步','时间'):
                self.assertIn(key,msg)
            self.assertNotIn('敏感内容',msg)
            self.assertNotIn('private',msg)
        self.assertEqual([x['status'] for x in center.read(self.db,'repair-notices')],['发送待核实','已送达接口'])
        # Exempt studio follow-ups / watch conclusions must NOT block fault review quota.
        with self.db:
            center.write(self.db,'jobs',[dict(day=day,ref=f'chat-{i}',task='老板追问') for i in range(10)])
            ok=reliability.queue(self.db,hub,hub.now(),{'执行':1},'fresh-fault')
        self.assertTrue(ok)
        file.write_text(json.dumps(dict(fallback=[dict(case,ref='private5',direct=True,name='每日库存预警')])))
        with self.db:
            reliability.fallback(self.db,hub,self.prod,hub.now())
        reliability.notify(self.db,hub,send)
        self.assertEqual(len(sent),2)
        self.assertEqual(len([t for t in hub.latest(self.db) if t.get('repair')]),3)

    def test_private_watch_and_morning_markers(self):
        directory=self.prod/'outputs/ai_watch/repairs'
        directory.mkdir(parents=True)
        for clock,mode,text in [('080000','morning','技术未恢复：程序'),('090000','chat','技术未恢复：结构'),
                                ('091000','chat','本人验证'),('092000','chat','技术未恢复：私聊原文')]:
            (directory/(hub.now()[:10]+'-'+clock+'-'+mode+'.txt')).write_text(text)
        with self.db:
            reliability.fallback(self.db,hub,self.prod,hub.now())
        self.assertEqual(len([t for t in hub.latest(self.db) if t.get('repair')]),2)
        self.assertFalse(center.read(self.db,'jobs',[]))

    def test_daily_net_strict(self):
        store='望京'
        p=self.prod/'outputs/order_margin/days'/(self.day+'.json')
        p.parent.mkdir(parents=True)
        lines=[dict(store=store,date=self.day,platform=x,order_count=1,status='ok',income=40,cost=10,known_waste=1,profit=30) for x in ix.PLATFORMS]
        p.write_text(json.dumps(dict(date=self.day,rows=lines,status='complete')))
        data={store+'|全店|'+self.day:dict(expenses={k:1 for k in materials.EXPENSES})}
        rows={(store,x,self.day):dict(orders=1,income=40,spend=4) for x in ix.PLATFORMS}
        def calc():
            return next(r['estimate'] for r in materials.compute(self.prod,self.day,rows,data)['results'] if r['store']==store)
        self.assertEqual(calc(),44)
        rows[store,'美团',self.day]['income']=41
        self.assertIsNone(calc())

    def test_rollover(self):
        import schedule
        now='2026-12-15T00:01:00+08:00'
        self.assertEqual(schedule.next_run(dict(StartCalendarInterval=dict(Weekday=1,Hour=4,Minute=15)),now),'12-21 04:15')
        self.assertEqual(schedule.next_run(dict(StartCalendarInterval=[dict(Hour=9,Minute=0),dict(Hour=8,Minute=0)]),now),'12-15 08:00')
        self.run_board()
        with self.db:
            center.write(self.db,'team-stamp',hub.now())
            center.write(self.db,'team-live','昨日快照')
        tomorrow=ix.shift(hub.now()[:10],1)+'T00:00:03+08:00'
        with patch.object(hub,'now',return_value=tomorrow):
            self.assertNotIn('昨日快照',team.view(self.db,hub)['brief'])
            director.tick(self.db,hub,self.prod)
            d=self.api('总经理')
            self.assertFalse(d['current'])
            self.assertEqual(d['dataDay'],self.day)
            self.assertEqual(len(d['plans']),2)
