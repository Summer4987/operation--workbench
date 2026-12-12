from datetime import datetime
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from run_business_recap import scheduled, brief
import business_recap as rec


class TestRunner(unittest.TestCase):
    def test_schedule(self):
        for h,m,want in [(8,15,('2026-12-12','全天')),(13,15,('2026-12-13','午间')),
                         (20,30,('2026-12-13','晚间')),(0,5,None)]:
            self.assertEqual(scheduled(datetime(2026,12,13,h,m)),want)

    def test_notice(self):
        rows={(day,'甲',p):{'orders':orders} for day,orders in
              [('2026-12-11',30),('2026-12-04',40)] for p in rec.PLATFORMS}
        self.assertIn('甲少了20单',brief(rec.build(rows,'2026-12-11')))


if __name__ == '__main__':
    unittest.main()
