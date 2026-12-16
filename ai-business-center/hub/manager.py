"""Daily read-only assignments. Keep the original case and its signed delivery intact."""
import activity_audit
import insights as ix
import center

def schedule(db,h,board,rows,stamp,root):
    import team
    docs={}
    def products(store,day):
        if day not in docs:
            docs[day]=team.margin(root,day)
        return team.dishes(docs[day],store)
    day=board['day']
    work=center.read(db,'manager',{})
    tasks={t['id']:t for t in h.latest(db) if t.get('signal')}
    # A case can stay open across days. Refresh the evidence without creating duplicate tickets.
    for t in tasks.values():
        if board['issues'] or t['status']=='已验收':
            continue
        s,p=t['scope'],t['title'].split(' · ')[0]
        if ix.closed(rows,s,day):
            continue
        match=[a for a in board['alerts'] if (a['store'],a['platform'])==(s,p)]
        if t['observed']!=day and not any(a['code']==t['signal'] for a in match):
            continue
        if not match and t['signal']=='snapshot':
            continue
        k=t['id']
        if t['observed']>day or k in work and work[k]['day']==day:
            continue
        if k in work and (not work[k].get('done') or work[k]['due']>=day):
            continue
        work[k]=dict(id=k,day=day,due=ix.shift(day,1),store=s,platform=p,
                     reason=' '.join(a['evidence'] for a in match) or t['title'],
                     priority=max((a['priority'] for a in match),default=1),at=stamp)
    for w in work.values():
        if w['day']<ix.shift(day,-30) or w.get('done'):
            continue
        s,p=w['store'],w['platform']
        d=w['due'] if day>=w['due'] else w['day']
        if ix.closed(rows,s,d):
            w.update(jobs=[],checked=d,updated=stamp,done=True,result='全天零单，暂停营业，跳过异常复查')
            continue
        old,new=[rows.get((s,p,x),{}) for x in (ix.shift(d,-7),d)]
        def pair(key):
            return old.get(key),new.get(key)
        def down(key):
            a,b=pair(key)
            return None not in (a,b) and b<a
        def show(key,rate=False):
            return ' → '.join('缺数据' if n is None else f'{n:.1%}' if rate else f'{n:g}' for n in pair(key))
        jobs=[]
        def add(role,skill,evidence,action):
            jobs.append(dict(role=role,skill=skill,evidence=evidence,action=action))
        act_summary=activity_audit.summarize(root,s,p,d)
        act_hint=activity_audit.advice_for(root,s,p,d,order_conv_down=down('order_conversion'),ticket_down=down('income'))
        ops_evidence='订单 '+show('orders')+'，下单率 '+show('order_conversion',True)
        if act_summary:
            ops_evidence+='。'+act_summary
        ops_action=act_hint or ('核对库存、起送和活动门槛' if down('order_conversion') else '核对营业、配送和流量变化')
        add('运营经理','store-diagnosis',ops_evidence,ops_action)
        if new.get('negative',0)>=2:
            add('运营经理','bad-reviews','差评样本 '+show('negative'),'按履约和商品分类核实，不自动回复')
        if down('impressions') or down('promo_visits') or down('orders'):
            add('推广经理','promo-roi','曝光 '+show('impressions')+'，推广花费 '+show('spend')+' 元，推广进店 '+show('promo_visits'),
                '对照同餐消耗与进店，不自动追加预算')
        if down('orders') or down('order_conversion') or down('income') or new.get('negative',0)>=2:
            product,_=team.product(products(s,d),products(s,ix.shift(d,-7)))
            add('产品经理','menu-audit',product,
                '对照单品销量、菜单可售和新品上架记录，双平台合计不能归因到单平台')
        missing=any(None in pair(k) for k in ('orders','income'))
        if missing:
            add('技术值守','fleet-audit','同期日报不完整','等待下一次巡检重读，缺数不按零计算')
        if d!=w['day'] and w.get('checked')==w['day']:
            w['initial']=w['jobs']
        w.update(jobs=jobs,checked=d,updated=stamp,result='缺日报，自动复查' if missing else '等待次日报表')
        if d==w['due'] and not missing:
            recurring=any(a['store']==s and a['platform']==p for a in board['alerts']) if d==day else bool(ix.diagnose(rows,s,p,d))
            w.update(done=True,result='仍需排查，优先复核原单' if recurring or down('orders') or down('income') else '订单和收入未低于上周同日，继续观察')
    center.write(db,'manager',{k:v for k,v in work.items() if v['day']>=ix.shift(day,-30)})

def view(db,records):
    rows=list(center.read(db,'manager',{}).values())
    for w in rows:
        w['status']=records.get(w['id'],{}).get('status','待核实')
    return sorted(rows,key=lambda w:(w['day'],w['priority']),reverse=True)
