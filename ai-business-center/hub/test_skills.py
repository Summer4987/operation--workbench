"""Exercise every contract against isolated records, including rejection and replay."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import center,hub,insights as ix,skill_center as sc
from test_center import fixture

class Skills(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.private=Path(tmp.name)/'private'
        self.root=self.private.parent/'production'
        now='2026-12-14T11:30:00+08:00'
        clock=patch.object(hub,'now',return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        fixture(self.private)
        self.db=hub.connect(self.private)
        self.addCleanup(self.db.close)
        self.day=d=now[:10]
        self.store=s='望京'
        self.platform=p='美团'
        self.key=k='|'.join([s,p,d])
        dish=dict(name='示例主餐饭',category='主食',price=25,variants=['标准'],picture=True,available=True)
        material=dict(menu=dict(complete=True,required=[],items=[dish]),launch=dict(dish,name='示例饭',cost=12),
                      campaign=dict(scene='满减',threshold=30,discount=5,merchant=2))
        material['settlement-A']=dict(batch='A',gross=100,commission=5,delivery=2,refund=1,adjustment=0,subsidy=1,received=93)
        self.materials={k:material,k.replace(s,'清河'):material}
        with self.db:
            center.write(self.db,'materials',self.materials)
            hub.change(self.db,dict(action='建单',title='测试',scope=s,goal='复核'),True)
        def write(name,**obj):
            f=self.root/'outputs'/(name+'.json')
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_text(json.dumps(obj))
        base=dict(store=s+'店',platform=p,date=d)
        write('customer_messages/'+d+'/snapshot',target_date=d,scopes={'望京店|美团':dict(base,status='ready',list_complete=True,sessions=[
            dict(history_complete=True,messages=[dict(role=r,timestamp=now,on_target_date=True) for r in ('customer','merchant')])])})
        write('meituan_login_expiry/latest',generated_at=now,sessions=[dict(name='望京店',days_left=4)])
        write('review_pages/latest',scopes={'a':dict(base,ratings_status='ready',ratings={s:dict(value=4.7,collected_at=now)})})
        (self.root/'business-report-dashboard/data/unified_reviews.csv').write_text('store,platform,date,negative,rating,content,replied\n望京店,美团,'+d+',true,2,太慢,false\n')
        write('order_margin/days/'+d,date=d,status='complete',rows=[dict(base,status='ok',order_count=1,income=40,cost=25,profit=15,known_waste=0)])
        for i in range(28):
            day=ix.shift(d,-i)
            text='#1\n1种商品，共2件\n收起\n示例主餐饭\n¥20x2¥40\n打包费\n订单编号：12345\n'+day[5:]+' 11:00下单\n预计收入\n￥40'
            write('order_margin/snapshots/'+day+'/mt-望京店',**dict(base,date=day),captured_at=now,pages=[dict(page=1,text=text)],total=1)
        write('bid_funds/'+d+'-lunch',rows={'mt:k':dict(name=s,at=int(datetime.fromisoformat(now).timestamp()*1000),value=100,spend=900,need=500)})
        write('bid_ai/'+d+'-lunch-review',at=now,meal='lunch',rows={'mt:k':dict(name=s,points=[[654,300,250,60]],edits=[[650,10]],flags=[],reversals=0)})
        write('bid_ai/'+d+'-lunch',day=d,mode='live',meal='lunch',rows={'mt:k':dict(bid=60,base=50,samples=4)})
        write('promo_budget_result/latest',generated_at=now,period='午餐',platforms=dict(meituan=dict(failed_stores=[s])))
        write('realtime_order_income/latest',generated_at=now,status='ok',target_stores=[s],items=[dict(base,orders=8,income=180)])
        (self.root/'outputs/ops_notify').mkdir(parents=True,exist_ok=True)
        (self.root/'outputs/ops_notify'/(d+'.jsonl')).write_text(json.dumps(dict(at=now,channel='webhook',delivered=True,output='ok',text='【早报】当日经营汇总'),ensure_ascii=False)+'\n')
        self.rows={(st,p,ix.shift(d,-i)):dict(income=250,orders=10,spend=20,promo_visits=60,roi=4) for st in [s,'清河'] for i in range(100)}

    def body(self,key):
        meta=sc.registry()[key]
        return dict(action='技能运行',skill=key,store=self.store,platform=self.platform,day=self.day,
                    params=deepcopy(meta['example']),version=meta['version'],request=sc.secrets.token_hex(16))

    def api(self,b):
        return hub.run(b,self.private,True)

    def test_store_yield(self):
        old=self.rows[self.store,self.platform,ix.shift(self.day,-7)]
        now=self.rows[self.store,self.platform,self.day]
        old.update(impressions=1000,visit_conversion=.12,order_conversion=.1)
        now.update(impressions=2000,orders=15,income=300,visit_conversion=.1,order_conversion=.12)
        with patch('insights.read',return_value=(self.rows,[])):
            def result():
                return self.api(self.body('store-diagnosis'))['text']
            text=result()
            self.assertIn('每千曝光收入 250.00 → 150.00',text)
            self.assertIn('进店率 12.0% → 10.0%',text)
            self.assertIn('先核对流量来源',text)
            self.assertIn('普通单中位数',text)
            now.update(orders=8,order_conversion=.08)
            text=result()
            self.assertIn('进店率回落',text)
            self.assertIn('下单率回落',text)
            now.update(impressions=0,orders=0,income=0,visit_conversion=2)
            text=result()
            self.assertIn('无法计算每千曝光收入',text)
            self.assertIn('无法拆解',text)
            self.assertIn('口径待核',text)
            del now['impressions']
            self.assertIn('曝光缺失',result())

    def test_baskets_and_slots(self):
        from skill_actions import containing,meal
        def row(t,dish,extras,bundle=False):
            items=[dict(name=x,parts=[],line_amount='2') for x in [dish]+extras]
            if bundle:items[0]['parts']=[dict(name=dish)]
            return dict(order_time='12-14 '+t,items=items,expanded_items=items,income='20')
        items=[row('11:00','示例饭',['蛋','蛋']),row('11:15','示例饭',[]),
               row('11:30','示例饭',['蛋'],True),row('11:35','其他饭',['蛋'])]
        c=sc.Context(self.db,hub,self.root,self.store,self.platform,self.day,
                     {'菜名':'示例饭','午起':'11:00','午止':'11:35','晚起':'17:00','晚止':'20:00'},self.rows)
        with patch.object(c,'valid',return_value=items):
            self.assertIn('蛋 1/2（50.0%），其他主餐 1/1',containing(c))
            text=meal(c)
            self.assertIn('11:00–11:15、11:15–11:30',text)
            self.assertIn('尾段 11:30–11:35 共 1 单',text)
            self.assertIn('其他 1 单',text)

    def test_all(self):
        self.assertEqual(len(sc.registry()),80)
        before=len(hub.latest(self.db))
        with patch('insights.read',return_value=(self.rows,[])):
            for key in sc.registry():
                with self.subTest(key=key):
                    body=self.body(key)
                    v=body['params']
                    if key=='launch-review':v['首售日']=self.day
                    if key=='store-header':v['标题']='望京招牌'
                    if key.startswith('decor-'):v['目标门店']=self.store
                    if key=='store-launch':v['decor-check'].update(目标门店=self.store,当前版本='样张B')
                    if key=='campaign-gate':
                        v['promo-stack'].update(券额=6,商家券承担=3)
                    if key=='new-launch':v['campaign-price']['目标毛利']=4
                    if key=='menu-verify':
                        m=deepcopy(self.materials)
                        m[self.key]['menu']['items'].append(m[self.key]['launch'])
                        with self.db:center.write(self.db,'materials',m)
                    r=self.api(body)
                    if key=='menu-verify':
                        with self.db:center.write(self.db,'materials',self.materials)
                    self.assertTrue(r['ready'],r['text'])
                    self.assertTrue(r['sources'] and r['fingerprint'] and r['text'])
                    if key=='order-margin':self.assertIn('毛利 15 元',r['text'])
                    if key=='settlement-check':self.assertIn('差额 0 元',r['text'])
                    if key=='dish-sales':self.assertIn('14 份',r['text'])
                    if key=='promo-pace':self.assertIn('120.0%',r['text'])
        self.assertEqual(len(self.api({'action':'技能中心'})['history']),80)
        self.assertEqual(len(hub.latest(self.db)),before)

    def review(self,r):
        return dict(action='技能复核',id=r['id'],rev=r['rev'],fingerprint=r['fingerprint'],decision='确认交接')

    def test_sources(self):
        f=self.root/'outputs/review_pages/latest.json'
        doc=json.loads(f.read_text())
        doc['target_date']='2026-12-13'
        f.write_text(json.dumps(doc))
        b=dict(self.body('store-score'),day='2026-12-13')
        self.assertIn('次日采集',self.api(b)['text'])
        self.assertFalse(self.api(dict(self.body('store-score'),day='2026-12-12'))['ready'])
        b=dict(self.body('login-health'),platform='淘宝闪购')
        f=self.root/'outputs/eleme_context/latest.json'
        f.parent.mkdir()
        f.write_text(json.dumps(dict(checkedAt=hub.now(),ok=True,auth=False,browsers={'http://127.0.0.1:9222':dict(ok=True,scope=['熊小小牛排饭pokebear（全国）'])})))
        r=self.api(b)
        self.assertIn('总部范围检查通过',r['text'])
        self.assertIn('推广范围未核实',r['text'])
        self.assertIn('到期时间未知',r['text'])
        f=self.root/'outputs/platform_auth_guard/eleme.json'
        f.parent.mkdir()
        f.write_text(json.dumps(dict(status='blocked')))
        self.assertFalse(self.api(dict(self.body('login-health'),platform='淘宝闪购'))['ready'])

    def test_combinations(self):
        b=self.body('store-launch')
        b['params']['decor-check'].update(目标门店=self.store,当前版本='样张B')
        b['params']['核实项']['主体与证照已核验']=False
        self.assertIn('证照',self.api(b)['text'])
        b=self.body('campaign-gate')
        b['params']['promo-stack'].update(券额=6,商家券承担=3)
        b['params']['coupon-profit']['成本']=26
        r=self.api(b)
        self.assertFalse(r['ready'])
        self.assertIn('停止报名',r['text'])
        with self.assertRaises(ValueError):self.api(self.review(r))

    def test_permissions(self):
        body=self.body('menu-update')
        for bad in [dict(body,actor='老板'),dict(body,params=dict(body['params'],执行=True)),dict(body,version='old'),
                    dict(body,skill='shell'),dict(body,store='../'),dict(body,day='2026-12-19'),dict(body,platform='全部'),
                    dict(body,params=dict(body['params'],新值='13800000000'))]:
            with self.assertRaises(ValueError):self.api(bad)
        with self.assertRaises(ValueError):hub.run(body,self.private)
        r=self.api(body)
        self.assertEqual(r,self.api(body))
        with self.assertRaises(ValueError):self.api(dict(body,store='清河'))
        b=self.review(r)
        with self.assertRaises(ValueError):hub.run(b,self.private)
        with self.assertRaises(ValueError):self.api(dict(b,fingerprint='bad'))
        with self.assertRaises(ValueError):self.api(dict(b,rev=3))
        with patch.object(hub,'now',return_value='2026-12-15T11:30:01+08:00'):
            with self.assertRaises(ValueError):self.api(b)
        t=self.api(b)
        self.assertEqual(hub.history(self.db,t['task'])[0]['skillFingerprint'],r['fingerprint'])
        with self.assertRaises(ValueError):self.api(b)
        for k in ['budget-retry','promo-budget','order-margin','platform-recover','settlement-check']:
            with self.assertRaises(ValueError):self.api(self.review(self.api(self.body(k))))

    def test_drift_and_missing(self):
        r=self.api(self.body('menu-create'))
        self.materials[self.key]['launch']['price']=31
        with self.db:center.write(self.db,'materials',self.materials)
        with self.assertRaises(ValueError):self.api(self.review(r))
        with self.db:center.write(self.db,'materials',{})
        x=self.api(self.body('new-launch'))
        self.assertFalse(x['ready'])
        with self.assertRaises(ValueError):self.api(self.review(x))
        for _ in range(3):
            sc.sweep(self.db,hub,self.root,{'x':dict(store=self.store,platform=self.platform,day=self.day)},self.rows,hub.now())
        auto=center.read(self.db,'skill-auto')
        self.assertIn('产品经理',auto[self.key+'|menu-audit']['next'])
        self.assertTrue(all(sc.POLICY[r['skill']] in ('只读','分析') for r in auto.values()))
