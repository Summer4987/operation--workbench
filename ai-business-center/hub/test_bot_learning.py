import tempfile
import unittest
from pathlib import Path
import hub
import bot_reason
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
        calls=[]
        def fake(messages):
            calls.append(str(messages))
            return dict(memories=[dict(summary=messages[0]['文字'],evidence=[1])])
        bot_reason.run(self.root,fake)
        self.assertEqual(len(calls),2)
        self.assertNotIn('13812345678',str(calls))
        self.assertNotIn('老王',str(calls))
        self.assertTrue(all(not ('开会' in x and '冰柜' in x) for x in calls))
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
            g=self.call(id=gid)['groups'][0]
            self.assertTrue(g['learning'] and g['multi'])
        g=self.call('登记',title='模拟',kind='其他')['selected']
        self.send('模拟',['消息'],roomId='1')
        self.send('模拟',['消息','停业'],roomId='2')
        self.assertFalse(self.call(id=g)['notes'])
        self.assertFalse(self.call(id=g)['groups'][0]['learning'])

    def test_quote(self):
        parts=[dict(feature=1,text=s) for s in ('某人','之前冰柜坏了','收到')]
        rows=learning.read_rows([dict(sender=0,textType=15,itemMessageList=parts)],'salt')
        self.assertEqual(rows[0][1],'收到')

    def test_model_context(self):
        gid=self.call('登记',title='模拟',kind='供应商')['selected']
        self.send('模拟',['早'])
        self.send('模拟',['早','餐盒周三到货'])
        bot_reason.run(self.root,lambda m:dict(memories=[]))
        self.send('模拟',['餐盒周三到货','更正，改周四'])
        def reason(m):
            self.assertEqual([x['新增'] for x in m],[False,True])
            return dict(memories=[dict(summary='餐盒改周四到货',evidence=[1,2])])
        bot_reason.run(self.root,reason)
        note,=self.call(id=gid)['notes']
        self.assertTrue(note['model'])
        self.assertIn('周四',note['body'])
        self.send('模拟',['更正，改周四','已经签约'])
        def paused(m):
            self.call('暂停',id=gid,rev=2)
            return dict(memories=[dict(summary='已经签约',evidence=[2,3])])
        bot_reason.run(self.root,paused)
        self.assertEqual(len(self.call(id=gid)['notes']),1)

    def test_invalid(self):
        for summary in ['订单少了500单','丽泽已确认','电话13812345678']:
            with self.assertRaises(ValueError):
                bot_reason.validate(dict(memories=[dict(summary=summary,evidence=[1])]),[{'新增':True,'文字':'订单少了'}])
