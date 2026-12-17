"""Evidence-based automatic store investigation. No platform access or free-text commands."""
import json
import subprocess
import sys
import os

import activity_audit
import center
import store_advisor
import team
import dialogue
import insights as ix

CHECKS=['核对当日营业与缺货时段','对照曝光来源和推广覆盖时段','核对进店页首图、到手价和配送时间',
        '核对下单页库存、起送门槛和活动叠加','核对低价组合占比、折扣与商家实收',
        '核对成本模板、异常订单和优惠承担','核对低分评价中的商品和履约问题']
METRICS={'orders':'订单','income':'收入','impressions':'曝光','visit_conversion':'进店率',
         'order_conversion':'下单率','profit':'订单毛利','spend':'推广花费','roi':'估算投入产出比','promo_visits':'推广进店','negative':'样本差评'}
CODES={'recap','conversion','orders','ticket','profit','review','snapshot'}


def fmt(n):
    return '缺数据' if n is None else f'{n:,.2f}'.rstrip('0').rstrip('.')


def report(rows,t,root=None):
    s,p,d=t['scope'],t['title'].split(' · ')[0],t['observed']
    def at(offset,store=s):
        return rows.get((store,p,ix.shift(d,-offset)),{})
    a,b=at(0),at(7)
    if any(x.get(k) is None for x in (a,b) for k in ('income','orders')):
        raise ValueError('缺少经营日报或上周同日')
    lines=[f"{s} · {p}｜{d} 对比 {ix.shift(d,-7)}（上周同日 → 当日）"]
    facts={}
    for k,name in METRICS.items():
        old,new=b.get(k),a.get(k)
        facts[k]=[old,new]
        def display(v):
            return f'{v:.1%}' if v is not None and k.endswith('conversion') else fmt(v)
        lines.append(name+' '+display(old)+' → '+display(new))
    three=[ix.total(at(i+j).get('orders') for i in range(3)) for j in (7,0)]
    facts['three_days']=three
    lines.append('三日订单合计 '+fmt(three[0])+' → '+fmt(three[1]))
    peers=[x for x in ix.STORES if x!=s and all(at(i,x).get('orders') is not None for i in (0,7))]
    peer=ix.pct(*[ix.total(at(i,x)['orders'] for x in peers) for i in (0,7)])
    if peer is not None:
        lines.append(f'同平台其余 {len(peers)} 家可比店合计订单变化 {peer:+.1f}%，仅作背景。')
        facts['peers_pct']=peer
    check={'conversion':3,'ticket':4,'profit':5,'review':6}.get(t['signal'],0)
    deltas=[(ix.pct(a.get(k),b.get(k)),i) for i,k in enumerate(['impressions','visit_conversion','order_conversion'],1)]
    falls=[x for x in deltas if x[0] is not None and x[0]<0]
    if falls and not check:
        check=min(falls)[1]
    if min(a['orders'],b['orders'])>0:
        price0=b['income']/b['orders']
        price1=a['income']/a['orders']
        facts['per_order']=[round(price0,2),round(price1,2)]
        volume=(a['orders']-b['orders'])*price0
        price=a['income']-b['income']-volume
        lines.append(f'单均收入 {price0:.2f} → {price1:.2f} 元。按上周单均拆解，订单量影响 {volume:+.2f} 元，单均变化影响 {price:+.2f} 元。')
        if t['signal']=='snapshot' and price<min(volume,0):
            check=4
    if root is not None:
        act_summary=activity_audit.summarize(root,s,p,d)
        if act_summary:
            lines.append('活动巡检 '+act_summary)
    summary=f"{s}{p}，订单 {fmt(b['orders'])} → {fmt(a['orders'])} 单，收入变化 {a['income']-b['income']:+.2f} 元"
    return dict(lines=lines,facts=facts,check=check,summary=summary)


ROLE_CHECKS={
    '运营经理':['核对新客首单优惠可见性','复查老客常点入口和复购优惠','对照两类顾客进店占比','核对曝光到进店的流失'],
    '推广经理':['复查推广每次进店成本','对照推广与全店进店变化','先复查进店后成交，暂不建议加投'],
    '产品经理':['复查重点主餐的可售时段','对照同款在两平台的展示和优惠','复查是否改点了其他主餐'],
    '总经理':['优先处理进店后成交','先核对推广进店效率','先复查主餐结构和到手价','先核对流量来源和客群占比']}


def model_checks(db,h,items,ai,provider='Codex',roles=False):
    jobs=center.read(db,'jobs',[])
    today=h.now()[:10]
    if not ai or center.general_quota_used(jobs,today)>=center.GENERAL_DAILY_LIMIT:
        return {}
    key=('巡检 · ' if provider=='Codex' else '团队复核 · ')+','.join(t['id'] for t,_ in items)
    if roles:
        key='分岗补查 · '+items[0][0]['id']+'-'+str(items[0][0]['rev'])+' '+provider
    if any(j['ref']==key for j in jobs):
        return {}
    job=dict(id=items[0][0]['id']+'-'+str(items[0][0]['rev'])+provider,ref=key,day=today,provider=provider,
             status='分析中',task='自动调查',created=h.now())
    with db:
        db.execute('BEGIN IMMEDIATE')
        jobs=center.read(db,'jobs',[])
        if center.general_quota_used(jobs,today)>=center.GENERAL_DAILY_LIMIT or any(j['ref']==key for j in jobs):
            return {}
        center.write(db,'jobs',[job]+jobs)
    ai.usage_sink=[]
    choices={}
    try:
        prompt=('只读餐饮调查，严禁使用工具。仅输出JSON对象，键为样本编号字符串，值为最值得验证的方向编号整数。'
                '数值数组为上周同日、昨日，three_days为同期三日，peers_pct是其他店订单百分比变化。缺数据不能当零。'
                '方向编号'+json.dumps(dict(enumerate(CHECKS)),ensure_ascii=False)+'。样本'+
                json.dumps({i:dict(code=t['signal'],**res['facts']) for i,(t,res) in enumerate(items)},allow_nan=False))
        if roles:
            prompt=('分岗只读复核，禁止用工具。每岗独立判断应先验证的原因，总经理权衡反例后排序。'
                    '只返回一个JSON对象，每个岗位名对应下列数组的一个整数下标，从0开始。'
                    '数值按上周同日、目标日排列。contribution_pp依次为新客、老客转化和进店结构对整体下单率的百分点贡献。'
                    'dish_change为可比主餐样本变化。缺失不算零，不将相关当因果。'
                    +json.dumps(ROLE_CHECKS,ensure_ascii=False)+json.dumps(items[0][1]['facts'],allow_nan=False))
        decoded=json.loads(ai.invoke(provider,prompt,timeout=60))
        if roles:
            for role,options in ROLE_CHECKS.items():
                v=decoded[role]
                if type(v) is not int or not 0<=v<len(options):
                    raise ValueError()
                choices[role]=options[v]
            job.update(status='已返回',reply='；'.join(k+'建议'+v for k,v in choices.items()))
        else:
            for i,(t,_) in enumerate(items):
                v=decoded[str(i)]
                if type(v) is not int or not 0<=v<len(CHECKS):
                    raise ValueError()
                choices[t['id']]=v
            job.update(status='已返回',reply='；'.join(t['scope']+' '+t['title'].split(' · ')[0]+'：'+CHECKS[choices[t['id']]] for t,_ in items))
    except Exception:
        choices={}
        job.update(status='未成功',reply='模型没有返回完整有效建议，已按本机数据独立分析。')
    job.update(ix.metering(ai.usage_sink))
    with db:
        db.execute('BEGIN IMMEDIATE')
        center.write(db,'jobs',[job if j['id']==job['id'] else j for j in center.read(db,'jobs',[])])
    return choices


def claim(db,h):
    found=[]
    with db:
        db.execute('BEGIN IMMEDIATE')
        board=center.read(db,'board',{})
        for t in reversed(h.latest(db)):
            if (t.get('signal') not in CODES or t['scope'] not in ix.STORES or
                t['title'].split(' · ')[0] not in ix.PLATFORMS or not t.get('observed')):
                continue
            if t['signal']=='recap' and not t.get('feedback'):
                if (not board.get('issues') and board.get('day')==t['observed'] and
                        any(x['store']==t['scope'] and x.get('closed') for x in board.get('profiles',[]))):
                    if t['status']=='待领取':
                        t=h.change(db,dict(id=t['id'],rev=t['rev'],action='领取',actor=dialogue.ACTOR))
                    if t['status']=='进行中' and t['holder']==dialogue.ACTOR:
                        h.change(db,dict(id=t['id'],rev=t['rev'],action='提交',actor=dialogue.ACTOR,
                                         delivery='完整日报确认双平台全天零单，按暂停营业处理，排除经营异常。'))
                    continue
                if (board.get('issues') or board.get('day','')<t['observed'] or
                    (board.get('day')==t['observed'] and
                     not any(a.get('task')==t['id'] for a in board.get('alerts',[])))):
                    if t['status']=='待领取':
                        r=h.change(db,dict(id=t['id'],rev=t['rev'],action='领取',actor=dialogue.ACTOR))
                        h.change(db,dict(id=r['id'],rev=r['rev'],action='进度',actor=dialogue.ACTOR,
                                         progress=t['goal'],next='等待完整日报，核对双平台订单、进店和下单率。'))
                    continue
            if t['status'] in ('待领取','待修改'):
                t=h.change(db,dict(id=t['id'],rev=t['rev'],action='领取',actor=dialogue.ACTOR))
            if t['status']=='进行中' and t['holder']==dialogue.ACTOR:
                found.append(t)
            if len(found)>=12:
                break
    return found


def review_roles(db,h,t,ai,metrics):
    for provider in ('Codex','Antigravity'):
        roles=model_checks(db,h,[(t,dict(facts=metrics))],ai,provider,roles=True)
        if roles:
            return [provider+' 分岗复核建议']+[role+'　'+msg for role,msg in roles.items()]
    return []


def correct(db,h,root,key,rev,ai=None):
    import followup
    t=h.history(db,key)[0]
    h.require(t['rev']==rev and t['status']=='待验收' and t['action']=='提交','原单有新进展')
    result,reason=followup.answer(root,t,h.now()[:10],lambda facts:review_roles(db,h,t,ai,facts))
    h.require(result,reason)
    with db:
        db.execute('BEGIN IMMEDIATE')
        return h.change(db,dict(action='更正补答',actor='Codex·经营复核',id=key,rev=rev,sha=t['sha']),
                        extra=dict(delivery=result))


def respond(db,h,t,root,ai=None):
    import followup,followup_ai
    today=h.now()[:10]
    try:
        feedback_day=t.get('feedbackDay') or next(r['time'][:10] for r in h.history(db,t['id']) if r['action']=='退回')
        task_with_day=dict(t,feedbackDay=feedback_day)
        mode,payload=followup_ai.answer(db,h,root,task_with_day,today,ai)
        if mode=='ok':
            result,reason=payload,None
        elif mode=='blocked':
            result,reason=None,payload
        else:
            result,reason=followup.answer(root,task_with_day,today,None)
            if result and ai and payload:
                result=result+f'\n模型回落说明：{payload}，本次由本地规则引擎核查。'
    except (OSError,ValueError,KeyError,TypeError,StopIteration):
        result,reason=None,'本次未能读取可比日报，需核对数据后续办。'
    with db:
        db.execute('BEGIN IMMEDIATE')
        current=h.history(db,t['id'])[0]
        if current['rev']!=t['rev'] or current['holder']!=dialogue.ACTOR:
            return
        args=dict(id=t['id'],rev=t['rev'],actor=dialogue.ACTOR)
        if result:
            h.change(db,dict(args,action='提交',delivery=result))
        else:
            h.change(db,dict(args,action='交接',progress=reason,next='请结合原问题补充核查，之前的结果保留在历史记录。'))


def finish(db,h,tasks,root,ai):
    cache={}
    items=[]
    for t in tasks:
        if t.get('feedback'):
            respond(db,h,t,root,ai)
            continue
        try:
            d=t['observed']
            if d not in cache:
                cache[d]=ix.read(root,d)[0]
            res=report(cache[d],t,root)
            import diagnosis
            if t['signal'] in ('ticket','profit','review'):
                p=t['title'].split(' · ')[0]
                item=next((a for a in ix.diagnose(cache[d],t['scope'],p,d) if a['code']==t['signal']),None)
                if item:
                    brief=diagnosis.assessment(root,cache[d],item)
                    head=f"{t['scope']} · {d[5:]} 对比 {ix.shift(d,-7)[5:]}"
                    res['analysis']=f"{head}\n\n问题判断：{brief['lead']}\n\n明确行动建议：{brief['plan']}"+diagnosis.DETAIL+brief['proof']
            else:
                res['analysis']=diagnosis.build(root,cache[d],t,d)[0]
            items.append((t,res))
        except (OSError,ValueError,KeyError):
            with db:
                db.execute('BEGIN IMMEDIATE')
                if h.history(db,t['id'])[0]['rev']==t['rev']:
                    h.change(db,dict(id=t['id'],rev=t['rev'],action='交接',actor=dialogue.ACTOR,
                                     progress='原始报表不完整，未作判断',next='补齐同平台、同店、同期日报后再核查'))
    if not items:
        return
    provider='Codex'
    choices=model_checks(db,h,items,ai,provider)
    if not choices and ai:
        provider='Antigravity'
        choices=model_checks(db,h,items,ai,provider)
    with db:
        db.execute('BEGIN IMMEDIATE')
        batch=[]
        stages=center.read(db,'store-stages',{})
        all_records=h.latest(db)
        paused_map=store_advisor.detect_paused_from_memories(all_records,h.now()[:10])
        for t,res in items:
            if h.history(db,t['id'])[0]['rev']!=t['rev']:
                continue
            c=choices.get(t['id'])
            advice=CHECKS[res['check']]
            if c is not None and c!=res['check']:
                advice+='；'+CHECKS[c]
            method='本机计算与模型复核' if c is not None else '本机计算，未获得模型复核'
            lines=res['lines']+[method+'。建议'+advice+'。','这是变化拆解，不能确认因果。复查下一经营日同口径日报，未修改任何平台设置。']
            store_mems=[
                m for m in all_records
                if m.get('kind')=='memory' and m.get('status')=='有效' and dialogue.usable(m)
                and m.get('category') in ('经验','经营决策','推广经验')
                and dialogue.redactable(m.get('content',''))
                and (m.get('scope') in (t['scope'],'全品牌') or t['scope'] in m.get('scope',''))
            ][:3]
            if store_mems:
                lines+=['【相关门店历史经验（自动引用）】']+[f"· {m['time'][:10]} [{m['category']}] {m['content'][:160]}" for m in store_mems]
            plat=t['title'].split(' · ')[0]
            case=team.compile_case(root,t,res,c,provider,h.now(),rows=cache[t['observed']],
                                   stage_cfg=stages.get(t['scope']),paused_note=paused_map.get((t['scope'],plat),''))
            import evidence
            checks=evidence.investigate(root,t['scope'],case['platform'],t['observed'],cache[t['observed']],center.read(db,'materials',{}))
            lines+=['岗位核验 · '+t['observed']+' 与上周同日']+[j['title']+' · '+j['status']+' · '+j['detail'] for j in checks]
            lines+=['联合调查 · '+case['focus']]+[x['role']+' · '+x['status']+' · '+x['detail'] for x in case['steps']]+[case['plan']]
            if case.get('promoPlan') and case.get('activityPlan'):
                lines.append(store_advisor.format_plans_text(dict(
                    stage=case['stage'],quadrant=case['jointDiagnosis'],
                    promoPlan=case['promoPlan'],activityPlan=case['activityPlan'])))
            if res.get('analysis'):
                lines.insert(0,res['analysis'])
            r=h.change(db,dict(action='提交',id=t['id'],rev=t['rev'],actor=dialogue.ACTOR,delivery='\n'.join(lines)))
            team.save(db,r,case)
            batch.append(dict(id=r['id'],summary=res['summary'],check=advice,day=t['observed']))
        if batch:
            queue=center.read(db,'notices',[])
            queue.append(dict(items=batch,status='待发送',created=h.now()))
            center.write(db,'notices',queue)


def notify(db,h,send):
    with db:
        db.execute('BEGIN IMMEDIATE')
        queue=center.read(db,'notices',[])
        n=next((n for n in queue if n['status']=='待发送'),None)
        if not n:
            return
        n.update(status='发送待核实',attempt=h.now())
        center.write(db,'notices',queue)
    lines=[f"【经营调查】{len(n['items'])} 项调查有了结果，请查看。"]
    for item in n['items']:
        lines.append(item['day']+' 对比上周同日，'+item['summary']+'。建议'+item['check']+'。')
    lines+=['仅作排查，尚未确认原因。可在助手私聊问「调查结果」，或到经营中枢查看。',h.now()[:16].replace('T',' ')]
    try:
        ok=send('\n'.join(lines))
    except Exception:
        ok=False
    n.update(status='已送达接口' if ok else '发送待核实',checked=h.now())
    with db:
        center.write(db,'notices',queue)


def send_live(root,text):
    return subprocess.run([sys.executable,str(root/'scripts/ops_notify.py')],input=text,text=True,
                          timeout=35,capture_output=True,cwd=root,env=dict(os.environ,OPS_NOTIFY_CHANNEL='webhook')).returncode==0


def process(db,h,root,ai,send):
    tasks=claim(db,h)
    if tasks:
        finish(db,h,tasks,root,ai)
    notify(db,h,send)
