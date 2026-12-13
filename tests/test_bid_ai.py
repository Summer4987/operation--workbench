import unittest
from datetime import datetime
from unittest.mock import patch
from scripts import bid_ai as b


class BidAI(unittest.TestCase):
    now = datetime(2026,12,13,11,10)
    data = {"mt:5":["mt",None,[],[],None,None],"el:5":["el",None,[],[],None,None]}

    def test_cap_and_fallback(self):
        with patch.object(b.ai,'invoke',side_effect=['{"0":[30,10,2]}','{"0":[20,20,0,3],"1":[0,10,1,5]}']) as f:
            doc=b.build(self.now,self.data,True)
            self.assertEqual(doc['rows'],{'mt:5':[10,20,0,5],'el:5':[30,10,0,5]})
            self.assertEqual(doc['provider'],'Antigravity')
            self.assertEqual(f.call_args_list[0].args[0],"Codex")
            self.assertNotIn('mt:5',f.call_args.args[1])

    def test_bad_outputs_fall_back_to_rules(self):
        with patch.object(b.ai,'invoke',side_effect=['{"0":[0,0,3],"1":[10,10,1]}',RuntimeError()]):
            self.assertEqual(b.build(self.now,self.data,True)['rows'],{})
        self.assertEqual(b.SLOTS,list(range(628,750,3))+list(range(1018,1200,3)))
        self.assertNotIn(750,b.SLOTS)

    def test_manual_pause_is_platform_specific(self):
        mt={'stores':[dict(id='a',name='五一广场店',paused=True)]}
        el={'stores':[dict(shopId='b',name='五一广场店')]}
        with patch.object(b.ai.meal,'load',side_effect=[mt,el,{'shops':['b']},{}]):
            self.assertEqual(list(b.collect(self.now)),['el:b'])

    def test_opening_speed(self):
        t=int(self.now.timestamp()*1000)
        mt={'day':'2026-12-13','stores':[dict(id='a',name='清河',snapshotAt=t,bid=60,expected=5000,spend=3000,platformBudget=14000)]}
        prev=dict(day=mt['day'],meal='lunch',samples={'mt:a':[t-300000,2700,4400,50,14000]})
        with patch.object(b.ai.meal,'load',side_effect=[mt,{},{},prev]):
            data=b.collect(self.now)
        self.assertEqual(data['mt:a'][4],[5,300,600,10])
        self.assertEqual(data['mt:a'][1][-1],11000)
        with patch.object(b.ai,'invoke',return_value='{"0":[10,20,0,3]}'):
            self.assertEqual(b.build(self.now,data,True)['rows']['mt:a'][3],3)

    def test_meituan_sample_hold_defers_to_live_lunch_engine(self):
        def strategy(current=None, change=None, reason=5, tag="mt", now=self.now):
            key=tag+":5"
            data={key:[tag,current,[],[],change,None]}
            with patch.object(b.ai,"invoke",return_value='{"0":[0,20,%d,10]}' % reason):
                return b.build(now,data,True)["rows"][key]
        behind=[492,1040,50,7908]
        self.assertEqual(strategy(),[10,20,5,5])
        self.assertEqual(strategy(behind,[5,100,300,0]),[10,20,5,5])
        self.assertEqual(strategy(behind,[5,600,300,0])[0],0)
        for current in ([1000,1040,50,900],[1200,1040,50,900],[0,600,110,900],[0,600,50,0]):
            self.assertEqual(strategy(current)[0],0)
        for reason in (1,2,3,4):
            self.assertEqual(strategy(behind,reason=reason),[10,10,0,5])
        for reason in (0,6):
            self.assertEqual(strategy(behind,reason=reason),[0,20,reason,5])
        self.assertEqual(strategy(tag="el"),[30,20,0,5])
        self.assertEqual(strategy(now=self.now.replace(hour=17)),[0,20,5,10])

    def test_eleme_spend_only(self):
        data={"el:1":["el",[210,2000,50,6790],[98765],[87654],[3,10,200,0],None]}
        with patch.object(b.ai,"invoke",return_value='{"0":[0,10,1,10]}') as invoke:
            for hour,cap in [(11,30),(17,30)]:
                doc=b.build(self.now.replace(hour=hour),data,True)
                self.assertEqual(doc["rows"]["el:1"],[cap,10,0,5])
                for token in ("98765","87654"):
                    self.assertNotIn(token,invoke.call_args.args[1])

    def test_mt_no_business_input_or_legacy_veto(self):
        data={"mt:1":["mt",[200,3000,60,8000],[98765],[87654],[3,0,300,0],None]}
        with patch.object(b.ai,"invoke",return_value='{"0":[0,20,1,10]}') as invoke:
            for hour,cap in [(11,10),(17,20)]:
                result=b.build(self.now.replace(hour=hour),data,True)
                self.assertEqual(result["rows"]["mt:1"],[cap,10,0,5])
                for token in ("98765","87654","转化","进店率","下单率"):
                    self.assertNotIn(token,invoke.call_args.args[1])
