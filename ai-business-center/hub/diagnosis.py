"""Store-level findings, with a separate audit trail. No customer or order IDs leave this module."""
import re
from collections import Counter
from statistics import median

import insights as ix
import evidence

DETAIL='\n\n【分岗核查依据】\n'
GROUPS=('new','old')
NAMES=('新客','老客')


def visitors(n,r):
    # Only invert a four-decimal rate if exactly one integer agrees at that precision.
    if not n or n<0 or not float(n).is_integer() or not r or not 0<r<=1:
        return None
    v=round(n/r)
    if v<=0 or abs(n/v-r)>=.00005:
        return None
    if any(abs(n/i-r)<=.00005 for i in (v-1,v+1) if i>0):
        return None
    return v


def funnel(row):
    counts=[row.get(g+'_customer_orders') for g in GROUPS]
    visits=[visitors(n,row.get(g+'_customer_order_conversion')) for g,n in zip(GROUPS,counts)]
    if not all(visits) or not row.get('order_conversion'):
        return
    if abs(sum(counts)/sum(visits)-row['order_conversion'])>=.00005:
        return
    if row.get('impressions') and row.get('visit_conversion'):
        if abs(sum(visits)/row['impressions']-row['visit_conversion'])>=.00005:
            return
    return visits,[n/v for n,v in zip(counts,visits)]


def conversion(a,b):
    pairs=[[x.get(g+'_customer_order_conversion') for x in (a,b)] for g in GROUPS]
    if any(n is None or not 0<=n<=1 for pair in pairs for n in pair):
        return None
    deltas=[round((y-x)*100,2) for x,y in pairs]
    notes=[f'{name}下单率 {x:.2%} → {y:.2%}（{delta:+.2f} 个百分点）' for name,(x,y),delta in zip(NAMES,pairs,deltas)]
    left,right=funnel(a),funnel(b)
    effects=None
    if left and right:
        (v,r),(w,s)=left,right
        # Symmetric split so rate changes and changing traffic mix add to the total.
        effects=[(s[i]-r[i])*(v[i]/sum(v)+w[i]/sum(w))*50 for i in range(2)]
        effects.append((w[0]/sum(w)-v[0]/sum(v))*(r[0]+s[0]-r[1]-s[1])*50)
        notes.append(f'由下单人数及下单率反推进店人数，新客约 {v[0]} → {w[0]} 人，老客约 {v[1]} → {w[1]} 人。合计与整体下单率核对一致。')
        notes.append('按两期平均进店占比拆分，'+ '，'.join(f'{k} {n:+.2f}' for k,n in zip(('新客转化','老客转化','客群占比变化'),effects))+' 个百分点。')
    overall=[x.get('order_conversion') for x in (a,b)]
    down=None not in overall and overall[1]<overall[0]
    direction=-1 if down or None in overall and min(deltas)<0 else 1
    scores=effects or deltas
    winner=max(range(len(scores)),key=lambda i:direction*scores[i])
    lead='新老客下单率变化相同' if deltas[0]==deltas[1] else NAMES[min(range(2),key=lambda i:-direction*deltas[i])]+'下单率变化更大'
    if effects and abs(sum(effects))>=.005:
        driver=('新客下单率','老客下单率','进店客群占比变化')[winner]
        lead=f"整体下单率{'下降' if down else '上升'}主要受{driver}影响"
        share=effects[winner]/sum(effects)
        if 0<share<=1:
            lead+=f'，约占总{"降幅" if down else "增幅"}的 {share:.0%}'
    elif min(deltas)<0:
        lead='两类顾客降幅相同' if deltas[0]==deltas[1] else NAMES[deltas.index(min(deltas))]+'下单率降幅更大'
    def change(d):
        return '持平' if d==0 else ('下降' if d<0 else '上升')+f'{abs(d):.2f} 个百分点'
    traffic=''
    text=lead+'。新客'+change(deltas[0])+'，老客'+change(deltas[1])+'。'
    if effects and winner<2:
        n,m=[x[GROUPS[winner]+'_customer_orders'] for x in (a,b)]
        if w[winner]>v[winner] and m<n:
            traffic=f'{NAMES[winner]}进店的人更多了，下单的人反而少了。'
    return dict(text=text,brief=lead+'。'+traffic,details=notes,group=winner if effects and winner<2 and down else None,
                rates=pairs,effects=effects)


def trade(root,store,day,group):
    doc=ix.load(root/'outputs/order_margin/snapshots'/day/('mt-'+store+'店.json'))
    if ix.key(doc)!=(store,'美团',day) or not doc.get('total') or not __debug__:
        return
    blocks=[t for p in doc['pages'] for t in re.split(r'(?m)^#',p['text'])[1:]]
    parsed=evidence.parse_record(doc,{},normalize_name=lambda n,_:n.strip())
    if len(parsed)!=len(blocks) or len(parsed)!=int(doc['total']):
        return
    by_dish=Counter()
    periods=Counter()
    prices={}
    evening=Counter()
    sample=marked=0
    for t,order in zip(blocks,parsed):
        if int(t.splitlines()[0])!=order['number'] or order['order_time'][:5]!=day[5:]:
            return
        if order['canceled']:
            continue
        new='门店新客' in t.splitlines()
        marked+=int(new)
        if group is not None and new!=(group==0):
            continue
        sample+=1
        hour=int(order['order_time'][6:8])
        periods['14 点前' if hour<14 else '17 点后' if hour>=17 else '14 至 17 点']+=1
        names=set()
        for item in order['items']:
            name=evidence.main_dish(item['name'])
            if not name or not re.fullmatch(r'[\u4e00-\u9fffA-Za-z0-9 ·&（）()]{2,36}',name) or re.search(r'\d{5}',name):
                continue
            names.add(name)
            if len(order['items'])==1 and item['quantity']==1:
                price=re.search(r'￥(\d+(?:\.\d+)?)\n顾客商品实付',t)
                if price:
                    prices.setdefault(name,[]).append(float(price[1]))
        by_dish.update(names)
        if hour>=17:
            evening.update(names)
    return dict(evening=evening,dishes=by_dish,periods=periods,prices=prices,n=sample,marked=marked,at=doc['captured_at'][11:16])


def product(root,store,p,days,group,rows):
    if p!='美团':
        group=None
    if group is not None:
        a,b=[trade(root,store,d,group) for d in days]
        if not a or not b or a['at'][:2]!=b['at'][:2] or any(
                x['marked']!=r.get('new_customer_orders') or x['n']!=r.get(GROUPS[group]+'_customer_orders')
                for x,r in zip((a,b),rows)):
            group=None
    if group is None:
        a,b=[evidence.orders(root,store,p,d) for d in days]
        if not a or not b or a['at'][11:13]!=b['at'][11:13]:
            return
    common=a['dishes'].keys() & b['dishes'].keys()
    if not common:
        return
    def diff(k):
        return b['dishes'][k]-a['dishes'][k]
    decline=rows[1]['orders']<rows[0]['orders']
    key=sorted(common,key=lambda k:(diff(k) if decline else -diff(k),k))[0]
    if (decline and diff(key)>=0) or (not decline and diff(key)<=0):
        return
    unit='份' if group is None else '笔'
    label='全店该平台' if group is None else ('标有门店新客' if group==0 else '未标新客')
    note=f'在{label}的订单记录里，「{key}」从 {a["dishes"][key]} {unit}变为 {b["dishes"][key]} {unit}。'
    detail=[]
    dinner=False
    if group is not None:
        detail.append(f'按包含该菜的有效订单计数，剔除取消单。{label}样本分别为 {a["n"]}、{b["n"]} 笔，采集于 {a["at"]}、{b["at"]}。订单标签不等同去重顾客。')
        prices=[x['prices'].get(key,[]) for x in (a,b)]
        if min(map(len,prices))>=5:
            old,new=map(median,prices)
            detail.append(f'仅购买一份该菜的商品实付中位数 {old:.2f} → {new:.2f} 元，样本 {len(prices[0])}、{len(prices[1])} 笔。')
        if a['evening'][key]-b['evening'][key]>=max(3,-diff(key)/2):
            dinner=True
            note+=f"其中 17 点以后从 {a['evening'][key]} 笔降至 {b['evening'][key]} 笔。"
        for k in ('14 点前','14 至 17 点','17 点后'):
            detail.append(f'{label}全部有效订单，{k} {a["periods"][k]} → {b["periods"][k]} 笔。')
    other=next(x for x in ix.PLATFORMS if x!=p)
    contrast=''
    counterpart=[evidence.orders(root,store,other,d) for d in days]
    if all(x and key in x['dishes'] for x in counterpart) and counterpart[0]['at'][11:13]==counterpart[1]['at'][11:13]:
        delta=counterpart[1]['dishes'][key]-counterpart[0]['dishes'][key]
        if delta*diff(key)<0:
            contrast=f'{other}同款却卖得更多，先查{p}这一侧的变化。' if decline else ''
            note+=f'{other}同款全店销量反向变化（{delta:+g} 份），两边表现不一致。'
    return dict(note=note,detail=detail,dish=key,delta=diff(key),dinner=dinner,contrast=contrast,group=group)


def marketing(a,b):
    v,w=a.get('promo_visits'),b.get('promo_visits')
    x,y=a.get('spend'),b.get('spend')
    if None in (v,w,x,y) or min(v,w,x,y)<=0:
        return
    unit=(y/w)/(x/v)-1
    proof=f'推广进店 {v:g} → {w:g}，平均每次推广进店花费 {x/v:.2f} → {y/w:.2f} 元。不能据此认定某一客群来自推广。'
    if w>=v and b['orders']<a['orders']:
        lead='推广进店没有减少，先查进店后的成交。'
        if unit>.05:
            lead=f'每次推广进店贵了 {unit:.0%}，推广进店没少，这个平台的订单却减少。先查成交，再考虑加投。'
    elif w<v and b['orders']<a['orders']:
        lead='推广进店也在减少，需分别核对投放覆盖和进店后的成交。'
    else:
        lead='每次推广进店的成本'+('上升' if unit>.05 else '下降' if unit<-.05 else '基本稳定')+'。'
    return lead,proof


def channel(root,rows,s,p,d):
    days=(ix.shift(d,-7),d)
    a,b=[rows.get((s,p,x),{}) for x in days]
    if any(row.get(k) is None for row in (a,b) for k in ('orders','income')):
        return
    delta=b['orders']-a['orders']
    revenue=b['income']-a['income']
    ops=conversion(a,b)
    group=ops['group'] if ops else None
    ad=marketing(a,b)
    try:
        sku=product(root,s,p,days,group,(a,b))
    except (AssertionError,KeyError,IndexError,ValueError,TypeError,OSError,ArithmeticError,AttributeError):
        sku=None
    proof=[f'{p}　{days[0]} 与 {d}',f"运营经理　订单变化 {delta:+g} 单，收入变化 {revenue:+.2f} 元。"]
    if ops:
        proof.extend(ops['details'])
    if ad:
        proof.append('推广经理　'+ad[0]+ad[1])
    if sku:
        proof+=['产品经理　'+sku['note']]+sku['detail']
    else:
        proof.append('产品经理　未取得同平台两天可对照的主餐变化，不用双平台销量代替。')
    if min(a['orders'],b['orders'])>0:
        unit=b['income']/b['orders']-a['income']/a['orders']
        proof.append(f'收入拆解　单均收入变化 {unit:+.2f} 元，按上周客单折算，单量影响 {delta*a["income"]/a["orders"]:+.2f} 元。')
    gap=[]
    for day,row in zip(days,(a,b)):
        try:
            match=evidence.orders(root,s,p,day)
        except (AssertionError,KeyError,IndexError,ValueError,TypeError,OSError,ArithmeticError,AttributeError):
            match=None
        if match and match['n']!=row['orders']:
            gap.append(f"{day} 订单快照 {match['n']} 笔、日报 {row['orders']:g} 单")
    if gap:
        proof.append('数据核对　'+'；'.join(gap)+'。商品用于定位线索，不把少卖份数直接算成流失单量。')
    metrics={k:[a.get(k),b.get(k)] for k in ('orders','income','impressions','visit_conversion','order_conversion',
            'new_customer_order_conversion','old_customer_order_conversion','promo_visits','spend','profit')}
    metrics['dish_change']=sku['delta'] if sku else None
    metrics['contribution_pp']=ops['effects'] if ops else None
    return dict(delta=delta,revenue=revenue,ops=ops,ad=ad,sku=sku,proof=proof,metrics=metrics)


def build(root,rows,t,d,review=None):
    s=t['scope']
    text=t.get('feedback','')
    requested=[p for p,pat in zip(ix.PLATFORMS,('美团','淘宝|闪购|饿了么')) if re.search(pat,text)]
    p=requested[0] if len(requested)==1 else t['title'].split(' · ')[0]
    other=next(k for k in ix.PLATFORMS if k!=p)
    channels={k:channel(root,rows,s,k,d) for k in (p,other)}
    main,second=channels[p],channels[other]
    if not main:
        return None,f'{s}{p} 缺少 {d} 或 {ix.shift(d,-7)} 的经营日报，需补齐该平台日报。'
    customer=re.search('新客|老客|新顾客|老顾客|新老|回头客|新用户|老用户',text)
    if customer and not main['ops']:
        return None,f'{s}{p} 需要补齐 {d} 和 {ix.shift(d,-7)} 的新客、老客下单率，整体下单率不能代替。'
    if customer and re.search('进店率|进店转化|复购率|曝光率',text):
        return None,'这次问的是分客群的进店或复购表现，需按该指标单独核查，不能套用下单率。'
    context=f"{s} · {d[5:]} 对比 {ix.shift(d,-7)[5:]}"
    def finding(k):
        c=channels[k]
        vol,rev=c['delta'],c['revenue']
        if vol<0<rev:
            return k+'靠客单提高弥补了掉单，收入仍在增长。'
        if vol>0>rev:
            return k+'多卖了却少收了钱，客单下降抵消了单量增长。'
        return k+('订单增长' if vol>0 else '订单减少' if vol<0 else '订单持平')+'。'
    focus=p
    if customer:
        intro=p+main['ops']['brief']
    elif second and main['delta']*second['delta']<0:
        gain,focus=(p,other) if main['delta']>0 else (other,p)
        net=main['delta']+second['delta']
        intro=f'{gain}的增长'+('盖住了' if net>0 else '刚好抵消' if net==0 else '没能补回')+f'{focus}的下滑。'
        intro+=f'全店比上周同日{"多" if net>0 else "少"} {abs(net):g} 单。' if net else '全店单量持平。'
        if channels[focus]['revenue']>0:
            intro+=finding(focus)
    else:
        intro=finding(p)+(finding(other) if second else '')
    if not customer and len(requested)==1:
        focus=p
        intro=finding(p)
    if t.get('signal')=='orders' and not customer and not requested:
        periods=[[rows.get((s,p,ix.shift(d,-i-j)),{}).get('orders') for i in (2,1,0)] for j in (7,0)]
        if all(v is not None for r in periods for v in r):
            gaps=[x-y for x,y in zip(*periods)]
            if min(gaps)>0:
                intro=f'{p}连续三天低于上周同期。'+(f'三天少的 {sum(gaps):g} 单里，前两天占 {sum(gaps[:2]):g} 单，{d[5:]} 差距已经收窄。' if gaps[2]<min(gaps[:2]) else '')+intro
    c=channels[focus]
    parts=[intro]
    if not customer and c['ops']:
        parts.append(focus+c['ops']['brief'])
    elif not customer:
        a,b=c['metrics']['order_conversion']
        if None not in (a,b):
            parts.append(f'{focus}下单率变化 {(b-a)*100:+.2f} 个百分点。')
    group=c['ops']['group'] if c['ops'] else None
    sku=c['sku']
    dish='「'+sku['dish']+'」' if sku else '主推商品'
    if sku and sku['delta']<0:
        sample={0:'标为新客的订单',1:'未标新客的订单',None:'该平台的销量'}[sku['group']]
        parts.append(f'从{sample}看，降得最多的可比主餐是{dish}。'+
                     ('减少主要集中在 17 点以后。' if sku['dinner'] else '')+sku['contrast'])
    elif sku:
        parts.append(sku['note'])
    action=['从新客首页核对首屏位置和首单券后价。','核对老客常点入口能否直接复购、原有优惠能否使用。']
    next_step=action[group] if group is not None else '对照上周同日核查可售时段、商品位置和券后价。'
    if c['ad'] and c['delta']<0:
        v,w=c['metrics']['promo_visits']
        next_step+=('推广进店没少，暂不建议靠加投补单。' if w>=v else '推广进店也在减少，同步核对投放覆盖。')
    if re.search('推广|投放',text) and c['ad']:
        parts.insert(0,focus+c['ad'][0])
    proof=[context]
    for k,x in channels.items():
        proof+=x['proof'] if x else [k+'缺可比日报，未计入结论。']
    if review:
        proof.extend(review(c['metrics']))
    parts.append('优先查'+focus+'。'+next_step)
    return context+'\n\n'+'\n\n'.join(parts)+DETAIL+'\n'.join(proof),None


def ticket(root,s,p,days,a,b):
    """Separate basket value, payout and large-order effects without exporting orders."""
    proof=[]
    paid=all(x.get('customer_paid_orders')==x['orders'] and (x.get('customer_paid') or 0)>0 for x in (a,b))
    unit=[x['income']/x['orders'] for x in (a,b)]
    lead='每单收入减少，新增订单不足以弥补损失。' if b['orders']>a['orders'] and b['income']<a['income'] else '每单收入下降。'
    plan='先把单人餐、多人餐分开复核，再决定是否改套餐。'
    if paid:
        prices=[x['customer_paid']/x['orders'] for x in (a,b)]
        proof.append(f'顾客单均实付 {prices[0]:.2f} → {prices[1]:.2f} 元，商家单均收入 {unit[0]:.2f} → {unit[1]:.2f} 元。')
        if prices[0]-prices[1] >= (unit[0]-unit[1])*.5:
            lead+='顾客每单实付也明显降低，先从购买组合查起。'
            plan='对比单人餐与多人餐的销量占比，先测试主餐搭配加购，跟踪单均实收和下单率。'
        else:
            lead+='顾客实付的变化解释不了大部分落差，优先核对实付到商家收入之间的扣减。'
            plan='分开核对商家承担的优惠和平台扣费，再决定是否收窄叠券范围。'
    old,new=[x.get('old_customer_orders') for x in (a,b)]
    fresh=[x.get('new_customer_orders') for x in (a,b)]
    if None not in (old,new,*fresh) and new>old and fresh[1]<=fresh[0]:
        lead+='老客下单人数增加，新客没有增加。'
        plan='优先复核老客常点套餐和复购券，试配加购选项，观察老客单均实收和下单率。'
    if abs(b['income']-a['income'])<=.02*a['income'] and b['orders']>a['orders']:
        lead=lead.replace('每单收入减少，新增订单不足以弥补损失。','单量增加，收入却基本持平。')
    try:
        left,right=[evidence.orders(root,s,p,d) for d in days]
        if (not left or not right or left['at'][11:13]!=right['at'][11:13] or
                any(e['n']!=x['orders'] for e,x in [(left,a),(right,b)])):
            return lead,plan,proof+['缺同店同期可比订单明细，不判断具体单品或优惠。']
        for x,e in [(a,left),(b,right)]:
            proof.append(f"订单样本收入 {e['income']:.2f} 元，日报 {x['income']:.2f} 元。中位数和大单只用于观察结构。")
        old,new=left['middle'],right['middle']
        proof.append(f"有效订单收入中位数 {old:.2f} → {new:.2f} 元，单笔最高 {left['maxIncome']:.2f} → {right['maxIncome']:.2f} 元。")
        if new>=old*.98 and left['tail']-right['tail']>=(unit[0]-unit[1])*.5:
            lead='上周的大额订单抬高了对照基数。这次普通订单的收入中位数基本稳定或更高，不能据此认定全店卖便宜了。'
            plan='将大单单列，回查团餐与多人餐来源。常规套餐先维持，下一轮看普通订单中位数和大单回流。'
            proof.append('以每笔超过 60 元的部分做敏感性核算，其单均差额超过日报单均降幅的一半。')
        elif new<old*.9:
            lead+='订单收入中位数也在下降，普通订单同样受影响。'
            common=left['dishes'].keys() & right['dishes'].keys()
            if common:
                dish=max(sorted(common),key=lambda k:right['dishes'][k]/right['n']-left['dishes'][k]/left['n'])
                if right['dishes'][dish]/right['n']-left['dishes'][dish]/left['n']>.08:
                    lead+=f'「{dish}」每百单销量上升，值得优先核对。'
                    plan=f'把「{dish}」的单点、套餐和用券订单分开核算。若低价单点增加，先测试搭配加购，复查单均实收和毛利。'
    except (AssertionError,ValueError,TypeError,KeyError,IndexError,ArithmeticError,OSError,AttributeError):
        proof.append('订单明细核对未通过，仅采用日报。')
    return lead,plan,proof


def assessment(root,rows,a):
    s,p,d=a['store'],a['platform'],a['day']
    days=(ix.shift(d,-7),d)
    left,right=[rows[s,p,x] for x in days]
    code=a['code']
    proof=[a['evidence']]
    role='运营经理'
    if code=='ticket':
        role='运营经理、产品经理'
        lead,plan,details=ticket(root,s,p,days,left,right)
        proof+=details
    elif code=='profit':
        lead='订单毛利为负，继续放量存在扩大亏损的风险。'
        plan='先核成本模板和退单，再按菜品找负毛利组合。确认后再评估优惠门槛，次日复查订单毛利。'
    elif code=='review':
        info=evidence.reviews(root,s,p,d) or ''
        proof.append(info)
        lead='顾客反馈集中在'+info.split('。')[-1] if '。' in info and '未匹配' not in info else '同平台多条低分，需逐条核对原评价。'
        plan='按商品与履约分派，优先处理未回复和食安线索，核对售后结果及次日同类反馈。'
    else:
        role='运营经理、推广经理、产品经理'
        text,_=build(root,rows,dict(scope=s,title=p+' · '+a['title'],signal=code),d)
        front,detail=text.split(DETAIL,1)
        parts=front.split('\n\n')[1:]
        lead=''.join(parts[:-1])
        plan=parts[-1]+'下一经营日复查同平台下单率和订单差距。'
        proof.append(detail)
    return dict(role=role,lead=lead,plan=plan,proof='\n'.join(proof))
