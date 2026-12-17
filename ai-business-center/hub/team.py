"""Owner workbench. Role outputs are linked to the exact task revision. Never operate a platform."""
from datetime import datetime,timedelta
import re
import activity_audit
import center
import insights as ix
import store_advisor

ROLES=[
 ('运营经理','store-diagnosis','经营日报、转化、活动巡检与评价'),
 ('推广经理','promo-roi','推广费用和估算回报'),
 ('产品经理','dish-sales','双平台菜品销量和毛利率'),
 ('财务助手','order-margin','订单毛利、成本和订单口径'),
 ('技术值守','fleet-audit','数据覆盖、时效与一致性'),
 ('总经理','hub-handoff','拆分、复核、跟进和汇报')]
CLOCK=[('09:00','运营经理','昨日经营'),('09:30','财务助手','毛利核对'),('10:00','产品经理','菜品检查'),
       ('13:30','推广经理','午餐复盘'),('15:00','总经理','进度督办'),('20:30','推广经理','晚餐与异常'),('21:00','总经理','老板日报')]
PLANS=['经营改善','推广复盘','菜品优化','毛利排查']
def num(x):
    return '缺数据' if x is None else f'{x:,.2f}'.rstrip('0').rstrip('.')


def pct(x):
    return '缺数据' if x is None else f'{x:.1%}'


def margin(root,d):
    doc=ix.load(root/'outputs/order_margin/days'/(d+'.json'))
    return doc if doc.get('date')==d else {}


def dishes(doc,s):
    # Product feed is store level, not broken down by platform.
    rows=doc.get('dishes',{}).get(s+'店',[])
    out={}
    for r in rows:
        name=r.get('dish','').strip()
        q=ix.number(r.get('quantity'))
        if name in out:
            return {}
        if name and r.get('status')=='ok' and q is not None and q>=0:
            out[name]=(q,ix.number(r.get('margin')))
    return out


def product(now,old):
    common=now.keys() & old.keys()
    if not common:
        return '缺同名可比菜品，请补两日菜品明细。',False
    dish=min(common,key=lambda k:(now[k][0]-old[k][0],k))
    q,m=now[dish]
    before=old[dish][0]
    label='销量下降最多' if q<before else '同名菜品均未下降，变化最小'
    return (f'双平台合计可比 {len(common)} 款，{label}的是「{dish[:50]}」{num(before)} → {num(q)} 份，'
            f'当日毛利率 {pct(m)}。未出现的商品不按零销量计算。'),True


def reconcile(doc,s,p,d,a):
    matches=[r for r in doc.get('rows',[]) if ix.key(r)==(s,p,d) and r.get('status')=='ok']
    if len(matches)!=1:
        return '毛利明细缺失或重复',False
    r=matches[0]
    n=ix.number(r.get('order_count'))
    income=ix.number(r.get('income'))
    ok=n is not None and n==a.get('orders') and income is not None and income==a.get('income')
    return (f"日报 {num(a.get('orders'))} 单、{num(a.get('income'))} 元，毛利表 {num(n)} 单、{num(income)} 元",ok)


def compile_case(root,t,res,choice,provider,stamp,rows=None,stage_cfg=None,paused_note=''):
    s,p,d=t['scope'],t['title'].split(' · ')[0],t['observed']
    old=ix.shift(d,-7)
    facts=res['facts']
    a={k:v[1] for k,v in facts.items() if isinstance(v,list)}
    b={k:v[0] for k,v in facts.items() if isinstance(v,list)}
    new,prev=margin(root,d),margin(root,old)
    dish,has=product(dishes(new,s),dishes(prev,s))
    cur,ok=reconcile(new,s,p,d,a)
    past,was=reconcile(prev,s,p,old,b)
    if rows is None:
        rows=ix.read(root,d,[s])[0]
    neg_note=f"当日有效差评 {num(a.get('negative'))} 条" if (a.get('negative') or 0)>=2 else ''
    deep=store_advisor.deep_case_plans(root,rows,s,p,d,stage_cfg=stage_cfg,paused_note=paused_note,dish_note=dish if has else '',review_note=neg_note)
    def pair(k,fn=num):
        return fn(b.get(k))+' → '+fn(a.get(k))
    def change(k):
        return None if None in (a.get(k),b.get(k)) else round(a[k]-b[k],2)
    def gap(k):
        return '不可比' if change(k) is None else f'{change(k):+.2f} 元'
    steps=[]
    def add(i,body,plan,valid=True):
        role,skill,_=ROLES[i]
        steps.append(dict(role=role,skill=skill,detail=body,plan=plan,status='已核算' if valid else '待核实',
                          id=t['id']+'-'+str(i+1),at=stamp))
    ops_detail=f"订单 {pair('orders')}，曝光 {pair('impressions')}，进店率 {pair('visit_conversion',pct)}，下单率 {pair('order_conversion',pct)}，样本差评 {pair('negative')}。"
    act_summary=activity_audit.summarize(root,s,p,d)
    if act_summary:
        ops_detail+='活动巡检：'+act_summary+'。'
    conv_down=None not in facts['order_conversion'] and a['order_conversion']<b['order_conversion']
    ticket_down=isinstance(facts.get('per_order'),list) and facts['per_order'][1]<facts['per_order'][0]
    ops_plan=activity_audit.advice_for(root,s,p,d,order_conv_down=conv_down,ticket_down=ticket_down) or '核对营业、配送时长及下单页门槛，缺评价样本时不能排除差评影响。'
    if deep and deep['activityPlan']['actions']:
        ops_plan=f"【活动方案·{deep['activityPlan']['direction']}】"+deep['activityPlan']['actions'][0]+' '+ops_plan
    add(0,ops_detail,ops_plan,None not in facts['order_conversion'])
    promo_plan_txt='按相同餐段复核消耗与进店流量，先排查转化环节，不据此自动改价。'
    if deep and deep['promoPlan']['actions']:
        promo_plan_txt=f"【推广方案·{deep['promoPlan']['direction']}】"+' '.join(deep['promoPlan']['actions'][:2])+'（仅作建议，不据此自动改价）'
    add(1,f"花费 {pair('spend')} 元，变化 {gap('spend')}。推广进店 {pair('promo_visits')}，估算投入产出比 {pair('roi')}。",
        promo_plan_txt,all(None not in facts[k] for k in ('spend','roi','promo_visits')))
    add(2,dish,'对照主餐库存、到手价和活动叠加，分平台明细确认后再决定是否试调。',has)
    add(3,f"订单毛利 {pair('profit')} 元，变化 {gap('profit')}。未计房租、人工等固定成本。"+cur+'。',
        '核对退款、预订单与两份报表截止时间，按毛利表单独核算。',ok and was and None not in facts['profit'])
    add(4,f'{d} {cur}。{old} {past}。'+('两期一致。' if ok and was else '口径有缺口，暂停跨表计算。'),
        '核查日报与毛利表的时间、范围和排除条件，禁止用差额推断漏单。',ok and was)
    from investigate import CHECKS
    focus=t.get('focus','经营改善')
    check={'推广复盘':1,'菜品优化':2,'毛利排查':5}.get(focus,res['check'])
    model=provider+' 复核建议'+CHECKS[choice] if choice is not None else '本次仅规则复核，未取得有效模型建议'
    risk=sum(x['status']=='待核实' for x in steps)
    plan=('先'+CHECKS[check]+'。'+('报表对齐前保留各自口径。' if not ok or not was else '')+
          '确认原因后仅试一项改动，以订单和订单毛利复查，未确认前维持现状。')
    if deep:
        plan=f"联合定位：{deep['quadrant']['label']}（{deep['stage']['stage']}）。{deep['quadrant']['priorityNote']} "+plan
    if None not in facts['order_conversion'] and a['order_conversion']<b['order_conversion']:
        plan+=f" 下单率下降 {abs(a['order_conversion']-b['order_conversion'])*100:.1f} 个百分点，优先核对结算页和可售状态。"
    summary=res['summary']+'，订单毛利变化 '+gap('profit')+'。'+str(risk)+' 个岗位需补证。'
    add(5,summary+model+'。仅为排查方向，未证明因果。',plan,not risk)
    return dict(id=t['id'],scope=s,platform=p,day=d,focus=focus,at=stamp,steps=steps,summary=summary,
                model=model,plan=plan,risk=risk,checks=[],start=ix.shift(d,1),
                stage=deep['stage'] if deep else None,
                jointDiagnosis=deep['quadrant'] if deep else None,
                promoPlan=deep['promoPlan'] if deep else None,
                activityPlan=deep['activityPlan'] if deep else None)


def save(db,t,c):
    cases=center.read(db,'team-cases',{})
    c['rev']=t['rev']
    review(c,{},c['day'])
    cases[t['id']]=c
    center.write(db,'team-cases',cases)


def assign(db,h,b):
    s,p,focus=(h.field(b,k,24) for k in ('scope','platform','focus'))
    h.require(s in ix.STORES and p in ix.PLATFORMS and focus in PLANS,'请选择门店、平台与主题')
    day=ix.shift(h.now()[:10],-1)
    board=center.read(db,'board',{})
    h.require(day==board.get('day'),'等待昨日看板更新')
    for t in h.latest(db):
        if t.get('signal') and t['scope']==s and t['title'].startswith(p+' · ') and t.get('observed')==day and t.get('focus','经营改善')==focus:
            return t
    return h.change(db,dict(action='建单',scope=s,title=p+' · '+focus+' · '+day,
                   goal='五岗只读核查，区分经营、商品、推广与毛利口径，列出证据、待核事项和复查标准。'),True,
                   extra=dict(observed=day,signal='snapshot',focus=focus,automatic=False))


def follow(db,h,b,root):
    history=h.history(db,h.field(b,'id',24))
    h.require(history,'找不到原单')
    t=history[0]
    cases=center.read(db,'team-cases',{})
    c=cases.get(t['id'])
    h.require(c and t['status'] in ('待验收','已验收') and t['rev']==b.get('rev'),'请刷新并核对调查结果')
    if b['action']=='确认节点':
        item=next((r for r in c['checks'] if r==b.get('check')),None)
        h.require(item and item['status']=='待复盘','节点变化，请刷新核对')
        item.update(status='已复盘',note=h.field(b,'note',500),closed=h.now())
        center.write(db,'team-cases',cases)
        return item
    if b['action']=='岗位跟进':
        step=next((r for r in c['steps'] if r['id']==b.get('step')),None)
        h.require(step,'岗位不存在')
        if step.get('task'):
            return h.history(db,step['task'])[0]
        task=h.change(db,dict(action='建单',scope=c['scope'],title=c['platform']+' · '+step['role']+'核实 '+t['id'],
                 goal=step['detail']+' '+step['plan']+' 请提供核实证据和复查结果，不执行平台变更。'),True,
                 extra={'parent':t['id'],'role':step['role']})
        step['task']=task['id']
        center.write(db,'team-cases',cases)
        return task
    h.require(not c.get('decision'),'本单已关联观察决策')
    start=h.field(b,'start',10)
    h.require(c['day']<start<=h.now()[:10],'请填写调查日之后、已经实施的日期')
    d=center.action(db,dict(action='记录决策',title=c['focus']+' '+t['id'],scope=c['scope'],platform=c['platform'],
            reason=h.field(b,'reason'),goal=h.field(b,'goal'),metric='orders',days='7',start=start),h,True,root)
    c['natural']=c['checks']
    c.update(start=start,decision=d['id'],checks=[])
    review(c,ix.read(root,ix.shift(h.now()[:10],-1))[0],ix.shift(h.now()[:10],-1))
    center.write(db,'team-cases',cases)
    return d


def review(c,rows,day):
    checks=[]
    for n in (3,7,14):
        done=next((x for x in c.get('checks',[]) if x['days']==n and x.get('closed')),None)
        if done:
            checks.append(done)
            continue
        end=ix.shift(c['start'],n-1)
        base=14 if n==14 else 7
        item=dict(days=n,end=end,status='观察中',detail=f'与前 {base} 天的同星期日期配对')
        if end<=day:
            lines=[]
            changes={}
            for k,label in [('orders','订单'),('profit','订单毛利')]:
                vals=[ix.total(rows.get((c['scope'],c['platform'],ix.shift(c['start'],i-offset)),{}).get(k) for i in range(n)) for offset in (base,0)]
                lines.append(label+' '+num(vals[0])+' → '+num(vals[1]))
                if None not in vals:
                    changes[k]=vals[1]-vals[0]
            if len(changes)==2:
                n,g=changes['orders'],changes['profit']
                if n>0 and g<=0:
                    item['finding']='多卖了却没有多赚。先核对低毛利商品和优惠承担，暂缓扩大。'
                elif n<0 and g>=0:
                    item['finding']='单量回落但毛利守住了。先查低毛利订单流失和复购，再决定是否补量。'
                elif n>=0 and g>0:
                    item['finding']='订单没有下滑，毛利也有改善。复核同期活动与对照门店后再判断是否推广。'
                elif g<0:
                    item['finding']='毛利减少。先核对成本和售卖组合，再看订单是否同步回落。'
                else:
                    item['finding']='单量和毛利都持平，继续观察下一周期。'
            item.update(detail='，'.join(lines)+f'。前移 {base} 天对比，不代表因果。',status='缺数据' if any('缺数据' in x for x in lines) else '待复盘')
        checks.append(item)
    c['checks']=checks


def chat(db,h,text,stores):
    if text.rstrip('？?') in ('总经理','今日计划','今日工作计划','总经理汇报','我今天要做什么','今天有什么事情需要我处理'):
        data=center.read(db,'director',{})
        from director import brief
        return ('经营日报 '+data.get('dataDay','待更新')+'，优先事项\n'+'\n'.join(brief(x) for x in list(data.get('plans',{}).values())[:4])+
                '\n请在总经理页核对方案和证据。')
    if text in ('老板日报','老板工作台','团队进度','总经理日报'):
        data=view(db,h)
        return data['brief']+'\n'+'\n'.join(x['scope']+' '+x['platform']+' '+h.tv.label(x)+' '+x['plan'] for x in data['cases'][:4])
    if len(stores)!=1:
        if text.startswith(('联合调查','团队调查')):
            return '请指定一家门店，例如联合调查滨江美团。'
        return
    if re.search('团队报告|团队结果|联合调查结果',text):
        cases=[c for c in view(db,h)['cases'] if c['scope']==stores[0] and (not any(p in text for p in ix.PLATFORMS) or c['platform'] in text)]
        if not cases:
            return '尚无该店团队报告。'
        c=cases[0]
        plan=center.read(db,'director',{}).get('plans',{}).get(c['id'])
        if plan and c['day']==plan['day']:
            from director import brief
            return brief(plan)+'\n'+'\n'.join(j['role']+' · '+j['detail'] for j in plan['jobs'] if j['detail']!='缺少可核实的材料')+'\n'+c['plan']
        return c['scope']+' '+c['day']+' '+c['platform']+' '+h.tv.label(c)+'\n'+'\n'.join(x['role']+' · '+x['detail'] for x in c['steps'])+'\n'+c['plan']
    if not re.search('联合调查|团队调查|总经理.*(?:查|分析)|改善方案|菜品优化|推广复盘|毛利排查',text):
        return
    if re.search('取消|模拟|可以吗|？|不需要|不要|别查|假设|如果|不用|例如|能否|是否|记住|以后|查看|为什么要|新建任务|建个任务|创建任务|新建待办',text):
        return
    focus=next((x for x in PLANS if x in text),PLANS[0])
    platforms=[p for p in ix.PLATFORMS if p in text or (p=='淘宝闪购' and '饿了么' in text)] or ix.PLATFORMS
    items=[assign(db,h,dict(scope=stores[0],platform=p,focus=focus)) for p in platforms]
    return '按昨天的数据调查，不改店铺设置。\n'+'\n'.join(h.tv.name(t)+' '+h.tv.label(t)+' '+t['id'] for t in items)+'\n发「'+stores[0]+'团队报告」查看结果。'


def live(root,day):
    doc=ix.load(root/'outputs/realtime_order_income/latest.json')
    at=doc.get('generated_at','')
    if at[:10]!=day:
        return '暂无当日实时快照'
    seen=set()
    items=[]
    for r in doc.get('items',[]):
        k=ix.key(r)[:2]
        if k[0] not in ix.STORES or k[1] not in ix.PLATFORMS:
            continue
        if k in seen:
            return '实时记录重复，暂不汇总'
        seen.add(k)
        items.append(r)
    n=len(items)
    if not n:
        return '未匹配到实时门店数据'
    def value(k):
        return num(ix.total(ix.number(r.get(k)) for r in items))
    raw_targets=doc.get('target_stores') or []
    targets={s.rstrip('店') for s in raw_targets if isinstance(s,str)}
    expected={(s,p) for s in targets for p in ix.PLATFORMS}
    if not expected or len(targets)!=len(raw_targets) or len(items)!=len(doc['items']) or not targets.issubset(ix.STORES) or seen-expected:
        return f"{at[11:16]} 收到 {n} 份，采集范围待核实"
    coverage=f"实时目标 {len(targets)} 店，收到 {n}/{len(expected)} 份，品牌共 {len(ix.STORES)} 店"
    scope='合计' if seen==expected and doc.get('status')=='ok' and not doc.get('missing') and not doc.get('income_missing') else '待核实小计'
    return f"{at[11:16]} {coverage}。{scope} {value('orders')} 单，{value('income')} 元。"



def meal(root,day,period):
    d=ix.load(root/'outputs/bid_ai'/(day+'-'+period+'-review.json'))
    if d.get('at','')[:10]!=day or d.get('meal')!=period:
        return '缺当餐复盘快照'
    rows=[r for r in d.get('rows',{}).values() if r.get('points')]
    flags=[r for r in rows if r.get('flags')]
    return f"复盘覆盖 {len(rows)} 项，{len(flags)} 项有提示，余额耗尽 {sum(bool(r.get('fundsExhausted')) for r in rows)} 项。"+' '.join(str(r.get('name',''))[:15] for r in flags[:5])


def overdue(tasks,stamp):
    limits={'待领取':24,'进行中':24,'待接手':12,'待修改':24,'待验收':48}
    result=[]
    for t in tasks:
        if (t.get('signal')=='recap' and t['status'] in ('待领取','进行中') and
                stamp[:16]<ix.shift(t['observed'],1)+'T09:35'):
            continue  # The full-day report is not due during the quick-report window.
        limit=limits.get(t['status'])
        if t.get('signal') and t['status'] in ('待领取','进行中'):
            limit=1
        if limit and datetime.fromisoformat(stamp)-datetime.fromisoformat(t['time'])>=timedelta(hours=limit):
            result.append(t['id'])
    return result


def view(db,h):
    stamp=h.now()
    records_all=h.latest(db)
    tasks=[t for t in records_all if t['kind']=='task' and not h.tv.system(t)]
    records={r['id']:r for r in tasks}
    cases=[]
    for c in center.read(db,'team-cases',{}).values():
        t=records[c['id']]
        c.update(status=t['status'],version=t['rev'])
        c['memory']=[r['id'] for r in records_all if r['kind']=='memory' and r['status']=='有效' and r['scope'] in (c['scope'],'全品牌')][:8]
        for x in c['steps']:
            if x.get('task') in records:
                x['progress']=records[x['task']]['status']
        cases.append(c)
    cases.sort(key=lambda c:c['at'],reverse=True)
    late=overdue(tasks,stamp)
    runs=center.read(db,'team-clock',{})
    for slots in runs.values():
        for item in slots.values():
            item['body']=h.tv.clock_body(item['body'])
    current=runs.get(stamp[:10],{})
    waiting=sum(t['status']=='待验收' for t in tasks)
    due=sum(x['status'] in ('待复盘','缺数据') for c in cases for x in c['checks'])
    live_text=center.read(db,'team-live','实时数据还没更新') if center.read(db,'team-stamp','')[:10]==stamp[:10] else '今日实时数据还没更新'
    brief=f"{stamp[:10]} 老板工作台\n"+live_text+f"\n{waiting} 项等你确认，{len(late)} 项已超时，{due} 项要复查效果。"
    brief=h.tv.plain(brief)
    for case in cases:
        case['plan']=h.tv.plain(case['plan'])
    import manager
    assignments=manager.view(db,records)
    for w in assignments:
        w['result']=h.tv.plain(w['result'])
        for j in w['jobs']:
            j['action']=h.tv.plain(j['action'])
    if assignments and assignments[0]['day']>=ix.shift(stamp[:10],-2):
        w=assignments[0]
        brief+='\n运营经理 · '+w['day']+' 起跟进 '+str(sum(x['day']==w['day'] for x in assignments))+' 项，优先'+w['jobs'][0]['action']+'。'
    plans=center.read(db,'director',{}).get('plans',{})
    return dict(planCount=len(plans),pastDue=sum(x.get('overdue',False) for x in plans.values()),assignments=assignments,learning=center.read(db,'bid-learning',{}),cases=cases,clock=CLOCK,roles=ROLES,plans=PLANS,late=late,runs=current,history=runs,brief=brief,
                stamp=center.read(db,'team-stamp',''),error=center.read(db,'team-error',''))


def daily(root,board,day,slot,data):
    y=ix.shift(day,-1)
    if slot=='13:30':
        return meal(root,day,'lunch')
    if slot=='15:00':
        return data['brief'].splitlines()[2]
    if slot=='20:30':
        return meal(root,day,'dinner')+' '+data['brief'].splitlines()[2]
    if slot=='21:00':
        return data['brief']+f'\n总经理跟进 {data.get("planCount",0)} 项，超时待补证 {data.get("pastDue",0)} 项。'
    if board.get('day')!=y or not board.get('trend'):
        return '缺昨日经营报表'
    r=board['trend'][-1]
    if slot=='09:00':
        return f"{y} 订单 {num(r['orders'])}，收入 {num(r['income'])} 元，{len(board['alerts'])} 条诊断提示。"
    doc=margin(root,y)
    if slot=='09:30':
        groups={k:[] for k in ('缺数据或重复','单量不同','仅收入不同','一致')}
        for store in board['profiles']:
            for ch in store['channels']:
                s,p=store['store'],ch['name']
                hits=[x for x in doc.get('rows',[]) if ix.key(x)==(s,p,y) and x.get('status')=='ok']
                item=hits[0] if len(hits)==1 else {}
                n,v=ix.number(item.get('order_count')),ix.number(item.get('income'))
                a=ch['day']
                if None in (n,v,a.get('orders'),a.get('income')):
                    label='缺数据或重复'
                elif n!=a['orders']:
                    label='单量不同'
                else:
                    label='一致' if v==a['income'] else '仅收入不同'
                groups[label].append(s+p)
        counts='，'.join(k+' '+str(len(v)) for k,v in groups.items())
        return f"{y} 订单毛利覆盖 {r['coverage']['profit']}/{r['expected']}，小计 {num(r['partial']['profit'])} 元。"+counts+'。差异需核对统计范围，不等于漏单。'
    old=margin(root,ix.shift(y,-7))
    signals=[]
    count=0
    for s in ix.STORES:
        a,b=dishes(doc,s),dishes(old,s)
        if a.keys() & b.keys():
            count+=1
        signals.extend((a[k][0]-b[k][0],s,k) for k in a.keys() & b.keys() if a[k][0]<b[k][0])
    return f'{y} 双平台同名菜品与上周同日可比 {count}/16 店。降幅较大项 '+'、'.join(f'{s} {k[:25]} {num(v)}份' for v,s,k in sorted(signals)[:4])


def tick(db,h,root,send):
    stamp=h.now()
    day=stamp[:10]
    last=center.read(db,'team-stamp','')
    runs=center.read(db,'team-clock',{})
    due=[slot for slot,_,_ in CLOCK if slot<=stamp[11:16] and slot not in runs.get(day,{})]
    upgrade='09:30' in runs.get(day,{}) and '项缺失或口径不一致' in runs[day]['09:30']['body']
    if center.read(db,'bid-learning') and not upgrade and not due and last and last[:10]==day and datetime.fromisoformat(stamp)-datetime.fromisoformat(last)<timedelta(minutes=15):
        return
    board=center.read(db,'board',{})
    rows=ix.read(root,ix.shift(day,-1))[0] if center.read(db,'team-cases',{}) else {}
    snapshot=live(root,day)
    try:
        from bid_learning import dashboard
        learning=dashboard(root)
    except (ImportError,KeyError,ValueError,TypeError,AttributeError,OSError):
        learning={'error':'学习记录暂时不可用'}
    msg=''
    with db:
        db.execute('BEGIN IMMEDIATE')
        cs=center.read(db,'team-cases',{})
        for c in cs.values():
            if ix.shift(c['start'],13)>=ix.shift(day,-90):
                review(c,rows,ix.shift(day,-1))
        center.write(db,'team-cases',cs)
        center.write(db,'bid-learning',learning)
        center.write(db,'team-live',snapshot)
        center.write(db,'team-stamp',stamp)
        center.write(db,'team-error','')
        data=view(db,h)
        runs=data['history']
        batch=runs.setdefault(day,{})
        for slot,role,title in CLOCK:
            if slot>stamp[11:16]:
                continue
            if slot in batch:
                # Early reports may arrive late. Refresh incomplete summaries until the evening brief.
                if (slot in ('09:00','09:30','10:00','13:30','20:30') and stamp[11:16]<'21:00') or (slot=='09:30' and upgrade):
                    updated=daily(root,board,day,slot,data)
                    if updated!=batch[slot]['body'] and not updated.startswith('缺'):
                        batch[slot].update(body=updated,at=stamp)
                continue
            item=dict(at=stamp,title=title,role=role,body=daily(root,board,day,slot,data))
            if slot=='21:00':
                open_cases=[c for c in data['cases'] if c['status']=='待验收']
                if open_cases:
                    first=max(open_cases,key=lambda x:(x['risk'],x['day']))
                    item['body']+='\n优先核对 '+first['scope']+' '+first['platform']+' '+first['day']+' 的调查，'+str(first['risk'])+' 个岗位还要补充资料。'
                item['body']+='\n晚餐'+batch['20:30']['body'].split('。')[0]+'。'
            batch[slot]=item
            if slot=='21:00':
                if stamp[11:16]<'22:00':
                    item['notice']='发送待核实'
                    msg=item['body']+'\n请到老板工作台核对调查结论和待办。\n'+stamp[:16].replace('T',' ')
                else:
                    item['notice']='已过发送时段，仅归档'
        center.write(db,'team-clock',{k:v for k,v in runs.items() if k>=ix.shift(day,-30)})
    if msg:
        try:
            ok=send(msg)
        except Exception:
            ok=False
        if ok:
            with db:
                db.execute('BEGIN IMMEDIATE')
                runs=center.read(db,'team-clock',{})
                runs[day]['21:00']['notice']='已送达接口'
                center.write(db,'team-clock',runs)


def backfill(db,h,root,ai):
    """One supplemental review of recent delivered investigations. No changes to their signed body."""
    import investigate as inv
    cases=center.read(db,'team-cases',{})
    tasks=[t for t in h.latest(db) if t.get('signal') in inv.CODES and t['status']=='待验收' and
           t['id'] not in cases and t['scope'] in ix.STORES and t.get('observed','')>=ix.shift(h.now()[:10],-7)]
    if not tasks:
        return
    items=[]
    rows=ix.read(root,ix.shift(h.now()[:10],-1))[0]
    for t in tasks[:12]:
        try:
            items.append((t,inv.report(rows,t,root)))
        except ValueError:
            continue
    if not items:
        return
    choices=inv.model_checks(db,h,items,ai,'Antigravity')
    with db:
        db.execute('BEGIN IMMEDIATE')
        for t,r in items:
            if h.history(db,t['id'])[0]['rev']==t['rev']:
                save(db,t,compile_case(root,t,r,choices.get(t['id']),'Antigravity',h.now()))


def learning_brief(data,stores):
    lines=['推广学习 · '+('应用已关闭' if data.get('disabled') else '按同店、平台和餐段分别验证')]
    for entry in data.get('entries',[]):
        rows=[r for r in entry['shops'] if not stores or any(s in r['name'] for s in stores)]
        valid=[r for r in rows if not r['excluded']]
        lines.append(entry['day']+' '+entry['meal']+f" · 复盘 {len(valid)} 项，排除 {len(rows)-len(valid)} 项。"+
                     f"严格样本 {sum(x['samples'] for x in valid)} 条，次日通过 {sum(x['passed'] for x in valid)} 条规则。")
        for r in valid if stores else sorted(valid,key=lambda x:-x['weak'])[:3]:
            lines.append(f"{r['name']} {r['platform']} · 加后仍慢 {r['weak']} 次，降后未增 {r['flat']} 次，短时反向 {r['flip']} 次。")
    lines.append('以上为相邻读数线索，不能认定操作错误。未通过验证继续用原规则。' if data.get('entries') else '暂无已归档餐段。')
    return '\n'.join(lines)
