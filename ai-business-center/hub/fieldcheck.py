"""Local evidence only. Never return source text, customer data or order identifiers."""
from collections import Counter
from statistics import median
import re

import evidence
import insights as ix


def minutes(value):
    h,m=map(int,value.split(':'))
    if not (0<=h<24 and 0<=m<60):
        raise ValueError()
    return h*60+m


def sample(doc,name,day,start,end):
    if ix.key(doc)!=(name,'美团',day) or doc['captured_at'][:10]!=day or minutes(doc['captured_at'][11:16])<end:
        raise ValueError()
    blocks=[t for p in doc['pages'] for t in re.split(r'(?m)^#',p['text'])[1:]]
    orders=evidence.parse_record(doc,{},normalize_name=lambda n,_:n.strip())
    if not __debug__ or len(orders)!=len(blocks) or len({r['id'] for r in orders if r['id']})!=doc['total'] or len(orders)!=doc['total']:
        raise ValueError()
    rows=[]
    for r,t in zip(orders,blocks):
        if r['number']!=int(t.splitlines()[0]) or r['order_time'][:5]!=day[5:]:
            raise ValueError()
        ts=minutes(r['order_time'][6:11])
        if r['canceled'] or not start<=ts<end:
            continue
        names={i['name'] for i in r['items'] if '饭' in i['name'] and re.fullmatch(r'[一-龥A-Za-z ·（）()]{2,32}',i['name'])}
        sent=re.search(r'(\d\d:\d\d) 已送达',t)
        elapsed=minutes(sent[1])-ts if sent else None
        price=None
        if len(r['items'])==1 and r['items'][0]['quantity']==1:
            match=re.search(r'￥(\d+(?:\.\d+)?)\n顾客商品实付',t)
            if match:
                price=float(match[1])
        rows.append((names,'门店新客' in t.splitlines(),price,elapsed))
    return rows


def compare(left,right):
    count=lambda rows:Counter(k for names,*_ in rows for k in names)
    a,b=count(left),count(right)
    common=a.keys() & b.keys()
    if not common or min(len(left),len(right))<5:
        return []
    k=max(sorted(common),key=lambda name:min(a[name],b[name]))
    if min(a[k],b[k])<3:
        return []
    lines=[f'含「{k}」的订单从 {a[k]} 笔变为 {b[k]} 笔。']
    gap=len(left)-len(right)
    def rest(rows):
        return sum(not new and k not in names for names,new,*_ in rows)
    lost=rest(left)-rest(right)
    if gap>=3 and lost>0 and lost>=gap*.5:
        lines.append(f'未标新客且未点这款饭的订单少了 {lost} 笔。未标新客不能直接认作老客。')
    prices=[[v for names,_,v,_ in rows if names=={k} and v is not None] for rows in (left,right)]
    if min(map(len,prices))>=3:
        lines.append(f'单点一份的商品实付中位数 {median(prices[0]):.2f} → {median(prices[1]):.2f} 元（各期 {len(prices[0])}、{len(prices[1])} 笔，不含配送费）。')
    times=[[v for *_,v in rows if v is not None and 0<v<=180] for rows in (left,right)]
    if all(len(t)>=max(5,len(rows)*.8) for t,rows in zip(times,(left,right))):
        lines.append(f'从下单到送达的中位数 {median(times[0]):g} → {median(times[1]):g} 分钟。')
    return lines


def facts(root,name,day,old,cut):
    path=root/'outputs/intraday_checks'/day
    lines=[]
    try:
        menu=ix.load(path/('menu-'+name+'店.json'))
        total,active,off,sold=menu['counts']
        if (menu['store']==name+'店' and menu['platform']=='美团' and menu['at'][:10]==day
                and all(type(v)==int and v>=0 for v in menu['counts']) and total and total==active+off+sold):
            lines.append(f"美团 {menu['at'][11:16]} 在售 {active}/{total}，下架 {off}，售罄 {sold}。仅代表查看时点。")
    except (ValueError,TypeError,KeyError):
        pass
    file='mt-'+name+'店.json'
    before=ix.load(root/'outputs/order_margin/snapshots'/old/file)
    current=ix.load(root/'outputs/order_margin/snapshots'/day/file) or ix.load(path/file)
    for start,end,period in [(660,750,'11:00–12:30'),(1020,1200,'17:00–20:00')]:
        if cut<end:
            continue
        try:
            left,right=[sample(doc,name,d,start,end) for doc,d in [(before,old),(current,day)]]
            if len(left)-len(right)>=3:
                lines.extend([f'美团 {period} 有效订单少 {len(left)-len(right)} 笔。']+compare(left,right))
        except (ValueError,KeyError,IndexError,AssertionError,TypeError,ArithmeticError,AttributeError):
            continue
    return lines
