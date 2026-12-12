from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from business_recap import build
from recap_language import narrate


def example(current,base,period='全天'):
    data={(day,'甲',platform):dict(orders=n) for day,ns in [('2026-12-11',current),('2026-12-04',base)]
          for platform,n in zip(('美团','淘宝闪购'),ns)}
    return build(data,'2026-12-11',period)


class Language(unittest.TestCase):
    def test_drop(self):
        r=example([108,10],[152,10])
        p=r['stores'][0]['parts'][0]
        p['now'].update(order_conversion=.2677,impressions=5935,complaints=3,roi=7.27)
        p['base'].update(order_conversion=.3784,impressions=5098,roi=11.72)
        s=narrate(r)['stores'][0]['story']
        self.assertIn('曝光多了837次',s['why'])
        self.assertIn('38人下单，现在约有27人',s['why'])
        self.assertIn('11.72元变成7.27元',s['detail'])
        self.assertIn('还不能断定',s['next'])

    def test_lunch(self):
        r=example([30,27],[45,28],'晚间')
        lunch=example([20,14],[30,12],'午间')
        s=narrate(r,lunch)['stores'][0]['story']
        self.assertIn('午间以后比上周同期少了8单',s['why'])
        self.assertNotIn('毛利',s['result'])

    def test_profit(self):
        r=example([100,50],[90,30])
        for p in r['stores'][0]['parts']:
            p['now']['profit']=80
            p['base']['profit']=95
        s=narrate(r)['stores'][0]['story']
        self.assertIn('毛利少了30元',s['result'])
        self.assertIn('毛利却没增加',s['next'])

    def test_offset(self):
        r=narrate(example([40,60],[50,50]))
        self.assertIn('和上周同期一样',r['headline'])
        self.assertIn('抵消',r['stores'][0]['story']['next'])


if __name__=='__main__':
    unittest.main()
