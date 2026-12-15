import unittest
from datetime import datetime
from scripts import bid_funds as f


class Funds(unittest.TestCase):
    def test_balance(self):
        self.assertEqual(f.check(0,1,2,200),"已用尽")
        self.assertEqual(f.check(0,1,1300000,200),"待核实")
        self.assertEqual(f.check(None,1,2,200),"待核实")
        self.assertEqual(f.check(100,1,2,200),"偏低")
        self.assertEqual(f.check(200,1,2,200),"")
        self.assertEqual(f.check(200,3,2,200),"待核实")

    def test_opening(self):
        s = {"openingBids":{"abc|2026-12-14|preDinner":{"target":50,"bid":50}}}
        self.assertFalse(f.opening_ok(s,"2026-12-14","dinner"))
        self.assertTrue(f.opening_ok(s,"2026-12-14","preDinner"))

    def test_flat(self):
        rows = [dict(at=t*60000,actual=0,expected=t,type="decision",simulation=False) for t in [1,4,7]]
        self.assertTrue(f.flat(dict(logs=rows),420000,0))
        self.assertFalse(f.flat(dict(logs=rows),420000,120000))
        rows[-1]["actual"]=2
        self.assertFalse(f.flat(dict(logs=rows),420000,0))

    def test_monday(self):
        doc = dict(longxia=dict(calendar=dict(chinaHolidays={})),
                   budgetSettings=dict(entries=[dict(name="清河店",platforms={"美团":{
                       "weekday":{"lunchBudget":14000},"weekend":{"lunchBudget":8400}}})]))
        self.assertEqual(f.budget_map(doc,datetime(2026,12,14))["美团","清河店"]["lunchBudget"],14000)
        self.assertEqual(f.budget_map(doc,datetime(2026,12,13))["美团","清河店"]["lunchBudget"],8400)

    def test_auto_funded(self):
        def state(key):
            return {"config":{"fleet":{"binding":{"key":key}}}}
        self.assertEqual(len(f.AUTO_FUNDED),5)
        for key in f.AUTO_FUNDED:
            self.assertTrue(f.auto_funded("mt",state(key)))
            self.assertFalse(f.auto_funded("el",state(key)))
        self.assertFalse(f.auto_funded("mt",state("267168671|32346101|cpc-manual")))
        self.assertFalse(f.auto_funded("mt",{}))
        self.assertEqual(f.store_name("朝阳门店"),"朝阳门店")

    def test_hours(self):
        day="2026-12-14"
        snap=dict(day=day,deliveryHours="自定义时段 10:30-12:00等",bidScope="10:00-14:00")
        self.assertIn("核实",f.hours_check("mt",{},snap,day,True))
        self.assertIsNone(f.hours_check("mt",{},snap,day,False))
        st=dict(delivery=dict(day=day,hours=[[630,750],[1050,1140]]))
        self.assertEqual(f.hours_check("el",st,{},day,True),"")
        self.assertIn("17:30",f.hours_check("el",st,{},day,False))

    def test_meal_alerts(self):
        for m in (589,595,599,605,629,970,976,979,982,990,1019):
            self.assertFalse(f.balance_alert("mt","待核实",3,m,None))
            for status in ("偏低","已用尽"):
                self.assertTrue(f.balance_alert("mt",status,1,m,m))
        for m in (601,985,630,1020):
            self.assertTrue(f.balance_alert("mt","待核实",3,m,None))
            self.assertFalse(f.balance_alert("mt","待核实",2,m,None))
            self.assertFalse(f.balance_alert("mt","待核实",3,m,m-3))
        self.assertTrue(f.balance_alert("mt","待核实",3,1035,1020))
        self.assertTrue(f.balance_alert("el","待核实",3,976,None))
