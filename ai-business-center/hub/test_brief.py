import unittest
import json
from tempfile import TemporaryDirectory
from pathlib import Path
import daily_brief as brief
import task_view


class Brief(unittest.TestCase):
    def test_complaints(self):
        day='2026-12-14'
        msg=dict(on_target_date=True,role='customer',content='隐私内容 塑料吗')
        session=dict(id='a',messages=[msg,msg,dict(msg,role='merchant',reply_type='门店回复',content='申请食安理赔')])
        scope=dict(date=day,status='ready',list_complete=True,store='甲',platform='美团',
                   sessions=[session,session,dict(session,id='b',group=True),dict(session,id='c',messages=[dict(msg,on_target_date=False)])])
        data=dict(scopes={'a':scope},target_date=day,generated_at=day)
        result=brief.complaints(data,day)
        self.assertEqual(len(result['rows']),1)
        self.assertTrue(result['rows'][0]['urgent'])
        self.assertNotIn('隐私内容',str(result))
        self.assertEqual(brief.complaints(data,'2026-12-15'),{})

    def test_platform_cards(self):
        self.assertFalse(brief.classify('订单号 1 后处理超时')['topic'])
        self.assertTrue(brief.classify('配送超时')['topic'])
        self.assertNotIn('不适',brief.classify('没熟')['topic'])

    def test_review(self):
        day='2026-12-14'
        row=dict(date=day,rating=1,content='牛油果发黑',review_id='x',replied=False)
        v=dict(status='ready',bad_reviews=[row,row],negative_count=2)
        data=dict(review_summary=dict(used_date=day,status='ready',collected_at=day,stores={'甲':dict(date=day,platforms={'美团':v})}))
        self.assertEqual(len(brief.reviews(data,day)['rows']),1)
        self.assertEqual(brief.reviews(data,'2026-12-15'),{})
        v['negative_count']=3
        self.assertEqual(brief.reviews(data,day)['count'],0)

    def test_comparison(self):
        with TemporaryDirectory() as d:
            folder=Path(d)
            data=dict(summary=dict(total_orders=3,total_income=21,platform_store_count=2,missing_count=0,income_missing_count=0,account_out_count=0),
                      stores=[dict(store='甲',orders=3)],target_stores=['甲'],status='ok',generated_at='2026-12-15 11:01')
            (folder/'latest.json').write_text(json.dumps(data))
            for minute,expected in [('05',True),('07',False)]:
                (folder/'2026-12-08.jsonl').write_text(json.dumps(dict(data,generated_at='2026-12-08 11:'+minute)))
                self.assertEqual('previous' in brief.live(folder,'2026-12-15'),expected)
            self.assertFalse(brief.live(folder,'2026-12-16'))

    def test_held(self):
        t=dict(kind='task',scope=task_view.SCOPE,title='经营报表覆盖和财务口径补齐')
        self.assertTrue(task_view.deferred(t))
        self.assertFalse(task_view.system(dict(t,scope='门店')))


class Promo(unittest.TestCase):
    def setUp(self):
        import promotion
        from datetime import datetime
        self.now=datetime.fromisoformat('2026-12-15T12:00:00+08:00')
        self.at=int(self.now.timestamp()*1000)
        self.row=dict(name='银泰城店',spend=4000,expected=5000,bid=60,state='ok',live=True,
                      status='running',promotionStatus='running',bound=True,day='2026-12-15',snapshotAt=self.at)
        self.doc=dict(day=self.row['day'],generatedAt=self.at,stores=[self.row])
        self.report=promotion.report

    def test_separate_pause_and_missing(self):
        self.doc['stores']+=[dict(self.row,name='丽泽门店',paused=True),dict(self.row,name='滨江',expected=None),
                             dict(self.row,name='光谷',simulation=True),dict(self.row,name='金融街',spend=0)]
        result=self.report(self.doc,'淘宝闪购',self.now)
        self.assertEqual((result['spend'],result['plan'],result['count']),(4000,10000,2))
        self.assertEqual(len(result['rows']),16)
        self.assertNotIn('snapshotAt',str(result))
        self.doc['stores'].append(self.row)
        self.assertFalse(self.report(self.doc,'淘宝闪购',self.now))

    def test_expiry(self):
        self.assertEqual(self.report(self.doc,'美团',self.now)['count'],1)
        self.row['dataUpdatedAt']=self.at-16*60000
        self.assertIsNone(self.report(self.doc,'美团',self.now)['spend'])
        self.doc['day']='2026-12-14'
        self.assertFalse(self.report(self.doc,'美团',self.now))
