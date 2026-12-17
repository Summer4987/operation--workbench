import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hub


class TestHub(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)

    def act(self,action,r=None,actor='A',owner=False,**kwargs):
        b=dict(action=action,actor=actor,**kwargs)
        if r:
            b.update(id=r['id'],rev=r['rev'],sha=r.get('sha'))
        return hub.run(b,self.root,owner)

    def new(self):
        return self.act('建单',scope='活动',title='午餐',goal='两套方案')

    def test_handoff(self):
        r=self.new()
        with self.assertRaises(ValueError):
            self.new()
        a=self.act('领取',r)
        with self.assertRaises(ValueError):
            self.act('提交',a,actor='B',delivery='错误')
        b=self.act('交接',a,progress='方案一',next='方案二')
        self.assertIn('方案二',self.act('查看',b)['packet'])
        c=self.act('领取',b,actor='B')
        d=self.act('提交',c,actor='B',delivery='初稿')
        with self.assertRaises(ValueError):
            self.act('验收',d)
        with self.assertRaises(ValueError):
            self.act('验收',dict(d,sha='bad'),owner=True)
        e=self.act('退回',d,owner=True,note='补充')
        f=self.act('提交',self.act('领取',e),delivery='终稿')
        with self.assertRaises(ValueError):
            self.act('验收',d,owner=True)
        g=self.act('验收',f,owner=True)
        self.assertEqual(g['status'],'已验收')
        self.assertEqual(len(self.act('查看',g)['history']),9)
        self.assertEqual(self.act('列表')[0]['delivery'],'终稿')
        with self.assertRaises(ValueError):
            self.act('领取',g)

    def test_maintenance(self):
        import dialogue
        import json
        actor='Codex·测试'
        args=dict(scope=hub.tv.SCOPE,title='自动领取与深入调查',goal='测试')
        proof=dict(verification='检查通过',release='a'*40)
        with hub.connect(self.root) as db:
            hub.center.write(db,'evo-releases',[dict(version=proof['release'],state='回归及正式入口通过')])
        with self.assertRaises(ValueError):
            self.act('建单',owner=True,systemWork=True,**args)
        task=self.act('建单',actor=actor,systemWork=True,**args)
        active=self.act('领取',task,actor)
        for bad in [{},dict(proof,release='旧版'),dict(proof,verification='')]:
            with self.assertRaises(ValueError):
                self.act('提交',active,actor,delivery='完成',**bad)
        closed=self.act('提交',active,actor,delivery='完成',**proof)
        self.assertEqual(closed['status'],'系统已完成')
        business=self.act('建单',owner=True,**args)
        pending=self.act('提交',self.act('领取',business),delivery='门店结果')
        with self.assertRaises(ValueError):
            self.act('系统归档',pending,actor,**proof)
        old=dict(pending,id='T0000000000',title='跨 AI 共享企业记忆和任务')
        old.pop('systemWork')
        with hub.connect(self.root) as db:
            for r in [old,dict(old,id='T1111111111',status='已验收')]:
                db.execute('INSERT INTO versions VALUES(?,?,?)',(r['id'],r['rev'],json.dumps(r)))
            self.assertEqual(hub.evolution.view(db,hub)['drafts'],[])
            self.assertEqual([r['id'] for r in dialogue.selected_tasks(hub.latest(db),'任务列表')],[pending['id']])
        with self.assertRaises(ValueError):
            self.act('验收',old,owner=True)
        for stale in [dict(old,sha='错误'),dict(old,rev=1)]:
            with self.assertRaises(ValueError):
                self.act('系统归档',stale,actor,**proof)
        archived=self.act('系统归档',old,actor,**proof)
        self.assertEqual(archived['status'],'系统已完成')
        self.assertEqual(archived['sha'],old['sha'])
        self.assertEqual(self.act('验收',pending,owner=True)['status'],'已验收')

    def test_race(self):
        r=self.new()
        def claim(actor):
            try:
                return self.act('领取',r,actor)['holder']
            except ValueError:
                return None
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(bool(v) for v in pool.map(claim,['A','B'])),1)

    def test_quick_close(self):
        r=self.new()
        with self.assertRaises(ValueError):
            self.act('关闭',r,'窗口甲')
        closed=self.act('关闭',r,owner=True)
        self.assertEqual(closed['status'],'已验收')
        with self.assertRaises(ValueError):
            self.act('关闭',r,owner=True)
        with self.assertRaises(ValueError):
            self.act('关闭',closed,owner=True)

    def test_memory(self):
        r=self.act('记忆',scope='全部',title='测试',category='经验',content='旧',source='复盘')
        with self.assertRaises(ValueError):
            self.act('失效',r,note='错误')
        s=self.act('更新',r,owner=True,content='新',source='本周复盘')
        t=self.act('失效',s,owner=True,note='到期')
        self.assertEqual(t['status'],'已失效')
        self.assertEqual(self.act('查看',t)['history'][-1]['content'],'旧')
        self.assertEqual(len(list((self.root/'backups').glob('*.sqlite'))),1)

    def test_view_per_turn_brief(self):
        with hub.connect(self.root) as db:
            with db:
                t=hub.change(db,dict(action='建单',actor='经营巡检',scope='朝阳门',title='美团 · 单均收入下降',goal='核查'),
                             extra=dict(signal='ticket',observed='2026-12-16'))
        c1=self.act('领取',t,actor='经营调查员')
        d1=self.act('提交',c1,actor='经营调查员',delivery='朝阳门 · 12-16 对比 12-09\n\n问题判断：首次判断\n\n明确行动建议：首次建议\n\n【分岗核查依据】\n原始证据一')
        f1=self.act('退回',d1,owner=True,note='追问一')
        c2=self.act('领取',f1,actor='经营调查员')
        d2=self.act('提交',c2,actor='经营调查员',delivery='朝阳门 · 12-16 对比 12-09\n\n大盘情况：补答一\n\n明确行动建议：补答建议一\n\n【分岗核查依据】\n原始证据二')
        view=self.act('查看',d2,owner=True)
        submits=[x for x in view['history'] if x['action']=='提交']
        self.assertEqual(len(submits),2)
        self.assertIn('补答一',submits[0].get('brief',''))
        self.assertIn('首次判断',submits[1].get('brief',''))
        self.assertNotIn('【分岗核查依据】',submits[1].get('brief',''))


if __name__=='__main__':
    unittest.main()
