import unittest
from datetime import datetime
from unittest.mock import patch
from scripts import bid_ai as b


class BidAI(unittest.TestCase):
    now = datetime(2026,12,13,11,10)
    data = {"mt:5":["mt",None,[],[]],"el:5":["el",None,[],[]]}

    def test_cap_and_fallback(self):
        with patch.object(b.ai,'invoke',side_effect=['{"0":[30,10,2]}','{"0":[20,20,3],"1":[0,10,1]}']) as f:
            doc=b.build(self.now,self.data,True)
            self.assertEqual(doc['rows'],{'mt:5':[10,20,3],'el:5':[0,10,1]})
            self.assertEqual(doc['provider'],'Antigravity')
            self.assertEqual(f.call_args_list[0].args[0],"Codex")
            self.assertNotIn('mt:5',f.call_args.args[1])

    def test_bad_outputs_fall_back_to_rules(self):
        with patch.object(b.ai,'invoke',side_effect=['{"0":[0,0,3],"1":[10,10,1]}',RuntimeError()]):
            self.assertEqual(b.build(self.now,self.data,True)['rows'],{})
        self.assertIn(625,b.SLOTS)
        self.assertNotIn(750,b.SLOTS)

    def test_manual_pause_is_platform_specific(self):
        mt={'stores':[dict(id='a',name='五一广场店',paused=True)]}
        el={'stores':[dict(shopId='b',name='五一广场店')]}
        with patch.object(b.ai.meal,'load',side_effect=[mt,el,{'shops':['b']}]):
            self.assertEqual(list(b.collect(self.now)),['el:b'])
