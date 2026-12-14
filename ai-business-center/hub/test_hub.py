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

    def test_race(self):
        r=self.new()
        def claim(actor):
            try:
                return self.act('领取',r,actor)['holder']
            except ValueError:
                return None
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(bool(v) for v in pool.map(claim,['A','B'])),1)

    def test_memory(self):
        r=self.act('记忆',scope='全部',title='测试',category='经验',content='旧',source='复盘')
        with self.assertRaises(ValueError):
            self.act('失效',r,note='错误')
        s=self.act('更新',r,owner=True,content='新',source='本周复盘')
        t=self.act('失效',s,owner=True,note='到期')
        self.assertEqual(t['status'],'已失效')
        self.assertEqual(self.act('查看',t)['history'][-1]['content'],'旧')
        self.assertEqual(len(list((self.root/'backups').glob('*.sqlite'))),1)


if __name__=='__main__':
    unittest.main()
