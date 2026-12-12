"""Read-only store diagnostics. Only aggregated numbers leave the data directory."""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from meituan_lunch_review import load, name

PLATFORMS = ('美团', '淘宝闪购')
FIELDS = dict(orders='订单', income='收入', impressions='曝光', visit_conversion='进店率',
              order_conversion='下单率', new_customer_orders='新客单', old_customer_orders='老客单',
              new_customer_order_conversion='新客转化', old_customer_order_conversion='老客转化',
              repurchase_rate_30d='近30日复购', spend='推广花费', roi='估算推广回报',
              profit='订单毛利', rating='样本均分', negative='差评', complaints='客诉会话')
FUNNEL = ['impressions', 'visit_conversion', 'order_conversion']
ACTIONS = {
    '曝光':'核对活动入口、推广消耗时段和自然流量',
    '进店率':'对照同商圈门店检查首图、配送时长和展示价',
    '下单率':'检查热销品库存、起送门槛和结算到手价',
    '新客':'复核新客券覆盖和首单到手价',
    '老客':'对照回购周期，查常购商品供应与老客优惠',
    '推广':'对照推广花费和估算回报，核算获客成本',
    '履约':'抽查差评与客诉涉及的商品、出餐和配送环节',
    '毛利':'核对折扣、商品结构和单均成本',
    '时段':'按午晚高峰核对营业状态与订单变化',
    '验证':'查当日活动和操作记录，选相似店做同期对照',
    '观察':'继续观察下一次同口径数据',
}


def shift(day, n):
    return (date.fromisoformat(day) - timedelta(days=n)).isoformat()


def number(value):
    try:
        v = float(value)
        if math.isfinite(v):
            return round(v, 5)
    except (TypeError, ValueError):
        pass


def platform(p):
    return '淘宝闪购' if p == '饿了么' else p


def daily(root, day):
    data = root / 'business-report-dashboard/data'
    rows = {}
    reviews = defaultdict(list)
    for prefix in ('', 'direct_'):
        for kind in ('daily', 'reviews'):
            file = data / f'{prefix}unified_{kind}.csv'
            if not file.exists():
                continue
            with file.open(encoding='utf-8-sig') as f:
                for r in csv.DictReader(f):
                    if not shift(day, 28) <= r['date'] <= day or platform(r['platform']) not in PLATFORMS:
                        continue
                    key = r['date'], name(r['store']), platform(r['platform'])
                    if kind == 'daily':
                        rows[key] = {k:number(r.get(k)) for k in FIELDS if number(r.get(k)) is not None}
                    elif number(r['rating']) is not None:
                        reviews[key].append((float(r['rating']), r['negative'].lower() in ('1','true')))
    for key, sample in reviews.items():
        if key in rows:
            rows[key].update(rating=round(statistics.mean(x for x,_ in sample),2),
                             negative=sum(b for _,b in sample), samples=len(sample))
    for d in (day, shift(day, 7)):
        out = root / 'outputs'
        for folder, field, metrics in [('promo_roi','items',['spend','roi']),
                                       ('eleme_roi','items',['spend','roi']),
                                       ('order_margin/days','rows',['profit'])]:
            payload = load(out / folder / (d+'.json'))
            if payload.get('date') != d:
                continue
            for r in payload.get(field, []):
                key = d, name(r['store']), platform(r['platform'])
                if key in rows and r.get('status') == 'ok' and r.get('date') == d:
                    rows[key].update({k:number(r.get(k)) for k in metrics if number(r.get(k)) is not None})
        add_complaints(root,d,rows)
    return rows


def add_complaints(root,d,rows):
    # Match the cached classification to its original snapshot. Only export fixed labels.
    topics = {'漏送或错送':('漏送','少送','错送','漏餐','少餐','错餐'),
              '餐具':('餐具','筷子'), '送达时间':('超时','迟到','送晚'),
              '餐品温度':('凉','冷','未加热'), '异物':('异物','头发'),
              '包装':('包装','洒了','撒了','漏汤'), '口味':('口味','太咸','太辣')}
    folder = root / 'outputs/customer_messages' / d
    snap = load(folder / 'snapshot.json')
    if snap.get('target_date') != d:
        return
    from customer_complaints import analysis
    issues = analysis(snap,folder,generate=False)
    if issues is None:
        return
    for ident,scope in snap['scopes'].items():
        key = d,name(scope['store']),platform(scope['platform'])
        if key in rows and scope.get('status')=='ready' and scope.get('list_complete'):
            notes=[v for (sid,_),v in issues.items() if sid==ident and v]
            rows[key]['complaints']=len(notes)
            rows[key]['topics']=[label for label,words in topics.items()
                                 if any(w in note for note in notes for w in words)]



def realtime(root, day, hour):
    history = load(root / 'data/realtime-history.json').get('snapshots', [])
    rows, stamps = {}, {}
    for s in history:
        stamp = s['generated_at']
        d = stamp[:10]
        if not shift(day,28) <= d <= day or s.get('status') != 'ok' or stamp[11:13] != hour or int(stamp[14:16]) > 5:
            continue
        if d in stamps:
            continue
        stamps[d] = stamp[11:16]
        for store in s['stores'] + (s.get('pospal_stores') or []):
            for p, r in store.get('platforms', {}).items():
                if platform(p) not in PLATFORMS or r.get('source') in ('daily_reset','account_scope') or r.get('income_status') == 'account_out':
                    continue
                row = {k:number(r.get(k)) for k in ('orders','income') if number(r.get(k)) is not None}
                if r.get('income_status','trusted') != 'trusted':
                    row.pop('income', None)
                rows[d,name(store['store']),platform(p)] = row
    return rows, stamps


def attribution(a,b):
    """Symmetric decomposition of estimated orders, with unallocated residual."""
    if not all(k in r for k in FUNNEL + ['orders'] for r in (a,b)):
        return {}
    if any(not 0 <= r[k] <= 1 for r in (a,b) for k in FUNNEL[1:]):
        return {}
    result = {}
    for k in FUNNEL:
        x,y = [j for j in FUNNEL if j != k]
        weight = (2*a[x]*a[y]+a[x]*b[y]+b[x]*a[y]+2*b[x]*b[y])/6
        result[FIELDS[k]] = round((a[k]-b[k])*weight,1)
    result['口径差'] = round(a['orders']-b['orders']-sum(result.values()),1)
    return result


def total(values):
    return round(sum(values),2) if values and None not in values else None


def diagnose(rows, day, store, p):
    def get(i):
        return rows.get((shift(day,i),store,p), {})
    a,b = get(0),get(7)
    delta = {k:round(a[k]-b[k],5) for k in FIELDS if k in a and k in b}
    impacts = attribution(a,b)
    diff = delta.get('orders')
    driver = ''
    if diff and impacts and abs(impacts['口径差']) <= max(2,abs(diff)*.3):
        matches = [k for k,v in impacts.items() if k!='口径差' and v*diff>0]
        if matches:
            driver = max(matches,key=lambda k:abs(impacts[k]))
    return dict(platform=p, now=a, base=b, diff=diff, impacts=impacts, driver=driver)


def build(rows,day,period='全天',stamps=None):
    shops = sorted({s for d,s,p in rows if d == day})
    stores = []
    for s in shops:
        parts = [diagnose(rows,day,s,p) for p in PLATFORMS]
        def orders(i):
            return total([rows.get((shift(day,i),s,p),{}).get('orders') for p in PLATFORMS])
        now = orders(0)
        diff = total([r['diff'] for r in parts])
        history = [orders(i) for i in (7,14,21,28)]
        recent = [orders(i) for i in range(14)]
        lead = max(parts,key=lambda r:(r['diff'] or 0)*(1 if (diff or 0)>0 else -1))
        summary = '缺少同期数据' if now is not None else '当期数据不全'
        choices = ['观察']
        if diff is not None:
            summary = f"{lead['platform']} {lead['diff']:+.0f} 单" if lead['diff'] else '双平台持平'
            if lead['driver']:
                summary += ' · '+lead['driver']+('提升' if lead['diff']>0 else '下降')
                choices.insert(0,lead['driver'])
            a,b = lead['now'],lead['base']
            for field,label in [('new_customer_orders','新客'),('old_customer_orders','老客')]:
                if field in a and field in b and (a[field]-b[field])*diff>0:
                    choices.append(label)
            if any(a.get(k,0)>0 for k in ('negative','complaints')):
                choices.append('履约')
            if 'roi' in a:
                choices.append('推广')
            if 'profit' in a:
                choices.append('毛利')
            if diff:
                choices.append('时段')
                if not lead['driver']:
                    choices.reverse()
            if diff>0:
                choices.append('验证')
        stores.append(dict(store=s,orders=now,diff=diff,summary=summary,parts=parts,
                           median=statistics.median(history) if None not in history else None,
                           yesterday=orders(1),week=total(recent[:7]),lastWeek=total(recent[7:]),
                           choices=choices,action=choices[0]))
    stores.sort(key=lambda r:(r['diff'] is None,-abs(r['diff'] or 0)))
    matched = [r for r in stores if r['diff'] is not None]
    if not matched:
        raise ValueError('缺少完整同店同期数据')
    metrics = {}
    for k in ('orders','income','profit','spend'):
        pairs = [part for r in matched for part in r['parts'] if all(k in part[t] for t in ('now','base'))]
        if pairs:
            current,base = [total([p[t][k] for p in pairs]) for t in ('now','base')]
            metrics[k] = [current,round(current-base,2),len(pairs)]
    return dict(day=day,period=period,stamp=(stamps or {}).get(day,''),base=shift(day,7),
                baseStamp=(stamps or {}).get(shift(day,7),''),stores=stores,count=len(matched),
                metrics=metrics,orders=total([r['orders'] for r in stores]),
                platforms={p:sum(r['parts'][i]['diff'] for r in matched) for i,p in enumerate(PLATFORMS)},
                provider='规则分析')


def advise(report, invoke):
    facts = {}
    for i,r in enumerate(report['stores']):
        facts[str(i)] = {k:r[k] for k in ('diff','parts','choices','median','week','lastWeek')}
    prompt = """你是给餐饮老板汇报的店长。每家店选一个最值得做的事，用日常口语说清具体要看哪样菜、哪项优惠或哪类顾客。
系统已算好上周同日的单量变化、新老客、进店和下单、毛利、推广和客诉。先读这些结果，别再叫老板自己算。
增长时给一个其他店能试的小做法。下降时只指出一个还缺证据的问题。只有快报时，说清下一步最值得等哪个数据。
不能编造活动、断言因果、改预算出价。缺数据不等于零，评价样本不是门店总评分。
不要写核查、复测、漏斗、口径、拆解、对标、维度、验证、复盘、掉单环节等术语。不要写数字。
只返回 JSON 对象，每个编号对应数组 [从 choices 原样选的一项,一句不超过三十五个汉字的建议]。""" + json.dumps(facts,ensure_ascii=False)
    result = json.loads(invoke('Codex',prompt,timeout=150))
    picks = []
    for i,r in enumerate(report['stores']):
        key,tip = result[str(i)]
        if key not in r['choices'] or not isinstance(tip,str) or not 4<=len(tip)<=60 or any(c.isdigit() or c in '<>\n' for c in tip):
            raise ValueError('不符合复盘格式')
        picks.append((key,tip))
    for r,(key,tip) in zip(report['stores'],picks):
        jargon=('核查','复测','漏斗','口径','拆解','对标','维度','验证','复盘','归因','触达','环节','同期','对照','转化','基准','拉通','预算','出价')
        r.update(action=key,tip=tip,plainTip=not any(word in tip for word in jargon))
    report['provider']='Codex'
