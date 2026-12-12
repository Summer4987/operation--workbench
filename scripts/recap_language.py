"""Use the same verified facts in dashboard cards, store details and notifications."""
from __future__ import annotations

import math


def change(n, unit='单'):
    if n is None:
        return '暂时没法比较'
    if n == 0:
        return '持平'
    return ('多了' if n > 0 else '少了') + f'{abs(n):g}{unit}'


def platforms(values):
    return '，'.join(p + change(n) for p,n in sorted(values.items(),key=lambda pair:-abs(pair[1])))


def headline(report):
    _,diff,_ = report['metrics']['orders']
    n = report['count']
    scope = f'{n}家店' if n==len(report['stores']) else f'只看有上周记录的{n}家店，'
    comparison = '和上周同期一样' if diff==0 else '比上周同期'+change(diff)
    return f'{scope}总单量{comparison}。{platforms(report["platforms"])}。'


def gap(p,k):
    a,b = p['now'].get(k),p['base'].get(k)
    return round(a-b,5) if None not in (a,b) else None


def per_hundred(before,now):
    x,y = [math.floor(v*100+.5) for v in (before,now)]
    if x == y or min(x,y)==0:
        return f'下单率从{before:.1%}变成{now:.1%}'
    return f'每100人进店，原来约有{x}人下单，现在约有{y}人'


def customer_story(p):
    values = [(label,gap(p,key)) for label,key in [('老客','old_customer_orders'),('新客','new_customer_orders')]]
    known = [(label,n) for label,n in values if n is not None]
    known.sort(key=lambda pair:-abs(pair[1]))
    if len(known)==2 and sum(n for _,n in known)!=p['diff']:
        (first,x),(second,y)=known
        if abs(x)>2*abs(y):
            return f'{first}订单{change(x)}，{second}订单变化较小'
        if x*y>0:
            return '新客和老客的订单都'+('增加了' if x>0 else '减少了')
    return '，'.join(f'{label}订单{change(n)}' for label,n in known)


def funnel(p):
    a,b=p['now'],p['base']
    seen,visit,order=[gap(p,k) for k in ('impressions','visit_conversion','order_conversion')]
    notes=[]
    if seen is not None:
        if b['impressions'] and abs(seen)<.02*b['impressions']:
            notes.append('曝光跟上周差不多')
        else:
            notes.append('曝光'+change(seen,'次'))
    if visit and abs(visit)>=.001:
        notes.append(f"进店率从{b['visit_conversion']:.1%}变成{a['visit_conversion']:.1%}")
    if order and abs(order)>=.001:
        notes.append(per_hundred(b['order_conversion'],a['order_conversion']))
    return '，'.join(notes)


def extra(p):
    a,b=p['now'],p['base']
    notes=[]
    cost,roi=gap(p,'spend'),gap(p,'roi')
    if cost is not None:
        notes.append('推广费'+(change(round(cost,2),'元') if cost else f"两天都是{a['spend']:g}元"))
    if roi is not None:
        notes.append(f"估算每花1元推广费带来的收入从{b['roi']:.2f}元变成{a['roi']:.2f}元")
    for k,label,unit in [('complaints','客诉','次'),('negative','差评','条')]:
        if a.get(k):
            notes.append(f"有{a[k]}{unit}{label}"+(f"（上周{b[k]}{unit}）" if k in b else ''))
    if a.get('topics'):
        notes.append('客诉涉及'+'、'.join(a['topics']))
    return '，'.join(notes)


def advice(r,p,profit,quick):
    a=p['now']
    for part in r['parts']:
        if '异物' in part['now'].get('topics',[]):
            return part['platform']+'有顾客反映餐品里有异物。先请店长核实这单，确认顾客反馈和后厨排查都处理好了。'
    if not r['diff']:
        return '两边的变化抵消了，先看下次哪边还在掉单。' if p['diff'] else '两边单量都没变，先照常经营。'
    if quick:
        if r.get('plainTip') and r.get('tip'):
            return r['tip'].rstrip('。')+'。'
        return ('先看全天报表里有多少人进店、多少人下单，再决定怎么处理。' if r['diff']<0
                else '等全天报表出来，看看多出来的订单主要是新客还是老客下的。')
    if r['diff']>0 and profit is not None and profit<=0:
        return '多卖了单，毛利却没增加。先看看哪些套餐折扣大、赚得少。'
    if r['diff']<0 and (a.get('complaints',0)>=2 or a.get('negative',0)>=2):
        if a.get('topics'):
            return '先跟店长确认'+a['topics'][0]+'的问题处理好没有。还不能断定这就是订单减少的原因。'
        return '先看顾客反映的是不是同一个问题。还不能断定这就是订单减少的原因。'
    old,new=gap(p,'old_customer_orders'),gap(p,'new_customer_orders')
    if r['diff']>0 and old and new is not None and old>abs(new)*2 and old>=p['diff']*.5:
        if p['driver']=='进店率':
            return '先问店长有没有换过首图或给老客发券。弄清是哪项做法有效，再让其他店试。'
        return '先看看老顾客最常回购哪款套餐，再挑一家客群相似的店试试。'
    if r.get('plainTip') and r.get('tip'):
        return r['tip'].rstrip('。')+'。'
    if r['diff']<0:
        if (gap(p,'impressions') or 0)>=0 and (gap(p,'order_conversion') or 0)<0:
            return '先看热销菜有没有售罄，再看看顾客结账时要付的钱有没有变多。'
        return {'新客':'看看新客第一次下单能领什么券，结账时能不能用。',
                '老客':'先查老顾客常点的菜有没有缺货或涨价。',
                '进店率':'先看看顾客在列表里看到的价格和送达时间有没有变。',
                '曝光':'看看少单的时段，门店有没有暂停营业或退出活动。',
                '推广':'先看推广费是不是在用餐高峰前就花完了。',
                '履约':'先看看顾客反映最多的是哪件事。'}.get(r['action'],'先查热销菜有没有卖完、顾客到手价有没有变高。')
    return {'曝光':'问问店长这天有哪些活动，先弄清多出来的曝光从哪来。',
            '进店率':'问问店长有没有换首图或调整展示价，挑一家相似的店试试。',
            '下单率':'看看哪些套餐卖得更多，再问店长有没有调过价格或摆放位置。'
            }.get(p['driver'],'先看看多卖的是哪些菜，下周同一天再看能不能保持。')


def describe(r,quick=False,lunch=None):
    diff=r['diff']
    if diff is None:
        why='上周这个时段的记录不全' if r['orders'] is not None else '这次的订单记录不全'
        return dict(short=why,result=why+'，还不能判断涨跌。',why='',detail='',next='等两边的数据都齐了再比较。')
    p,q=sorted(r['parts'],key=lambda x:-abs(x['diff']))
    profit_parts=[gap(x,'profit') for x in r['parts']]
    profit=round(sum(profit_parts),2) if None not in profit_parts else None
    result='单量和上周同期一样' if diff==0 else '比上周同期'+change(diff)
    if profit is not None:
        result+='，毛利'+change(profit,'元')
    if not q['diff'] and diff:
        short=p['platform']+change(diff)+'，'+q['platform']+'没变'
    else:
        short=platforms({x['platform']:x['diff'] for x in (p,q)})
    reasons=[]
    detail=[]
    if quick:
        if lunch and lunch['diff'] is not None:
            after=diff-lunch['diff']
            if all(a['now']['orders']>=b['now']['orders'] and a['base']['orders']>=b['base']['orders']
                   for a,b in zip(r['parts'],lunch['parts'])):
                early='午间单量和上周一样' if not lunch['diff'] else '到午间比上周'+change(lunch['diff'])
                late='午间以后和上周打平' if not after else '午间以后比上周同期'+change(after)
                reasons.append(early+'，'+late)
        if not reasons:
            reasons.append('现在只能看出哪个平台的订单变了，具体原因要等全天报表')
    else:
        facts=[x for x in [funnel(p),customer_story(p)] if x]
        if facts:
            reasons.append(p['platform']+'这边，'+'。'.join(facts))
        else:
            reasons.append('还没有足够的进店和下单数据来判断原因')
        for part in (p,q):
            note=extra(part)
            if note:
                detail.append(part['platform']+'这边，'+note+'。')
    if not quick and diff and p['driver']:
        label={'曝光':'看到店铺的次数','进店率':'进店的比例','下单率':'进店后下单的比例'}[p['driver']]
        short=p['platform']+change(p['diff'])+'，'+label+('上升' if p['diff']>0 else '下降')
    return dict(short=short,result=result+'。'+platforms({x['platform']:x['diff'] for x in (p,q)})+'。',why='。'.join(reasons)+'。',
                detail=''.join(detail),next=advice(r,p,profit,quick))


def narrate(report,lunch=None):
    earlier={s['store']:s for s in lunch['stores']} if lunch and lunch['day']==report['day'] and lunch['base']==report['base'] else {}
    report['headline']=headline(report)
    for r in report['stores']:
        r['story']=describe(r,report['period']!='全天',earlier.get(r['store']))
    return report
