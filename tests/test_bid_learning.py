import tempfile
import unittest
import json
from pathlib import Path
from datetime import date,datetime,timedelta
from unittest.mock import patch
from scripts import bid_learning as bl,opening_ai as op,bid_ai


class Learn(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,12,14)
        ts=int(datetime(2026,12,14,11).timestamp()*1000)
        base=dict(at=ts,before=50,after=70,curve='a'*24,budget=10000,scope='x')
        self.logs=[dict(base,type='decision',simulation=False,readAt=ts-500,actual=2000,expected=2700,action='increase_bid'),
                   dict(base,type='verified',at=ts+3000),
                   dict(base,type='decision',at=ts+180000,before=70,after=70,readAt=ts+175000,simulation=False,actual=2100,expected=3000)]

    def test_filters(self):
        self.assertEqual(len(bl.outcomes(self.logs,self.day,'lunch')),1)
        self.assertFalse(bl.outcomes(self.logs,self.day,'dinner'))
        for i,change in [(0,dict(simulation=True)),(1,dict(opening=True)),(1,dict(after=60)),(2,dict(readAt=self.logs[0]['at'])),(2,dict(budget=9000)),(2,dict(actual=1800)),(2,dict(curve='b'*24))]:
            logs=self.logs.copy()
            logs[i]=dict(logs[i],**change)
            self.assertFalse(bl.outcomes(logs,self.day,'lunch'))
        self.assertFalse(bl.outcomes(self.logs[::2],self.day,'lunch'))

    def test_replay(self):
        event=bl.outcomes(self.logs,self.day,'lunch')[0]
        h=[(str(self.day-timedelta(days=6-i)),[dict(event,delta=10 if i%2 else 20,over=i%2==0,error=100 if i%2 else 400,spent=300)]) for i in range(6)]
        self.assertEqual(bl.replay(h)[0]['gain'],.75)
        self.assertFalse(bl.replay(h[:-1]))
        self.assertFalse(bl.replay(h*0))
        h[-1][1][0]['error']=500
        self.assertFalse(bl.replay(h))
        h[-1][1][0].update(error=50,learned=True)
        self.assertFalse(bl.replay(h))

    def test_archive_and_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            out=root/'outputs/bid_learning'
            src=root/'outputs/bid_ai';src.mkdir(parents=True)
            (root/'state-1.json').write_text(json.dumps(dict(logs=self.logs)))
            r=dict(name='测试',points=[[660,2000,2700,50],[663,2100,3000,70]],edits=[[660,20]])
            (src/'2026-12-14-lunch-review.json').write_text(json.dumps(dict(at='2026-12-14T13:15',meal='lunch',rows={'mt:1':r,'mt:2':dict(r,fundsExhausted=True)})))
            bl.archive(out,self.day,'lunch',fleet=root)
            self.assertFalse(out.exists())
            d=bl.archive(out,self.day,'lunch',True,fleet=root)
            self.assertEqual(d,bl.archive(out,self.day,'lunch',True,fleet=root))
            self.assertEqual(len(bl.dashboard(root)['entries']),1)
            nxt=self.day+timedelta(days=1)
            self.assertEqual(bl.evidence(out,nxt,'lunch'),{'mt:1':[1,1,0,0]})
            self.assertFalse(bl.evidence(out,nxt,'dinner'))
            self.assertFalse(bl.evidence(out,self.day,'lunch'))
            (out/'disabled').touch()
            self.assertFalse(bl.evidence(out,nxt,'lunch'))

    def test_learning_not_a_bid(self):
        s=['mt',50,None,3,.8,[],None,None,3,[],0,[4,5,0,1]]
        with patch.object(op.ai,'invoke',return_value='{"0":1}') as inv:
            x=op.plan(datetime(2026,12,15,9,48),'lunch',{'mt:1':s},False)
            self.assertEqual(x['rows']['mt:1']['bid'],60)
            self.assertIn('[4, 5, 0, 1]',inv.call_args.args[1])
        self.assertEqual(bid_ai.LEARNING,{805:'lunch',1225:'dinner'})

    def test_uncertain_dinner_excluded_from_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src=root/'outputs/bid_ai'
            src.mkdir(parents=True)
            row=dict(type='decision',at=int(datetime(2026,12,14,17,12).timestamp()*1000),
                     simulation=False,uncertainDinner=True)
            (root/'state-1.json').write_text(json.dumps(dict(logs=[row])))
            (src/'2026-12-14-dinner-review.json').write_text(json.dumps(dict(
                at='2026-12-14T20:15',meal='dinner',rows={'mt:1':dict(points=[[1032,0,0,50]])})))
            result=bl.archive(root/'outputs/bid_learning',self.day,'dinner',fleet=root)
            self.assertTrue(result['rows']['mt:1']['excluded'])
