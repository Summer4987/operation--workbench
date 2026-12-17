import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta
import hub
import bot_learning as learning
import bot_reason


class Archive(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.a=self.register('甲')
        self.b=self.register('乙')
        src=Path(__file__).resolve().parents[2]/'scripts/qwai_patches/group_silent.patch'
        ns={}
        exec('\n'.join(x[1:] for x in src.read_text().split('@@ -0,0 +1,')[1].splitlines()[1:]),ns)
        self.observe=ns['observe']

    def register(self,name):
        return hub.run(dict(action='BOT管理',op='登记',title=name,kind='其他'),self.root,True)['selected']

    def read(self,gid,**options):
        return hub.run(dict(action='BOT聊天记录',id=gid,**options),self.root,True)

    def send(self,name,texts,room=3):
        rows=[dict(sender=0,nameList=['成员原名'],textType=15 if isinstance(t,list) else 1,
                   itemMessageList=[dict(text=x,feature=1) for x in (t if isinstance(t,list) else [t])]) for t in texts]
        p=dict(socketType=2,list=[dict(type=101,titleList=[name],roomType=room,messageList=rows)])
        self.observe(p,'binding',self.root)
        learning.capture(self.root,p,'binding',[])

    def test_private_search(self):
        self.send('甲',['旧记录'])
        data=['旧记录','会议移到周四','收到','收到','密码123456',['其他成员','会议移到周四','我确认']]
        self.send('甲',data)
        self.send('甲',data)
        self.send('甲',data+['私聊'],2)
        self.send('未登记',data)
        with self.assertRaises(ValueError):
            hub.run(dict(action='BOT聊天记录',id=self.a),self.root)
        self.assertEqual(self.read(self.b)['total'],0)
        out=self.read(self.a)
        self.assertEqual(out['total'],5)
        for forbidden in ('成员原名','旧记录','123456','私聊'):
            self.assertNotIn(forbidden,str(out))
        self.assertEqual(self.read(self.a,q='周四')['total'],2)
        self.assertEqual(self.read(self.a,day='2001-01-01')['total'],0)
        seq=out['rows'][0]['seq']
        with self.assertRaises(ValueError):
            self.read(self.b,op='删除',seq=seq)
        self.read(self.a,op='删除',seq=seq)
        self.assertEqual(self.read(self.a)['total'],4)
        self.assertNotIn('会议移到周四'.encode(),(self.root/'hub.sqlite').read_bytes())

    def test_retention(self):
        self.send('甲',['基线'])
        self.send('甲',['基线']+[str(i) for i in range(34)])
        first=self.read(self.a)
        self.assertTrue(first['more'])
        self.assertEqual(len(self.read(self.a,before=first['rows'][-1]['seq'])['rows']),4)
        with hub.connect(self.root) as db:
            learning.archive(db,self.root)
            db.execute("update history.messages set at=? where seq=1",((datetime.now(learning.CST)-timedelta(days=181)).isoformat(),))
        self.assertEqual(self.read(self.a)['total'],33)
        bot_reason.run(self.root,lambda _:dict(memories=[]))
        with hub.connect(self.root) as db:
            learning.archive(db,self.root)
            self.assertEqual(db.execute('select count(*) from history.messages').fetchone()[0],33)
