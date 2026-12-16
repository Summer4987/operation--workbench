"""Aggregate only. Never copy raw reviews, chat, platform credentials or item identifiers."""
import csv
import json
import math
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

PLATFORMS = ('美团','淘宝闪购')
METRICS = {'orders':'订单','income':'收入','profit':'订单毛利','spend':'推广花费'}
STORES = '万松园 中关村 丽泽 五一广场 光谷 双井 安贞 望京 清河 滨江 金融街 万象城 保利中心 朝阳门 金融城 银泰城'.split()


def shift(day, n):
    return (date.fromisoformat(day)+timedelta(days=n)).isoformat()


def number(value):
    try:
        n=float(value)
        if math.isfinite(n):
            return n
    except (TypeError,ValueError):
        pass
    return None


def load(path):
    try:
        doc=json.loads(path.read_text())
        return doc if isinstance(doc,dict) else {}
    except (OSError,ValueError):
        return {}


def total(values):
    values=list(values)
    if values and None not in values:
        return round(sum(values),2)


def pct(a,b):
    if a is not None and b is not None and b>0:
        return round((a/b-1)*100,1)


def key(r):
    return (r.get('store','').rstrip('店'), '淘宝闪购' if r.get('platform')=='饿了么' else r.get('platform'), r.get('date',''))


def read(root, day, stores=STORES):
    start=shift(day,-119)
    rows={}
    reviews=defaultdict(list)
    issues=[]
    data=root/'business-report-dashboard/data'
    for prefix in ('','direct_'):
        for kind in ('daily','reviews'):
            path=data/(prefix+'unified_'+kind+'.csv')
            if not path.exists():
                issues.append(path.stem+' 未提供')
                continue
            with path.open(encoding='utf-8-sig',newline='') as f:
                for r in csv.DictReader(f):
                    s,p,d=k=key(r)
                    if not start<=d<=day or p not in PLATFORMS:
                        continue
                    if s not in stores:
                        if d==day:
                            issues.append('有未匹配门店，请核对名录')
                        continue
                    if kind=='reviews':
                        if number(r.get('rating')) is not None:
                            reviews[k].append((float(r['rating']),r.get('negative','').lower() in ('true','1')))
                        continue
                    if k in rows:
                        rows[k]={}
                        issues.append(f'{s} {p} {d} 日报重复，已排除')
                        continue
                    rows[k]={m:number(r.get(m)) for m in ('orders','income','customer_paid','customer_paid_orders','impressions','visit_conversion','order_conversion','new_customer_orders','old_customer_orders','new_customer_order_conversion','old_customer_order_conversion')}
    for k,group in reviews.items():
        if k in rows:
            rows[k].update(samples=len(group),negative=sum(x[1] for x in group),rating=round(sum(x[0] for x in group)/len(group),2))
    for folder,field,metrics in [('order_margin/days','rows',['profit']),('promo_roi','items',['spend','roi','promo_visits']),('eleme_roi','items',['spend','roi','promo_visits'])]:
        for f in (root/'outputs'/folder).glob('????-??-??.json'):
            if not start<=f.stem<=day:
                continue
            doc=load(f)
            if doc.get('date')!=f.stem:
                continue
            seen=set()
            for r in doc.get(field,[]):
                k=key(r)
                if k not in rows or k[2]!=f.stem or r.get('status')!='ok':
                    continue
                for m in metrics:
                    rows[k][m]=None if k in seen else number(r.get(m))
                seen.add(k)
    return rows,sorted(set(issues))


def summarize(rows, stores, platforms, d):
    records=[rows.get((s,p,d),{}) for s in stores for p in platforms]
    coverage={m:sum(r.get(m) is not None for r in records) for m in METRICS}
    result={m:total(r.get(m) for r in records) for m in METRICS}
    partial={m:total(r[m] for r in records if r.get(m) is not None) for m in METRICS}
    result.update(day=d,coverage=coverage,expected=len(records),partial=partial)
    return result


def closed(rows,s,day):
    return all(rows.get((s,p,day),{}).get('orders')==0 for p in PLATFORMS)


def diagnose(rows,s,p,day):
    if closed(rows,s,day):
        return []
    def at(i):
        return rows.get((s,p,shift(day,-i)),{})
    curr,prev=at(0),at(7)
    if any(x.get(m) is None for x in (curr,prev) for m in ('orders','income')):
        return []
    items=[]
    def add(code,priority,title,evidence,check):
        items.append(dict(code=code,priority=priority,title=title,evidence=evidence,check=check,
                          store=s,platform=p,day=day))
    a,b=total(at(i).get('orders') for i in range(3)),total(at(i+7).get('orders') for i in range(3))
    if not any(closed(rows,s,shift(day,-i)) for i in (1,2)) and a is not None and b is not None and b>=30 and a<=b*.8 and all(at(i)['orders']<at(i+7)['orders'] for i in range(3)):
        changes=[(pct(curr.get(k),prev.get(k)),label) for k,label in
                 [('impressions','曝光'),('visit_conversion','进店率'),('order_conversion','下单率')]]
        drops=[(n,label) for n,label in changes if n is not None and n<0]
        clue='先核对营业时段、库存与活动'
        if drops:
            v,label=min(drops)
            clue=f'末日{label}较上周同日变化 {v}%，先核对营业、库存与活动记录'
        add('orders',2,'连续三天订单低于上周同日',f'近三天 {a:g} 单，上周同期 {b:g} 单，变化 {pct(a,b)}%。',clue)
    elif (prev['orders']>=20 and curr['orders']<=prev['orders']*.8 and
          None not in (curr.get('order_conversion'),prev.get('order_conversion')) and
          0<=curr['order_conversion']<=1 and prev['order_conversion']<=1 and
          round(prev['order_conversion']-curr['order_conversion'],6)>=.05):
        add('conversion',2,'单日订单和下单率同时下降',
            f"订单 {prev['orders']:g} → {curr['orders']:g}，下单率 {prev['order_conversion']:.1%} → {curr['order_conversion']:.1%}。",
            '核对可售、起送门槛和活动变化')
    if curr.get('profit') is not None and curr['profit']<0:
        add('profit',4,'当日订单毛利为负',f"订单毛利 {curr['profit']:.2f} 元，日报 {curr['orders']:g} 单。",'核对成本模板、优惠承担与异常订单')
    if curr.get('negative',0)>=2:
        add('review',3,'当日多条差评',f"有效评价 {curr['samples']} 条，其中差评 {curr['negative']} 条。",'在原评价看板核对商品与履约问题，归纳共性')
    if curr['orders']>=20 and prev['orders']>=20:
        change=pct(curr['income']/curr['orders'],prev['income']/prev['orders'])
        if change is not None and change<=-15:
            add('ticket',1,'单均收入下降',f'与上周同日相比，单均收入变化 {change}%。','核对折扣、商品组合及订单结构')
    return items


def build(root, day, stores=STORES):
    rows,issues=read(root,day,stores)
    trend=[summarize(rows,stores,PLATFORMS,shift(day,-i)) for i in reversed(range(14))]
    profiles=[]
    alerts=[]
    for s in stores:
        current=summarize(rows,[s],PLATFORMS,day)
        before=summarize(rows,[s],PLATFORMS,shift(day,-7))
        channels=[]
        for p in PLATFORMS:
            channels.append(dict(name=p,day=rows.get((s,p,day),{}),week=rows.get((s,p,shift(day,-7)),{})))
            alerts.extend(diagnose(rows,s,p,day))
        profiles.append(dict(store=s,closed=closed(rows,s,day),current=current,before=before,channels=channels,
                             trend=[summarize(rows,[s],PLATFORMS,shift(day,-i)) for i in reversed(range(14))]))
    if any(trend[-1]['coverage'][m]!=trend[-1]['expected'] for m in ('orders','income')):
        issues.append('昨日订单或收入不完整，暂停自动建单')
    reviewStores=sum(bool(rows.get((s,p,day),{}).get('samples')) for s in stores for p in PLATFORMS)
    return dict(day=day,trend=trend,profiles=profiles,issues=issues,reviewStores=reviewStores,
                alerts=sorted(alerts,key=lambda a:-a['priority'])),rows


def evaluate(decision,rows,day):
    # Weekday matched pairs. Missing days are never replaced with zero.
    start=decision['start']
    metric=decision['metric']
    platforms=PLATFORMS if decision['platform']=='双平台' else [decision['platform']]
    days=decision['days']
    end=shift(start,days-1)
    pairs=[]
    for i in range(days):
        after=shift(start,i)
        if after>day:
            continue
        before=shift(after,-7)
        values=[]
        for s in filter(None,[decision['scope'],decision['control']]):
            for d in [before,after]:
                values.append(total(rows.get((s,p,d),{}).get(metric) for p in platforms))
        if None not in values:
            pairs.append(values)
    out=dict(n=len(pairs),end=end,asof=day,status='观察中' if end>day else '待复盘' if len(pairs)==days else '缺数据')
    if pairs:
        vals=[total(col) for col in zip(*pairs)]
        out.update(before=vals[0],after=vals[1],delta=pct(vals[1],vals[0]))
        if len(vals)==4:
            out.update(controlBefore=vals[2],controlAfter=vals[3],controlDelta=pct(vals[3],vals[2]))
            if None not in (out['delta'],out['controlDelta']):
                out['diff']=round(out['delta']-out['controlDelta'],1)
    return out


def metering(usage):
    calls=[u for u in usage or [] if isinstance(u,dict) and all(type(u.get(k))==int for k in ('input_tokens','output_tokens'))]
    if not calls:
        return {}
    return {k:sum(u.get(k+'_tokens',0) for u in calls) for k in ('input','cached_input','output')}


def imports(root,today):
    result=[]
    for folder in ['bid_ai','longxia_advisor']:
        for f in (root/'outputs'/folder).glob('*.json'):
            if not shift(today,-29)<=f.stem[:10]<=today:
                continue
            if folder=='bid_ai' and not re.fullmatch(r'\d{4}-\d\d-\d\d-(lunch|dinner)(-review|-exception)?',f.stem):
                continue
            doc=load(f)
            if not doc.get('provider'):
                continue
            task='店长只读顾问' if folder=='longxia_advisor' else ('午餐' if 'lunch' in f.stem else '晚餐')+('复盘' if 'review' in f.stem else '异常' if 'exception' in f.stem else '开场')
            result.append(dict(day=f.stem[:10],task=task,ref=f.stem,provider=doc['provider'],
                               status='有历史结果',**metering(doc.get('usage'))))
    return sorted(result,key=lambda r:r['ref'],reverse=True)
