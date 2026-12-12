import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import business_recap as rec


class TestRecap(unittest.TestCase):
    def setUp(self):
        self.day = '2026-12-11'
        self.rows = {(rec.shift(self.day,i),s,p):dict(orders=10+i,impressions=100+i*10,
                      visit_conversion=.5,order_conversion=.2) for i in range(29)
                      for p in rec.PLATFORMS for s in ['甲','乙']}

    def test_partial(self):
        del self.rows['2026-12-04','甲','美团']
        r=rec.build(self.rows,self.day)
        self.assertEqual(r['orders'],40)
        self.assertEqual(r['metrics']['orders'],[20,-14,2])
        self.assertIsNone(r['stores'][1]['diff'])
        self.assertEqual(r['stores'][0]['parts'][0]['driver'],'曝光')
        self.assertEqual(r['stores'][0]['median'],55)

    def test_residual(self):
        self.rows[self.day,'甲','美团']['orders']=1
        part=rec.diagnose(self.rows,self.day,'甲','美团')
        self.assertFalse(part['driver'])
        self.assertEqual(sum(part['impacts'].values()),part['diff'])

    def test_model(self):
        r=rec.build(self.rows,self.day)
        with self.assertRaises(ValueError):
            rec.advise(r,lambda *a,**k:'{"0":["曝光","核对活动入口"],"1":["虚构","明天涨价"]}')
        self.assertNotIn('tip',r['stores'][0])
        rec.advise(r,lambda *a,**k:'{"0":["曝光","核对活动入口"],"1":["曝光","查自然流量"]}')
        self.assertEqual(r['provider'],'Codex')

    def test_snapshot(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'data'
            path.mkdir()
            snap=dict(status='ok',generated_at=self.day+' 20:01:10',stores=[],pospal_stores=[
                dict(store='直营店',orders=55,platforms={'饿了么':dict(orders=10),'美团':dict(orders=8)})])
            (path/'realtime-history.json').write_text(json.dumps(dict(snapshots=[snap])))
            rows,_=rec.realtime(Path(d),self.day,'20')
            self.assertEqual(sum(r['orders'] for r in rows.values()),18)
            self.assertFalse(rec.realtime(Path(d),self.day,'13')[0])


if __name__ == '__main__':
    unittest.main()
