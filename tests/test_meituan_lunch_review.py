import json
import unittest
from pathlib import Path
from datetime import datetime
from tempfile import TemporaryDirectory
from scripts import meituan_lunch_review as meal
from scripts.set_longxia_bid_policy import updated_config


class LunchReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = datetime(2026,12,14,11,10)
        self.ts = self.now.timestamp()*1000

    def put(self,path,obj):
        file = self.root/path
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text(json.dumps(obj)+'\n')

    def test_cap_and_opening(self):
        self.put('outputs/meituan_budget_automation/test午餐20261214.json',
                 dict(mode='commit',results=[dict(keyword='望京',ok=True,afterBudget=105)]))
        self.put('fleet-public-status.json',dict(generatedAt=self.ts,stores=[dict(name='望京店',id='p')]))
        def run(actual):
            self.put('state-p.json',dict(platformBudgetObservation=dict(
                day='2026-12-14',meal='lunch',expected=10500,actual=actual),
                openingBids={'a|2026-12-14|lunch':dict(at=self.ts-3600000,bid=50)}))
            return meal.check(self.root,self.root,self.now)
        self.assertEqual(run(10500),{})
        self.assertIn('平台80',run(8000)['望京'])
        self.assertEqual(updated_config({'longxia':{'templates':[{'maxBid':100}]}})['longxia']['templates'][0]['maxBid'],110)

    def test_missing_is_not_zero(self):
        path='outputs/realtime_order_income/2026-12-14.jsonl'
        def row(h):
            return dict(status='ok',generated_at='2026-12-14 '+h+':02:03',stores=[
                dict(store='清河店',platforms={'美团':{'orders':23}})])
        self.put(path,row('12'))
        self.assertEqual(meal.midday(self.root,'2026-12-14'),{})
        with (self.root/path).open('a') as f:
            f.write(json.dumps(row('13'))+'\n')
        result=meal.review(self.root,self.root,self.now)
        self.assertEqual(result['清河']['noon'],0)
        self.assertIsNone(result['清河']['noon_mean'])
        self.assertIn('清河 0 / 缺',meal.digest(result))
