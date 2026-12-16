from datetime import datetime,timedelta
import unittest
from scripts import promo_safety as s,opening_ai as o
from unittest.mock import patch

class Safety(unittest.TestCase):
    def test_alert_once_and_recovery(self):
        t=datetime(2026,12,17,16,30)
        r={'淘宝闪购':dict(missing=[],failed=[],problem='读取失败',active=13,paused=3,confirmed=13)}
        state={}
        def poll(m):return s.evaluate(t+timedelta(minutes=m),r,state)
        self.assertEqual(poll(0),[])
        self.assertIn('升级',poll(10)[0])
        self.assertEqual(poll(11),[])
        r['淘宝闪购']['problem']=''
        self.assertIn('恢复',poll(13)[0])
        self.assertEqual(poll(14),[])
        self.assertIn('13/13',poll(51)[0])
        self.assertEqual(poll(52),[])

    def test_transient_stores_do_not_report_an_unannounced_recovery(self):
        t=datetime(2026,12,17,18,30)
        state={}
        for m,names in [(0,['甲']),(6,['乙']),(10,['乙']),(11,[])]:
            r={'美团':dict(missing=[],failed=names,problem='')}
            self.assertFalse(s.evaluate(t+timedelta(minutes=m),r,state))
        self.assertFalse(state['incidents'])

    def test_day_type_floor_and_chase(self):
        self.assertTrue(o.workday(datetime(2026,12,13).date(),{'2026-12-13':'上班'}))
        self.assertFalse(o.workday(datetime(2026,12,14).date(),{'2026-12-14':'休'}))
        inp={'el:1':['el',60,None,4,1.6,[],None,None,4,[],0,None,50,True]}
        with patch.object(o.ai,'invoke',return_value='{"0":-1}'):
            self.assertEqual(o.plan(datetime.now(),'lunch',inp,False)['rows']['el:1']['bid'],60)
            inp['el:1'][13]=False
            inp['el:1'][1]=50
            self.assertEqual(o.plan(datetime.now(),'lunch',inp,False)['rows']['el:1']['bid'],50)
