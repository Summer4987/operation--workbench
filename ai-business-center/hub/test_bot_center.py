from pathlib import Path
import sqlite3
import tempfile
import unittest
import hub
import bot_center


class Isolation(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)

    def call(self,op='查看',**kw):
        return hub.run(dict(action='BOT管理',op=op,**kw),self.root,True)

    def test_access(self):
        with self.assertRaises(ValueError):
            hub.run(dict(action='BOT管理'),self.root)
        for op in ('开启自动回复','推送','读取中枢'):
            with self.assertRaises(ValueError):
                self.call(op)
        with self.assertRaises(ValueError):
            self.call('登记',title='群',kind='供应商',store='安贞')

    def test_isolation(self):
        with self.assertRaises(ValueError):
            self.call('登记',title='错误门店',kind='加盟店',store='万象城')
        a=self.call('登记',title='甲群',kind='直营店',store='万象城')['selected']
        b=self.call('登记',title='乙群',kind='加盟店',store='滨江')['selected']
        with self.assertRaises(ValueError):
            self.call('登记',title='甲 群',kind='供应商')
        with self.assertRaises(ValueError):
            self.call('添加',id=a,rev=1,body='未开放')
        self.call('允许记录',id=a,rev=1)
        self.call('允许记录',id=b,rev=1)
        with self.assertRaises(ValueError):
            self.call('添加',id=a,rev=2,body='验证码1234')
        n=self.call('添加',id=a,rev=2,body='甲群独有')['notes'][0]['id']
        self.assertNotIn('甲群独有',str(self.call(id=b)))
        self.assertNotIn('甲群独有',str(hub.run(dict(action='列表'),self.root)))
        for op in ('修改','删除','确认'):
            with self.assertRaises(ValueError):
                self.call(op,id=b,rev=2,note=n,body='错群')
        with self.assertRaises(ValueError):
            self.call('删除',id=a,rev=2,note=n)
        self.assertTrue(self.call('确认',id=a,rev=3,note=n)['notes'][0]['confirmed'])
        self.assertFalse(self.call('修改',id=a,rev=4,note=n,body='更新')['notes'][0]['confirmed'])
        self.call('暂停',id=a,rev=5)
        with self.assertRaises(ValueError):
            self.call('添加',id=a,rev=6,body='停用中')
        self.call('恢复',id=a,rev=6)
        self.assertFalse(self.call('删除',id=a,rev=7,note=n)['notes'])
        self.call('归档',id=a,rev=8)
        self.assertNotEqual(a,self.call('登记',title='甲群',kind='供应商')['selected'])

    def test_metadata(self):
        patch=Path(__file__).resolve().parents[2]/'scripts/qwai_patches/group_silent.patch'
        source=patch.read_text().split('@@ -0,0 +1,')[1].splitlines()[1:]
        ns={}
        exec('\n'.join(line[1:] for line in source),ns)
        item=dict(type=101,roomType=3,titleList=['甲群'],messageList=['机密正文'])
        def receive(**kwargs):
            ns['observe'](dict(socketType=2,list=[dict(item,**kwargs)]),'mock',self.root)
        receive(roomType=2)
        self.assertEqual(self.call()['seen'],[])
        receive(chatId='mock-secret')
        self.assertFalse(self.call()['seen'][0]['conflict'])
        receive(chatId='mock-secret',titleList=['改名群'])
        receive(chatId='mock-other')
        self.assertTrue(all(x['conflict'] for x in self.call()['seen']))
        with self.assertRaises(ValueError):
            self.call('登记',title='甲群',kind='其他')
        raw=(self.root/'bot-seen.sqlite').read_bytes()
        for s in ['机密正文','mock-secret']:
            self.assertNotIn(s.encode(),raw)
