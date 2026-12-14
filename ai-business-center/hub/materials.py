"""Validated owner-supplied evidence, never a payment, posting or platform write."""
import json
import re
from datetime import date
from decimal import Decimal

import center
import evidence
import insights as ix

EXPENSES=['房租物业','人工','水电燃气','包装','额外损耗','其他']
TEMPLATES={
 '菜单':dict(complete=True,required=['示例饭'],items=[dict(name='示例饭',price=22,picture=True,available=True,category='主餐',variants=['标准'])]),
 '起送配送':dict(scene='同一地址同一餐段',minimum=20,delivery=3),
 '活动':dict(scene='同券同餐段',threshold=30,discount=5,merchant=3),
 '门店日摊费用':dict({k:0 for k in EXPENSES},已排除重复扣款=True),
 '结算批次':dict(batch='示例批次',gross=100,subsidy=10,commission=5,delivery=5,refund=10,adjustment=0,received=90),
 '新品计划':dict(name='示例饭',price=22,cost=9,category='主餐',variants=['标准'],picture=True)
}
KEYS=dict(zip(TEMPLATES,['menu','terms','campaign','expenses','settlement','launch']))

def validate(kind,v,h):
    ok=h.require
    ok(type(v)==dict and set(v)==set(TEMPLATES[kind]),'请按示例核对字段')
    def money(m,signed=False):
        ok(type(m) in (int,float) and (-1e7 if signed else 0)<=m<=1e7 and round(m,2)==m,'金额须为有限数字，最多两位小数')
    def short(x):
        ok(isinstance(x,str) and 0<len(x.strip())<=56 and not re.search(r'[@<>]|https?://|\d{7}',x),'仅填简短脱敏名称，勿填顾客、账号和订单信息')
    if kind in ('菜单','新品计划'):
        if kind=='菜单':
            ok(v['complete'] is True and type(v['items'])==list and type(v['required'])==list and 0<len(v['items'])<=500,'请提供完整菜单及应上商品清单')
            for name in v['required']:
                short(name)
        for item in (v['items'] if kind=='菜单' else [v]):
            ok(type(item)==dict and (kind!='菜单' or set(item)==set(TEMPLATES['菜单']['items'][0])),'请核对菜单字段')
            for k in ('name','category'):
                short(item[k])
            money(item['price'])
            ok(item['price']>0 and type(item['picture'])==bool and type(item.get('available',True))==bool and type(item['variants'])==list,'请核对价格、图片、可售状态和规格')
            for n in item['variants']:
                short(n)
        if kind=='新品计划':
            money(v['cost'])
    else:
        for k,m in v.items():
            if k in ('scene','batch'):
                short(m)
            elif k=='已排除重复扣款':
                ok(m is True,'须排除已计入订单成本、平台扣款、推广和已知损耗的重复费用')
            else:
                money(m,k=='adjustment')
        if kind=='活动':
            ok(v['discount']>=v['merchant'],'商家承担不可超过优惠总额')

def submit(db,h,b):
    s,p,d,kind=[h.field(b,k,24) for k in ('scope','platform','day','kind')]
    h.require(s in ix.STORES and p in ix.PLATFORMS and kind in KEYS,'门店、平台或材料类型有误')
    h.require(date.fromisoformat(d).isoformat()==d and ix.shift(h.now()[:10],-120)<=d<=h.now()[:10],'需要最近 120 天的实际日期')
    try:
        v=json.loads(h.field(b,'data',110000))
    except ValueError:
        raise ValueError('请按示例粘贴完整数据')
    validate(kind,v,h)
    h.require(v!=TEMPLATES[kind] or kind=='门店日摊费用','请勿提交示例数据')
    key=s+'|'+('全店' if kind=='门店日摊费用' else p)+'|'+d
    data=center.read(db,'materials',{})
    group=data.setdefault(key,{})
    name=KEYS[kind]
    if name=='settlement':
        name+='-'+v['batch']
        h.require(not any(k.startswith(s+'|'+p+'|') and k!=key and name in old for k,old in data.items()),'该批次已在其他日期登记')
    h.require(b.get('version')==center.read(db,'materials-version',0),'材料已更新，请刷新')
    h.require(group.get(name)!=v,'已经记录')
    if name in group:
        h.require(b.get('replace')=='更正并留存旧版','已有材料，请先核对日期，确认更正')
    history=center.read(db,'materials-history',[])
    history.append(dict(at=h.now(),key=key,name=name,previous=group.get(name)))
    group[name]=v
    center.write(db,'materials-history',history)
    center.write(db,'materials',data)
    center.write(db,'materials-version',len(history))
    center.write(db,'director-dirty',True)
    return dict(version=len(history))

def ledger(root,d):
    path=root/'data/finance-inbox/manual-matches/finance_ledger.jsonl'
    if not path.exists():
        return '未接到已确认的本地门店账本'
    seen=set()
    total=Decimal(0)
    try:
        with path.open() as stream:
            for line in stream:
                if not line.strip():
                    continue
                row=json.loads(line)
                if row['transaction_date']!=d or row['ledger_side']!='store' or row['direction']!='expense' or not row.get('confirmed_at'):
                    continue
                if row['ledger_id'] in seen or row['currency']!='CNY':
                    return '门店账本重复或币种未核实，暂停合计'
                seen.add(row['ledger_id'])
                amount=Decimal(str(row['amount']))
                if not amount.is_finite() or amount<0:
                    return '账本金额待核实'
                total+=amount
    except (KeyError,ValueError,OSError,TypeError,ArithmeticError):
        return '门店账本待核实'
    return f'账本当日确认支出 {len(seen)} 笔、{total:.2f} 元。付款日与分摊日分开，未重复扣除'

def compute(root,day,rows,data):
    doc=ix.load(root/'outputs/order_margin/days'/(day+'.json'))
    raw=doc.get('rows',[]) if doc.get('status')=='complete' and doc.get('date')==day else []
    checks=[]
    results=[]
    for s in ix.STORES:
        pieces=[]
        for p in ix.PLATFORMS:
            key=s,p,day
            r=rows.get(key,{})
            found=[x for x in raw if ix.key(x)==key]
            m=found[0] if len(found)==1 and found[0].get('status')=='ok' else {}
            vals=[ix.number(x) for x in (r.get('orders'),r.get('income'),m.get('order_count'),m.get('income'),
                                        m.get('profit'),m.get('cost'),m.get('known_waste'),r.get('spend'))]
            n,i,q,j,profit,cost,waste,spend=vals
            reason='缺少或重复' if None in vals[:4] else '单量不同' if n!=q else '收入不同' if i!=j else '一致'
            if reason=='一致' and None not in vals and abs(j-cost-profit)<.005:
                pieces.append(profit-waste-spend)
            checks.append(dict(store=s,platform=p,result=reason,count=q,orders=n,revenue=j,income=i,
                               preorders=m.get('preorders'),cutoff=str(m.get('captured_at',''))[11:16],spend=spend,profit=profit))
        expense=data.get(s+'|全店|'+day,{}).get('expenses')
        value=round(sum(pieces)-sum(expense[k] for k in EXPENSES),2) if len(pieces)==2 and expense else None
        results.append(dict(store=s,coverage=len(pieces),expense=expense,estimate=value))
    settlements=[]
    products=[]
    for key,group in data.items():
        s,p,d=key.split('|')
        for k,v in group.items():
            if k.startswith('settlement-'):
                due=round(v['gross']+v['subsidy']-v['commission']-v['delivery']-v['refund']+v['adjustment'],2)
                settlements.append(dict(store=s,platform=p,day=d,batch=v['batch'],due=due,actual=v['received'],gap=round(due-v['received'],2)))
        if 'menu' in group:
            products.append(dict(store=s,platform=p,day=d,label='菜单',result=evidence.menu(group['menu'])[0]))
        if 'launch' in group:
            v=group['launch']
            passed=v['picture'] and v['variants'] and v['price']>v['cost']
            menus=[(a,x['menu']) for a,x in data.items() if a.startswith(s+'|'+p+'|') and a>=key and 'menu' in x]
            actual=max(menus,key=lambda x:x[0])[1] if menus else {}
            matches=[i for i in actual.get('items',[]) if i['name']==v['name']]
            ok=len(matches)==1 and matches[0]['available'] and all(matches[0][k]==v[k] for k in ('price','category','picture','variants'))
            state='计划资料未通过' if not passed else '与可售菜单一致' if ok else '等待菜单核验' if not menus else '缺商品或菜单不符'
            products.append(dict(store=s,platform=p,day=d,label=v['name'],result=f"标价减食材成本 {v['price']-v['cost']:.2f} 元。{state}，未自动发布"))
    return dict(day=day,ledger=ledger(root,day),checks=checks,results=results,settlements=settlements,products=products)
