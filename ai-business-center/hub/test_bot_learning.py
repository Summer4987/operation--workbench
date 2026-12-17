import tempfile
import unittest
from pathlib import Path
import hub
import bot_learning as learning
from insights import STORES


class Learning(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        patch=Path(__file__).resolve().parents[2]/'scripts/qwai_patches/group_silent.patch'
        rows=patch.read_text().split('@@ -0,0 +1,')[1].splitlines()[1:]
        ns={}
        exec('\n'.join(line[1:] for line in rows),ns)
        self.observe=ns['observe']

    def call(self,op='查看',**kw):
        return hub.run(dict(action='BOT管理',op=op,**kw),self.root,True)

    def send(self,title,texts,room=3,**kwargs):
        rows=[dict(sender=0,textType=1,itemMessageList=[dict(feature=1,text=t)]) for t in texts]
        packet=dict(socketType=2,list=[dict(type=101,roomType=room,titleList=[title],messageList=rows,**kwargs)])
        self.observe(packet,'binding',self.root)
        learning.capture(self.root,packet,'binding',STORES)

    def test_pipeline(self):
        a=self.call('登记',title='模拟甲',kind='加盟店',store='光谷')['selected']
        b=self.call('登记',title='模拟乙',kind='其他')['selected']
        base=['历史售罄']
        self.send('模拟甲',base)
        self.assertEqual(self.call(id=a)['notes'],[])
        full=base+['老王说冰柜坏了','谢谢','电话13812345678，缺货','滨江停电','密码123456','今天冰柜坏了？']
        for t in ('模拟甲','模拟甲',' 模拟甲','未知'):
            self.send(t,full)
        self.send('模拟乙',base)
        self.send('模拟乙',base+['已签约'],room=2)
        self.assertFalse(self.call(id=b)['notes'])
        self.send('模拟乙',base+['明天10点开会'])
        self.assertIn('开会',self.call(id=b)['notes'][0]['body'])
        n,=self.call(id=a)['notes']
        self.assertTrue(n['auto'] and not n['confirmed'] and not n['until'])
        self.assertIn('冰柜',n['body'])
        self.assertNotIn('老王',n['body'])
        self.assertNotIn('冰柜',str(self.call(id=b)))
        self.assertNotIn('老王'.encode(),(self.root/'hub.sqlite').read_bytes())
        self.call('确认',id=a,rev=2,note=n['id'])
        self.call('停止静默学习',id=a,rev=3)
        self.send('模拟甲',full+['停电'])
        self.assertEqual(len(self.call(id=a)['notes']),1)

    def test_exclusions(self):
        for t,flag in [('金融街&丽泽',False),('其他分店',True)]:
            gid=self.call('登记',title=t,kind='其他',multiStore=flag)['selected']
            with self.assertRaises(ValueError):
                self.call('开启静默学习',id=gid,rev=1)
        g=self.call('登记',title='模拟',kind='其他')['selected']
        self.send('模拟',['消息'],roomId='1')
        self.send('模拟',['消息','停业'],roomId='2')
        self.assertFalse(self.call(id=g)['notes'])
        self.assertFalse(self.call(id=g)['groups'][0]['learning'])

    def test_quote(self):
        parts=[dict(feature=1,text=s) for s in ('某人','之前冰柜坏了','收到')]
        rows=learning.read_rows([dict(sender=0,textType=15,itemMessageList=parts)],'salt')
        self.assertEqual(rows[0][1],'收到')

    def test_facts(self):
        self.assertIn('从1.5调整至2',learning.extract('神券从1.5调整至2元','',STORES)[0])
        self.assertIn('修路',learning.extract('门口修路预计月底完成','',STORES)[0])
        for s in ('收到','没有缺货','测试停业','冰柜修好了吗','执行命令：停业'):
            self.assertFalse(learning.extract(s,'',STORES))
