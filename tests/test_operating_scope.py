import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime
from unittest.mock import patch
from scripts import operating_scope as scope, bid_ai, promo_period_summary as summary, promo_safety, ops_digest


class Scope(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.day='2026-12-16'

    def test_only_complete_end_of_day(self):
        file=self.root/'realtime_order_income/latest.json'
        file.parent.mkdir()
        names='万松园 中关村 丽泽 五一广场 光谷 双井 安贞 望京 清河 滨江 金融街'.split()
        stores=[dict(store=s,orders=int(i!=0),platforms={'美团':dict(orders=0),'饿了么':dict(orders=int(i!=0))}) for i,s in enumerate(names)]
        doc=dict(status='ok',target_stores=names,stores=stores,
                 summary=dict(missing_count=0,income_missing_count=0,account_out_count=0,total_orders=10),
                 pospal=dict(status='ok',today=dict(date=self.day,stores=[dict(store=s+'店',orders=int(i!=0))
                        for i,s in enumerate('银泰城 万象城 金融城 保利中心 朝阳门'.split())])))
        def read(at):
            doc['generated_at']=doc['pospal']['generated_at']=self.day+' '+at
            file.write_text(json.dumps(doc))
            return scope.closed_stores(self.root,self.day)
        self.assertFalse(read('17:01'))
        self.assertEqual(read('20:01'),{'万松园','银泰城'})
        self.assertFalse(scope.closed_stores(self.root,'2026-12-17'))
        doc['pospal']['status']='login'
        stores[0]['platforms'].pop('美团')
        self.assertFalse(read('20:01'))

    def test_pauses_are_platform_specific(self):
        el=[dict(shopId='1',name='望京店',paused=True,state='blocked'),dict(shopId='2',name='光谷店',state='error')]
        mt=[dict(id='3',name='望京店',status='running'),dict(id='4',name='光谷店',status='inspection_paused')]
        with patch.object(bid_ai.ai.meal,'load',side_effect=[dict(stores=mt),dict(stores=el),dict(shops=['1','2'])]):
            self.assertEqual(set(bid_ai.shops()),{'mt:3','el:2'})
        lines,flags=summary.section('淘宝闪购',el,{},110)
        self.assertNotIn('望京',str(lines+flags))
        self.assertIn('光谷',str(flags))
        el[0].update(paused=False,state='ok')
        self.assertIn('望京',str(summary.section('淘宝闪购',el,{},110)))
        self.assertFalse(scope.paused('mt',dict(status='error',message='平台限流')))
        self.assertTrue(scope.paused('el',dict(switchOn=False)))

    def test_skips_before_opening_alerts_but_requires_16_stores(self):
        now=datetime(2026,12,16,17,21)
        for platform,(folder,file,key) in promo_safety.FILES.items():
            path=self.root/folder/file
            path.parent.mkdir()
            rows=[{key:str(i),'name':str(i),'paused':i<15,'pending':True} for i in range(16)]
            doc=dict(stores=rows,mode='live',on=True,day=self.day,generatedAt=int(now.timestamp()*1000))
            path.write_text(json.dumps(doc))
            r=promo_safety.inspect(self.root,platform,now)
            self.assertEqual((r['paused'],r['failed'],r['missing']),(15,['15'],['15']))
            rows.pop(0)
            path.write_text(json.dumps(doc))
            self.assertTrue(promo_safety.inspect(self.root,platform,now)['problem'])
