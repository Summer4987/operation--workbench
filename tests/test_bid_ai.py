import unittest
from datetime import datetime
from unittest.mock import patch
from scripts import bid_ai as b


class BidAI(unittest.TestCase):
    now = datetime(2026,12,13,11,10)
    data = {"mt:5":["mt",None,[],[],None,None],"el:5":["el",None,[],[],None,None]}

    def test_cap_and_fallback(self):
        with patch.object(b.ai,'invoke',side_effect=['{"0":[30,10,2]}','{"0":[20,20,3,3],"1":[0,10,1,5]}']) as f:
            doc=b.build(self.now,self.data,True)
            self.assertEqual(doc['rows'],{'mt:5':[10,20,3,5],'el:5':[0,10,1,5]})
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
        with patch.object(b.ai,'invoke',return_value='{"0":[10,20,3,3]}'):
            self.assertEqual(b.build(self.now,data,True)['rows']['mt:a'][3],3)
