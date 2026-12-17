import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import center
import evolution as e
import hub
import release
import dialogue


class Evolution(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=hub.connect(self.root)
        self.addCleanup(self.db.close)
        self.file=self.root/'outputs/task_runs/latest.json'
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps(dict(events=[
            dict(created_at='2026-12-13 10:00:0'+str(i),status=s,task_id='ops.morning_collection')
            for i,s in enumerate(['failed','failed','success'])])))
        self.sent=[]

    def scan(self,when):
        e.scan(self.db,hub,self.root,when+'+08:00',self.sent.append,True,dict(total=79,bad=[]))
        return e.view(self.db,hub)

    def test_release_review(self):
        result=self.scan('2026-12-13T22:01:00')['stability']
        self.assertEqual(result['status'],'排队中')
        self.assertNotIn('门店',str(result['data']))
        result.update(status='已返回',reply='核实重复失败')
        with self.db:
            for _ in range(2):
                e.release_plan(self.db,hub,result)
        self.assertEqual(len(hub.latest(self.db)),1)
        self.assertTrue(hub.tv.system(hub.latest(self.db)[0]))

    def test_week(self):
        self.scan('2026-12-13T21:59:00')
        self.assertFalse(self.sent)
        self.file.write_text('{"events":[]}')
        for minute in ['00','01']:
            v=self.scan('2026-12-13T22:'+minute+':00')
        self.assertEqual(len(v['history']),2)
        self.assertEqual(v['week']['failed'],2)
        self.assertEqual(v['notice']['status'],'发送待核实')
        self.assertEqual(len(self.sent),1)
        self.assertIn('后续有成功记录',self.sent[0])
        self.assertIn('内核每周',dialogue.dispatch(self.db,hub,'内核周报','owner')['text'])
        b=dict(action='改进立项',key=v['week']['proposals'][0]['key'])
        with self.assertRaises(ValueError):
            hub.run(b,self.root)
        self.assertEqual(hub.run(b,self.root,True),hub.run(b,self.root,True))

    def test_missed(self):
        self.scan('2026-12-13T21:59:00')
        self.scan('2026-12-14T00:10:00')
        self.assertEqual(len(self.sent),1)
        self.assertIn('12-13 22:00',self.sent[0])

    @patch.object(hub,'now',return_value='2026-12-13T13:00:00+08:00')
    def test_tasks(self,_):
        for i in range(2):
            with self.db:
                t=hub.change(self.db,dict(action='建单',title='内部方案'+str(i),scope='测试',goal='核实'),True)
                for op in ['领取','提交','退回','领取','提交','退回','领取','提交','验收']:
                    t=hub.change(self.db,dict(action=op,id=t['id'],rev=t['rev'],sha=t.get('sha'),delivery='建议复核',note='补证据'),True)
        with self.db:
            for i in range(2):
                hub.change(self.db,dict(action='记忆',scope='门店',title='内部资料'+str(i),category='经验',source='测试',
                    content='新品发布前核对有效期至2026-11-30，'+str(i)),True)
        v=self.scan('2026-12-13T22:00:00')
        self.assertEqual(v['daily']['repeated'],2)
        self.assertNotIn('内部',self.sent[0])
        self.assertTrue({'自动化','技能','记忆','经验'}<={p['group'] for p in v['daily']['proposals']})
        self.assertEqual(len(v['drafts']),2)
        hub.run(dict(action='沉淀经验',id=t['id'],content='核对'),self.root,True)
        self.assertEqual(len(e.view(self.db,hub)['drafts']),1)

    def test_health(self):
        with self.db:
            center.write(self.db,'evo-models',{'DeepSeek':['2026-12-13T14:00:00+08:00',False]})
        v=self.scan('2026-12-13T15:00:00')
        checks={c['name']:c['state'] for c in v['daily']['checks']}
        self.assertEqual(checks['DeepSeek'],'待核对')
        self.assertEqual(checks['Antigravity'],'未验证')
        self.assertTrue(release.snapshot(self.db,self.root,'abcdef1').is_file())

    @patch.object(hub,'now',return_value='2026-12-16T15:00:00+08:00')
    def test_followups_excluded_from_returns_and_quota(self,_):
        with self.db:
            t=hub.change(self.db,dict(action='建单',title='美团 · 单均收入下降',scope='朝阳门',goal='排查'),True,
                         extra=dict(signal='ticket',observed='2026-12-15',automatic=True))
            for _ in range(3):
                t=hub.change(self.db,dict(action='领取',id=t['id'],rev=t['rev'],actor='经营调查员'))
                t=hub.change(self.db,dict(action='提交',id=t['id'],rev=t['rev'],actor='经营调查员',delivery='初步分析'))
                t=hub.change(self.db,dict(action='退回',id=t['id'],rev=t['rev'],sha=t['sha'],note='再查一下老客转化'),True)
            # 10 studio follow-up jobs must not exhaust general quota for weekly stability review.
            center.write(self.db,'jobs',[dict(id=f'f{i}',ref=f'追问{i}',day='2026-12-16',task='老板追问',provider='Codex',status='已返回') for i in range(10)])
        self.file.write_text(json.dumps(dict(events=[
            dict(created_at=f'2026-12-1{d} 10:00:00',status='success',task_id='ops.morning_collection')
            for d in (3,4,5,6)])))
        v=self.scan('2026-12-16T18:00:00')
        self.assertEqual(v['daily']['returned'],0)
        self.assertEqual(v['daily']['repeated'],0)
        self.assertEqual(v['daily']['followups'],3)
        self.assertFalse(any(p['group']=='技能' for p in v['daily']['proposals']))
        self.assertEqual(v['stability']['status'],'排队中')
        self.assertEqual(v['stability']['task'],'稳定性评估')
