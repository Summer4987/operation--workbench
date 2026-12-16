"""Read-only skill adapters. Raw orders, free text and identities never enter the hub."""
import csv
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import median

import activity_audit
import insights as ix

PROJECT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(PROJECT/'scripts'))
from analyze_order_margin_snapshots import parse_record
from order_margin_dishes import main_dish

TOPICS={'缺货':('缺货','售罄','卖完','没有了'),'配送':('配送','骑手','迟到','超时','催单'),
        '商品':('少送','漏送','错餐','漏发','异物','难吃','变质'),'价格':('涨价','满减','优惠券','起送','运费')}
def topics(text):
    return [k for k,terms in TOPICS.items() if any(v in text for v in terms)]

def labels(counts):
    return '、'.join(f'{k} {n}' for k,n in counts.most_common()) or '未匹配到预设关键词'

def orders(root,s,p,d):
    name=('mt-' if p=='美团' else 'ele-')+s+'店.json'
    doc=ix.load(root/'outputs/order_margin/snapshots'/d/name)
    if ix.key(doc)!=(s,p,d) or not doc.get('total') or not __debug__:
        return
    parsed=parse_record(doc,{},normalize_name=lambda n,_:n.strip())
    good=[x for x in parsed if not x['canceled']]
    dishes=Counter()
    prices={}
    for x in good:
        for i in x['items']:
            dish=main_dish(i['name'])
            if dish and len(dish)<=40 and not re.search(r'\d{6}|http|[@<>]',dish) and i['quantity']>0:
                dishes[dish]+=i['quantity']
                prices.setdefault(dish,[]).append(float(Decimal(i['line_amount'])/i['quantity']))
    values=[float(x['income']) for x in good]
    return dict(middle=median(values) if values else None,maxIncome=max(values,default=None),
                tail=sum(max(0,v-60) for v in values)/len(values) if values else None,
                n=len(good),total=len(parsed),refund=sum(x['refunded'] for x in parsed),
                cancel=len(parsed)-len(good),dishes=dishes,prices={k:median(v) for k,v in prices.items()},
                income=round(float(sum(Decimal(x['income']) for x in good)),2),at=doc['captured_at'][:16])

def reviews(root,s,p,d):
    out=Counter()
    negative=unanswered=total=0
    prefix='direct_' if s in ('银泰城','万象城','保利中心','金融城','朝阳门') else ''
    paths=[root/'business-report-dashboard/data'/(q+'unified_reviews.csv') for q in (prefix,'' if prefix else 'direct_')]
    seen=set()
    for path in paths:
        if not path.exists():
            continue
        with path.open(encoding='utf-8-sig') as stream:
            for r in csv.DictReader(stream):
                if ix.key(r)!=(s,p,d) or ix.number(r.get('rating')) is None:
                    continue
                if r.get('review_id') and r['review_id'] in seen:
                    continue
                seen.add(r.get('review_id'))
                total+=1
                if r.get('negative','').lower() in ('true','1'):
                    negative+=1
                    unanswered+=r.get('replied','').lower() in ('false','0')
                    out.update(topics(r.get('content','')))
    if total:
        return f'样本 {total} 条，差评 {negative} 条，明确未回复 {unanswered} 条。'+labels(out)

def chats(root,s,p,d):
    doc=ix.load(root/'outputs/customer_messages'/d/'snapshot.json')
    row=doc.get('scopes',{}).get(s+'店|'+p,{})
    if doc.get('target_date')!=d or ix.key(row)!=(s,p,d) or row.get('status')!='ready' or not row.get('list_complete'):
        return
    count=waiting=skip=0
    mentions=Counter()
    for session in row['sessions']:
        if not session.get('history_complete') or '群聊' in str(session.get('label','')) or session.get('is_group'):
            skip+=1
            continue
        pending=False
        for m in session['messages']:
            if not m.get('on_target_date'):
                continue
            if m.get('role')=='customer':
                pending=True
                count+=1
                mentions.update(topics(str(m.get('content',''))))
            elif m.get('role')=='merchant':
                pending=False
        waiting+=pending
    if skip and skip==len(row['sessions']):
        return
    return f'顾客消息 {count} 条，日末最后一条为顾客发言的会话 {waiting} 个，排除 {skip} 个。'+labels(mentions)+'。不据此认定漏回'

def num(x):
    return '缺' if x is None else f'{x:g}'

def compare(a,b):
    items=set(a['dishes'])&set(b['dishes'])
    if not items:
        return None,None
    dish=min(sorted(items),key=lambda x:a['dishes'][x]-b['dishes'][x])
    price=[k for k in sorted(items) if abs(a['prices'][k]-b['prices'][k])>=.01]
    changed=f'{len(price)} 款商品行单价中位数有变化'
    if price:
        k=price[0]
        changed+=f"，{k} {b['prices'][k]:.2f} → {a['prices'][k]:.2f} 元"
    return (f"同平台可比 {len(items)} 款，{'减少最多' if a['dishes'][dish]<b['dishes'][dish] else '均未下降，变化最小'}「{dish}」{b['dishes'][dish]} → {a['dishes'][dish]} 份。未出现的商品不计零",
            changed+'。规格和优惠可能不同，不等于改价')

def menu(doc):
    if not doc or doc.get('complete') is not True or not doc.get('items'):
        return
    rows=doc['items']
    names=[x['name'] for x in rows]
    if len(set(names))!=len(names):
        return '菜单有重名项，需核实规格',False
    failures=[]
    for x in rows:
        if x.get('exempt') is True:
            continue
        if x.get('available') is not True or x.get('picture') is not True or not x.get('category') or not x.get('variants') or not (ix.number(x.get('price')) or 0)>0:
            failures.append(x['name'])
    missing=set(doc['required'])-set(names)
    return f'已查 {len(rows)} 项，缺必选 {len(missing)}，可售、图片、分类、价格或规格异常 {len(failures)}。'+'、'.join(sorted(missing|set(failures))[:5]),not (missing or failures)

def investigate(root,s,p,d,rows,inputs):
    past=ix.shift(d,-7)
    a,b=[rows.get((s,p,t),{}) for t in (d,past)]
    out=[]
    def add(skill,role,title,source,value,valid=True,depends=()):
        out.append(dict(skill=skill,role=role,title=title,source=source,detail=value or '缺少可核实的材料',
                        status='通过' if value and valid else '需核实' if value else '缺材料',depends=list(depends)))
    def safe(fn,*args):
        try:
            return fn(*args)
        except (ValueError,KeyError,AssertionError,IndexError,TypeError,OSError,ArithmeticError,AttributeError):
            return None
    def pair(k):
        return num(b.get(k))+' → '+num(a.get(k))
    complete=all(r.get(k)!=None for r in (a,b) for k in ('orders','income'))
    add('store-diagnosis','运营经理','订单与收入','经营日报','订单 '+pair('orders')+'，收入 '+pair('income')+' 元',complete)
    funnel=all(r.get(k)!=None for r in (a,b) for k in ('impressions','visit_conversion','order_conversion'))
    if funnel:
        drops=[(a[k]/b[k]-1,label) for k,label in [('impressions','曝光'),('visit_conversion','进店率'),('order_conversion','下单率')] if b[k]>0 and a[k]<b[k]]
        clue='相对减少最多的是'+min(drops)[1] if drops else '没有可比环节下降'
        text=f"曝光 {pair('impressions')}，进店率 {b['visit_conversion']:.1%} → {a['visit_conversion']:.1%}，下单率 {b['order_conversion']:.1%} → {a['order_conversion']:.1%}。{clue}"
    else:
        text=None
    add('store-compare','运营经理','转化环节','经营日报',text,depends=['store-diagnosis'])
    add('promo-roi','推广经理','流量与消耗','推广日报','花费 '+pair('spend')+' 元，推广进店 '+pair('promo_visits')+'，估算投入产出比 '+pair('roi'),
        all(r.get(k)!=None for r in (a,b) for k in ('spend','promo_visits','roi')))
    add('bad-reviews','运营经理','差评主题','评价样本',safe(reviews,root,s,p,d))
    add('chat-quality','运营经理','客服线索','门店单聊',safe(chats,root,s,p,d))
    n,o=[safe(orders,root,s,p,t) for t in (d,past)]
    report=ix.load(root/'outputs/order_margin/days'/(d+'.json'))
    match=[r for r in report.get('rows',[]) if ix.key(r)==(s,p,d) and r.get('status')=='ok']
    row=match[0] if len(match)==1 and report.get('status')=='complete' and report.get('date')==d else {}
    ok=n and n['n']==ix.number(row.get('order_count')) and n['income']==ix.number(row.get('income'))
    add('order-lines','财务助手','订单核验','订单快照',n and f"{n['at']} 共 {n['total']} 单，有效 {n['n']} 单，预计收入 {n['income']:.2f} 元。"+('与毛利明细一致' if ok else '与毛利明细未对齐'),ok)
    add('refund-audit','财务助手','取消与退款','订单快照',n and f"含退款或取消标记 {n['refund']} 单，其中剔除 {n['cancel']} 单",depends=['order-lines'])
    dishes,prices=compare(n,o) if n and o else (None,None)
    add('dish-sales','产品经理','单平台主餐','商品行',dishes,depends=['order-lines'])
    add('ticket-change','产品经理','成交价格变化','商品行',prices,depends=['order-lines'])
    records=inputs.get(s+'|'+p+'|'+d,{})
    result=safe(menu,records.get('menu'))
    add('menu-audit','产品经理','菜单与库存','完整菜单快照',result and result[0],result and result[1])
    for key,title,skill,fields in [('terms','配送与起送','basket-price',['minimum','delivery']),('campaign','活动叠加','promo-stack',['threshold','discount','merchant'])]:
        current=records.get(key,{})
        old=inputs.get(s+'|'+p+'|'+past,{}).get(key,{})
        names=dict(minimum='起送',delivery='配送费',threshold='活动门槛',discount='优惠',merchant='商家承担')
        manual='，'.join(names[f]+' '+num(old.get(f))+' → '+num(current.get(f))+' 元' for f in fields) if current and old and current['scene']==old['scene'] else None
        if skill=='promo-stack':
            auto=safe(activity_audit.summarize,root,s,p,d)
            if manual and auto:
                add(skill,'运营经理',title,'同场景核验记录、活动巡检快照',manual+'。'+auto)
            elif auto:
                add(skill,'运营经理',title,'活动巡检快照',auto)
            else:
                add(skill,'运营经理',title,'同场景核验记录',manual)
        else:
            add(skill,'运营经理',title,'同场景核验记录',manual)
    cross=ok and complete and n['n']==a['orders'] and n['income']==a['income']
    add('fleet-audit','技术值守','日报与订单口径','日报、订单快照',n and complete and f"日报减有效明细 {a['orders']-n['n']:+g} 单、{a['income']-n['income']:+.2f} 元。核对截止时间和预订单，不推断漏单",cross,['order-lines','store-diagnosis'])
    return out
