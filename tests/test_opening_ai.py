import unittest
from datetime import datetime
from unittest.mock import patch
from scripts import opening_ai as o

class Opening(unittest.TestCase):
    now=datetime(2026,12,13,9,48)

    def test_increment_and_preview(self):
        def row(minute,actual,expected,simulation=False):
            return dict(type="decision",at=int(datetime(2026,12,12,17,minute).timestamp()*1000),
                        before=60,expected=expected,actual=actual,simulation=simulation)
        state={"openingBids":{"a|2026-12-12|dinner":dict(at=1,bid=50)},
               "logs":[row(2,10000,12000),row(32,11000,14000),row(38,22000,15000,True)]}
        self.assertEqual(o.history(state,self.now,"dinner"),[[1,50,0.5,60,1]])
        self.assertFalse(o.history(state,self.now,"lunch"))

    def test_observed_bid_is_not_simulated_target(self):
        row=dict(type="decision",at=int(datetime(2026,12,12,11).timestamp()*1000),
                 before=70,after=100,actual=500,expected=1000,simulation=True)
        state={"logs":[row]}
        self.assertEqual(o.history(state,self.now,"lunch"),[])
        self.assertEqual(o.history(state,self.now,"lunch",True),[[1,None,0.5,70,1]])

    def test_limits(self):
        def sample(n,s):return ['mt',50,None,n,s,[],[],[],n]
        inputs=dict(a=sample(3,.7),b=sample(1,.5),c=sample(3,1.4),d=sample(0,None))
        with patch.object(o.ai,'invoke',return_value='{"0":1,"1":1,"2":-1,"3":-1}'):
            d=o.plan(self.now,'lunch',inputs,False)
            self.assertEqual([r['bid'] for r in d['rows'].values()],[60,50,40,50])
            self.assertEqual(d['mode'],'preview')
        with patch.object(o.ai,'invoke',side_effect=['{}','{"0":9}']):
            d=o.plan(self.now,'lunch',inputs,True)
            self.assertEqual(d['provider'],'history')
            self.assertTrue(all(r['bid']==50 for r in d['rows'].values()))

    def test_both_openings_exclude_business_history(self):
        data={tag+":1":[tag,None,[98765],[87654],None,None] for tag in ("el","mt")}
        with patch.object(o.ai.meal,"load",return_value={}):
            inputs=o.prepare(self.now,"lunch",data)
        self.assertEqual(inputs["el:1"][6:8],[None,None])
        self.assertEqual(inputs["mt:1"][6:8],[None,None])
        inputs["mt:1"][6:8]=[[98765],[87654]]
        with patch.object(o.ai,"invoke",return_value='{"0":0,"1":0}') as invoke:
            o.plan(self.now,"dinner",inputs,False)
            for token in ("98765","87654","转化","进店率","下单率"):
                self.assertNotIn(token,invoke.call_args.args[1])

    def test_live_ceiling_and_fallback(self):
        rows=[dict(type="decision",simulation=False,before=110,expected=1000,actual=800,
                   at=int(datetime(2026,12,12,h,m).timestamp()*1000)) for h,m in [(10,40),(12,23)]]
        recent=[[1,70,.8,110,1]]
        self.assertEqual(o.rapid_cap_count({"logs":rows},self.now,"lunch",recent),1)
        rows[-1]["simulation"]=True
        self.assertEqual(o.rapid_cap_count({"logs":rows},self.now,"lunch",recent),0)
        inputs={"el:1":["el",70,None,3,.8,[],None,None,3,[],2]}
        with patch.object(o.ai,"invoke",return_value='{"0":0}'):
            self.assertEqual(o.plan(self.now,"lunch",inputs,False)["rows"]["el:1"]["bid"],80)
        with patch.object(o.ai,"invoke",return_value='{}'):
            self.assertEqual(o.plan(self.now,"lunch",inputs,False)["rows"]["el:1"]["bid"],70)

    def test_slow_original_price_not_mixed_with_later_spend(self):
        logs=[]
        for day in (10,11,12):
            at=int(datetime(2026,12,day,10,38).timestamp()*1000)
            d=dict(type='decision',at=at,before=30,after=50,expected=1000,actual=300,
                   readAt=at,budget=12000,simulation=False)
            logs.extend([d,dict(d,type='verified',at=at+6000)])
        recent=[[1,30,1.39,50,1],[2,30,1.3,60,1],[3,30,1.2,50,1]]
        count=lambda:o.slow_openings(dict(logs=logs),self.now,'lunch',recent,30)
        self.assertEqual(count(),3)
        logs[-1]['simulation']=True
        logs[2]['actual']=999
        self.assertEqual(count(),1)
        data={'mt:1':['mt',30,recent[0],3,1.3,[],None,None,3,recent,0,None,30,True,2]}
        with patch.object(o.ai,'invoke',return_value='{"0":0}'):
            self.assertEqual(o.plan(self.now,'lunch',data,False)['rows']['mt:1']['bid'],40)
        with patch.object(o.ai,'invoke',return_value='{}'):
            self.assertEqual(o.plan(self.now,'lunch',data,False)['rows']['mt:1']['bid'],30)
