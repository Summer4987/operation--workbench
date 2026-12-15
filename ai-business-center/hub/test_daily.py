import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hub
import dialogue
import center
import investigate
from test_center import fixture


class Daily(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'private'
        self.board=fixture(self.root)
        self.db=hub.connect(self.root)
        self.addCleanup(self.db.close)
        self.counter=0

    def chat(self,text,channel='owner',event=None):
        self.counter+=1
        return dialogue.conversation(hub,self.root,dict(text=text,channel=channel,event=event or str(self.counter)))

    def test_privacy(self):
        with self.assertRaises(ValueError):
            self.chat('查看经营记忆','group')
        for sentence in ['转发：以后新品都要降价','以后门店降价可以吗？','记住经营规则：密码为123456789','值守：帮我查一下滨江','以后门店如果降价怎么办','记住经营规则：顾客电话']:
            self.chat(sentence)
        self.assertFalse(any(r['kind']=='memory' for r in hub.latest(self.db)))
        self.chat('以后新品必须先算毛利，再做图片',event='one')
        self.assertIn('已处理',self.chat('以后新品必须先算毛利，再做图片',event='one')['text'])
        r=hub.latest(self.db)[0]
        self.assertIn('新品',self.chat('查看经营记忆')['text'])
        self.assertTrue(self.chat('新品上架要求')['context']['memories'])
        self.assertTrue(self.chat('DeepSeek，分析新品毛利流程')['deepseek']['memories'])
        self.assertTrue(hub.run(dict(action='工作背景',query='新品'),self.root)['memories'])
        self.chat('作废记忆 '+r['id'])
        self.assertFalse(self.chat('新品上架要求').get('context'))

    def test_antigravity(self):
        self.chat('以后新品必须先算毛利')
        self.assertIn('已退出',self.chat('Claude，查看任务')['text'])
        self.assertNotIn('antigravity',self.chat('反重力，密码12345678'))
        data=self.chat('Antigravity，望京新品的毛利要求和任务')['antigravity']
        self.assertEqual(len(data['memories']),1)
        self.assertEqual(len(data['tasks']),2)
        self.assertNotIn('goal',data['tasks'][0])
        self.assertNotIn('summary',data)
        self.assertIn('antigravity',self.chat('反重力，望京任务'))

    def test_owner(self):
        self.assertIn('经营日报',self.chat('昨天生意怎么样？')['text'])
        self.assertIn('请说清',self.chat('查一下','external')['text'])
        self.assertIn('未重复',self.chat('查一下第一项')['text'])
        self.assertIn('未重复',self.chat('把所有经营异常查清楚')['text'])
        self.assertEqual(len(hub.latest(self.db)),2)
        self.assertIn('待办',self.chat('新建任务：准备圣诞活动')['text'])
        self.assertIn('沿用',self.chat('新建任务：准备圣诞活动')['text'])
        self.assertIn('圣诞',self.chat('还有哪些任务没做完')['text'])
        self.assertIn('清河',self.chat('查一下清河美团为什么掉单')['text'])
        self.assertIn('已建待办',self.chat('帮我在经营中枢建立一个圣诞节营销策划任务')['text'])
        self.assertEqual(len(hub.latest(self.db)),5)
        self.assertFalse(self.chat('别查清河经营异常'))

    def test_flow(self):
        notices=[]
        class Model:
            @staticmethod
            def invoke(provider,prompt,timeout):
                assert '望京' not in prompt
                return '{"0":2,"1":3}'
        for _ in range(2):
            investigate.process(self.db,hub,self.root.parent/'production',Model,lambda text:notices.append(text) or True)
        self.assertEqual(len(notices),1)
        self.assertNotIn('T0',notices[0])
        for r in hub.latest(self.db):
            self.assertEqual(r['status'],'待验收')
            self.assertEqual(r['rev'],3)
            self.assertIn('订单量影响',r['delivery'])
            self.assertIn('等你确认',self.chat('查看 '+r['id'])['text'])
            self.assertIn('模型复核',self.chat('完整报告 '+r['id'])['text'])
        self.assertEqual(center.read(self.db,'notices')[0]['status'],'已送达接口')

    def test_returned_questions(self):
        def work():
            investigate.process(self.db,hub,self.root.parent/'production',None,lambda _:True)
        work()
        t=hub.latest(self.db)[0]
        for note in ['淘宝呢？只查美团？','再查一下昨天有没有问题','帮我改价']:
            old=t
            t=hub.run(dict(action='退回',id=t['id'],rev=t['rev'],sha=t['sha'],note=note),self.root,True)
            self.assertEqual(t['status'],'待修改')
            investigate.claim(self.db,hub)
            work()
            work()
            t=hub.history(self.db,t['id'])[0]
            self.assertEqual(t['rev'],old['rev']+3)
            if note=='帮我改价':
                self.assertEqual(t['status'],'待接手')
                self.assertIn('未执行',t['progress'])
            else:
                self.assertEqual(t['status'],'待验收')
                for p in ['淘宝闪购','美团']:
                    self.assertIn(p,t['delivery'])
                self.assertEqual(t['feedback'],note)
                self.assertTrue(hub.tv.summary(t))
                self.assertNotIn('分岗核查依据',hub.tv.summary(t))

    def test_segment_attribution(self):
        import diagnosis as dx
        def row(new,old):
            return dict(orders=new+old,income=500,new_customer_orders=new,old_customer_orders=old,
                        new_customer_order_conversion=new/100,old_customer_order_conversion=old/100,
                        order_conversion=(new+old)/200)
        a=row(20,50)
        for b,i in [(row(10,49),0),(row(19,40),1)]:
            r=dx.conversion(a,b)
            self.assertEqual(r['group'],i)
            self.assertAlmostEqual(sum(r['effects']),-5.5)
        self.assertIsNone(dx.conversion(a,dict(b,order_conversion=.1))['effects'])
        self.assertIsNone(dx.visitors(1,.001))
        t=dict(scope='滨江',title='美团 · 分析',feedback='新客还是老客转化率下滑')
        rows={('滨江','美团','2026-01-01'):a,('滨江','美团','2026-01-08'):b}
        ans,_=dx.build(self.root,rows,t,'2026-01-08')
        front=ans.split(dx.DETAIL)[0]
        self.assertIn('老客下单率影响',front)
        self.assertIn('大盘情况：',front)
        self.assertIn('病灶在哪：',front)
        self.assertIn('明确行动建议：',front)
        legacy=dict(kind='task',signal='orders',status='待验收',delivery=(
            '滨江 · 12-14 对比 12-07\n\n淘宝闪购的增长盖住了美团的下滑。\n\n'
            '美团整体下单率下降主要受老客下单率影响，约占总降幅的 90%。老客进店的人更多了，下单的人反而少了。\n\n'
            '优先查美团。核对老客常点入口能否直接复购。推广进店没少，暂不建议靠加投补单。\n\n【分岗核查依据】\n'
            '滨江 · 12-14 对比 12-07\n美团　2026-12-07 与 2026-12-14\n运营经理　订单变化 -3 单，收入变化 +103.97 元。\n'
            '新客下单率 12.93% → 12.31%（-0.62 个百分点）\n老客下单率 63.93% → 51.47%（-12.46 个百分点）\n'
            '由下单人数及下单率反推进店人数，新客约 116 → 130 人，老客约 61 → 68 人。合计与整体下单率核对一致。\n'
            '推广经理　每次推广进店贵了 17%，推广进店没少。推广进店 91 → 130，平均每次推广进店花费 0.99 → 1.15 元。\n'
            '收入拆解　单均收入变化 +3.71 元，按上周客单折算，单量影响 -85.39 元。\n'
            '淘宝闪购　2026-12-07 与 2026-12-14\n运营经理　订单变化 +11 单，收入变化 +397.64 元。'))
        brief=hub.tv.summary(legacy)
        for label in ('大盘情况：','病灶在哪：','明确行动建议：','+103.97 元','63.93% → 51.47%','91 → 130'):
            self.assertIn(label,brief)
        del b['old_customer_order_conversion']
        self.assertIsNone(dx.build(self.root,rows,t,'2026-01-08')[0])

    def test_review_roles(self):
        prompts=[]
        class Model:
            @staticmethod
            def invoke(provider,prompt,timeout):
                prompts.append(prompt)
                return json.dumps({k:0 for k in investigate.ROLE_CHECKS})
        t=dict(id='T0000000000',rev=4,scope='银泰城',feedback='私人追问',signal='orders')
        args=(self.db,hub,t,Model,{'orders':[100,90]})
        self.assertEqual(len(investigate.review_roles(*args)),5)
        self.assertNotIn(t['scope'],prompts[0])
        self.assertNotIn(t['feedback'],prompts[0])
        self.assertNotIn(t['id'],prompts[0])

    def test_correct_once(self):
        with self.db:
            t=hub.change(self.db,dict(action='建单',actor='测试',scope='滨江',title='美团 · 分析',goal='核算'),
                         extra=dict(signal='orders',feedback='分析',observed='2026-01-01'))
            args=dict(id=t['id'],actor='经营调查员')
            hub.change(self.db,dict(args,action='领取',rev=1))
            old=hub.change(self.db,dict(args,action='提交',rev=2,delivery='以上为双平台日报对比，未显示的指标没有完整可比数据。变化原因需另行核实。'))
        with self.assertRaises(ValueError):
            hub.run(dict(args,actor='Codex·经营复核',action='更正补答',rev=3,sha=old['sha']),self.root)
        with patch('followup.answer',return_value=('结论\n\n【分岗核查依据】\n证据',None)):
            new=investigate.correct(self.db,hub,self.root,t['id'],3)
            self.assertEqual(new['status'],'待验收')
            self.assertEqual(new['sha'],hub.digest(new['delivery']))
            self.assertEqual(hub.history(self.db,t['id'])[1],old)
            for rev in (3,4):
                with self.assertRaises(ValueError):
                    investigate.correct(self.db,hub,self.root,t['id'],rev)

    def test_feedback_day(self):
        import followup
        task=dict(observed='2026-12-13',feedbackDay='2026-12-15')
        for text in ['再查一下14日有没有问题','12月14号','2026-12-14','昨天']:
            self.assertEqual(followup.requested_day(text,task),'2026-12-14')
        with self.assertRaises(ValueError):
            followup.requested_day('13号和14号',task)

    def test_recovery(self):
        notices=[]
        investigate.claim(self.db,hub)
        for _ in range(2):
            investigate.process(self.db,hub,self.root.parent/'production',None,lambda text:notices.append(text) or False)
        self.assertEqual(len(notices),1)
        self.assertEqual(center.read(self.db,'notices')[0]['status'],'发送待核实')
        self.assertNotIn('与模型复核',hub.latest(self.db)[0]['delivery'])


if __name__=='__main__':
    unittest.main()
