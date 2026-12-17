"""Local dashboard, owner decisions, diagnostic tasks and model accounting."""
import json
import secrets
from datetime import date
from pathlib import Path
import insights as ix
import store_advisor
import recap_priority
import watches


def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS center(k TEXT PRIMARY KEY, body TEXT NOT NULL)')


def read(db,key,default=None):
    row=db.execute('SELECT body FROM center WHERE k=?',(key,)).fetchone()
    return json.loads(row[0]) if row else default


def write(db,key,value):
    db.execute('INSERT OR REPLACE INTO center VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))


def assess(decisions,rows,day):
    for d in decisions:
        if not d.get('closed'):
            d['result']=ix.evaluate(d,rows,day)


def create_alert(db,item,h,auto):
    if item.get('recap') or item['code']=='recap':
        for r in h.latest(db):
            if (r.get('observed')==item['day'] and r['scope']==item['store'] and
                    (r.get('signal')=='recap' or (r.get('signal') in ('orders','conversion')
                     and r['title'].startswith(item['platform']+' · ')))):
                return r
    title=item['platform']+' · '+item['title']
    records=[r for r in h.latest(db) if r['kind']=='task' and r['scope']==item['store']
             and (r['title']==title or (item['code']!='recap' and r.get('signal')==item['code'] and r['title'].startswith(item['platform']+' · ')))]
    for r in records:
        if r['status']!='已验收' or r.get('observed')==item['day']:
            return r
    data=dict(action='建单',scope=item['store'],title=title,actor='经营巡检' if auto else '老板',
              goal=f"{item['day']} {item['evidence']} {item['check']}。请记录证据、反例、处理建议和复查日期。只读排查，不执行平台变更。")
    return h.change(db,data,owner=not auto,extra={'observed':item['day'],'signal':item['code'],'automatic':auto})


AUTO_ASSIGN_AT='08:35'
GENERAL_DAILY_LIMIT=6
EXEMPT_QUOTA_TASKS=('老板追问','监测结论')


def general_quota_used(jobs,today):
    return sum(j.get('day')==today and j.get('task') not in EXEMPT_QUOTA_TASKS for j in jobs)


def refresh(db,root,h,stamp,stores=ix.STORES):
    day=ix.shift(stamp[:10],-1)
    board,rows=ix.build(root,day,stores)
    priorities=recap_priority.load(root,stamp[:10],stores)
    board['recapPriorities']=priorities
    recap_priority.merge(board,rows,priorities)
    board['alerts'].sort(key=lambda a:-a['priority'])
    board['storeSeries']=store_advisor.collect_store_series(root,rows,day,stores)
    board['updated']=stamp
    board['calls']=ix.imports(root,stamp[:10])
    ready=not board['issues']
    assign=ready and stamp[11:16]>=AUTO_ASSIGN_AT
    if ready:
        import diagnosis
        for a in board['alerts']:
            a['analysis']=diagnosis.assessment(root,rows,a)
    db.execute('BEGIN IMMEDIATE')
    decisions=read(db,'decisions',[])
    assess(decisions,rows,day)
    write(db,'decisions',decisions)
    watch_list=watches.load(db)
    for w in watch_list:
        if w.get('status')!='已结束':
            watches.sync_watch(w,rows,day,stamp,report_ready=ready)
    for item in priorities:
        if item['day']==stamp[:10]:
            matched=watches.match_alert(watch_list,item)
            if matched:
                watches.record_suppressed(matched,item,stamp)
            else:
                create_alert(db,item,h,True)
    for a in board['alerts']:
        matched=watches.match_alert(watch_list,a)
        if matched:
            watches.record_suppressed(matched,a,stamp)
            a['watchId']=matched['id']
            a['suppressedByWatch']=True
        elif assign:
            a['task']=create_alert(db,a,h,True)['id']
    if watch_list:
        watches.save(db,watch_list)
    write(db,'board',board)
    if stamp[11:16]>=AUTO_ASSIGN_AT:
        import manager
        manager.schedule(db,h,board,rows,stamp,root)
    return board


def budget(calls,rates):
    for r in calls:
        rate=rates.get(r['provider'])
        if rate and 'input' in r and 0<=r['cached_input']<=r['input']:
            r['cost']=round(((r['input']-r['cached_input'])*rate[0]+r['cached_input']*rate[1]+r['output']*rate[2])/1e6,6)


def action(db,b,h,owner,root):
    field,require=h.field,h.require
    op=b['action']
    board=read(db,'board',{})
    decisions=read(db,'decisions',[])
    jobs=read(db,'jobs',[])
    rates=read(db,'rates',{})
    today=h.now()[:10]
    if op=='驾驶舱':
        calls=[j for j in jobs if j['day']>=ix.shift(today,-29)]+board.get('calls',[])
        budget(calls,rates)
        stages=read(db,'store-stages',{})
        paused_map=store_advisor.detect_paused_from_memories(h.latest(db),today)
        advisor=store_advisor.build_view(board,stages,decisions,paused_map,today)
        watch_items=watches.enrich_for_view(watches.load(db),h.now(),board.get('day',''),board.get('issues'),root=root)
        watch_attention=sum(1 for w in watch_items if w.get('status')!='已结束' and w.get('needsAttention'))
        import approvals
        approval_view=approvals.view(db,h.now())
        return dict(**{k:v for k,v in board.items() if k not in ('calls','storeSeries')},calls=calls,rates=rates,
                    decisions=decisions,watches=watch_items,watchAttention=watch_attention,
                    approvals=approval_view['items'],approvalsSummary=approval_view,approvalsPending=approval_view['pending'],
                    today=today,health=read(db,'health',''),
                    notices=read(db,'notices',[])[-15:],storeStages=stages,storeAdvisor=advisor)
    require(owner,'仅限老板操作')
    if op=='设置门店阶段':
        scope=field(b,'scope',80)
        stage=field(b,'stage',24)
        require(scope in ix.STORES,'请选择有效门店')
        require(stage in store_advisor.STAGES,'请选择有效的门店经营阶段')
        until=(b.get('until') or '').strip()
        if until:
            require(len(until)==10 and date.fromisoformat(until).isoformat()==until,'截止日期格式应为 YYYY-MM-DD')
        note=(b.get('note') or '').strip()[:200]
        stages=read(db,'store-stages',{})
        if stage=='常规经营' and not note and not until:
            stages.pop(scope,None)
        else:
            stages[scope]=dict(stage=stage,until=until,note=note,updated=h.now())
        write(db,'store-stages',stages)
        return stages.get(scope,dict(stage='常规经营',until='',note=''))
    if op=='记录决策':
        scope=field(b,'scope',80)
        control=b.get('control','')
        start=field(b,'start',10)
        platform=field(b,'platform')
        metric=field(b,'metric')
        days=int(field(b,'days',1))
        title=field(b,'title',100)
        require(scope in ix.STORES and control in ['',*ix.STORES] and scope!=control,'请选择不同的门店')
        require(platform in (*ix.PLATFORMS,'双平台') and days in (1,3,5,7) and metric in ix.METRICS,'观察条件不正确')
        require(date.fromisoformat(start).isoformat()==start and ix.shift(today,-90)<=start<=ix.shift(today,90),'开始日须在今天前后 90 天内')
        require(not any((d['scope'],d['title'],d['start'])==(scope,title,start) for d in decisions),'已记录同名决策')
        d=dict(id='D'+secrets.token_hex(5).upper(),scope=scope,title=title,control=control,start=start,
               platform=platform,metric=metric,days=days,reason=field(b,'reason'),goal=field(b,'goal'),created=h.now())
        day=ix.shift(today,-1)
        d['result']=ix.evaluate(d,ix.read(root,day)[0],day)
        decisions.insert(0,d)
        write(db,'decisions',decisions)
        return d
    if op in ('复盘','沉淀经验'):
        if op=='复盘':
            d=next((d for d in decisions if d['id']==b.get('id')),None)
            require(d and not d.get('closed'),'决策已复盘或不存在')
            require(d['result']==b.get('result'),'效果数据已变化，请刷新')
            require(d['result']['end']<today,'观察期尚未结束')
            d.update(closed=h.now(),conclusion=field(b,'content'))
            write(db,'decisions',decisions)
            origin=d
        else:
            history=h.history(db,field(b,'id'))
            require(history and history[0]['status']=='已验收' and not h.tv.system(history[0]),'只能保存已完成的经营任务经验')
            origin=history[0]
        return h.change(db,dict(action='记忆',scope=origin['scope'],title='复盘 · '+origin['title'][:75]+' '+origin['id'],
                         category='经验',source=origin['id']+' · 老板确认',content=field(b,'content')),True)
    if op=='追踪异常':
        a=alert(board,b,h)
        return create_alert(db,a,h,False)
    if op=='设置费率':
        provider=field(b,'provider',80)
        require(provider in ('Codex','Antigravity'),'暂不支持该提供方')
        price=[ix.number(b.get(k)) for k in ('input','cache','output')]
        require(all(n is not None and 0<=n<=1000000 for n in price),'请输入有效人民币单价')
        rates[provider]=price
        write(db,'rates',rates)
        return rates
    if op=='模型分析':
        if 'profile' in b:
            s,p=field(b,'profile',80),field(b,'platform',30)
            require(s in ix.STORES and p in ix.PLATFORMS and board.get('day')==ix.shift(today,-1),'没有最新门店数据')
            a=dict(store=s,platform=p,title='门店快照',code='snapshot')
        else:
            a=alert(board,b,h)
        mode=field(b,'mode')
        require(mode in ('诊断','复核'),'请选择分析类型')
        require(general_quota_used(jobs,today)<GENERAL_DAILY_LIMIT,'今天已安排六次分析')
        ref=a['store']+' · '+a['platform']+' · '+a['title']
        require(not any(j['ref']==ref and j['day']==today and j['task']==mode for j in jobs),'本日该项已安排')
        channel=next(c for p in board['profiles'] if p['store']==a['store'] for c in p['channels'] if c['name']==a['platform'])
        # No text from user, platform or other model enters prompts.
        data={k:{m:v for m,v in channel[k].items() if type(v) in (float,int)} for k in ['day','week']}
        require(all(data[t].get('orders') is not None for t in ('day','week')),'同期订单不完整，暂不调用模型')
        data['code']=a['code']
        stages=read(db,'store-stages',{})
        paused_map=store_advisor.detect_paused_from_memories(h.latest(db),today)
        adv=store_advisor.build_view(board,stages,decisions,paused_map,today).get(a['store'],{})
        adv_ch=(adv.get('channels') or {}).get(a['platform']) or {}
        if adv_ch:
            k7=adv_ch.get('kpi') or {}
            data['stage']=adv.get('stage',{}).get('stage','常规经营')
            data['trend7']={k:k7.get(k) for k in ('ordersPct','roi','roiDelta','cpc','cpcPct','netProfit','orderConvDeltaPp','ticketPct') if k7.get(k) is not None}
            data['subsidy_high']=bool((adv_ch.get('activity') or {}).get('subsidyHigh'))
            data['promo_paused']=bool(adv_ch.get('paused'))
        provider='Codex' if mode=='诊断' else 'Antigravity'
        job=dict(id=secrets.token_hex(6),ref=ref,day=today,task=mode,provider=provider,status='排队中',data=data,created=h.now())
        write(db,'jobs',[job]+jobs)
        return job
    if op=='评价分析':
        job=next((j for j in jobs if j['id']==b.get('id')),None)
        require(job and job['status']=='已返回' and b.get('rating') in ('采用','未采用'),'没有对应结果')
        job['rating']=b['rating']
        write(db,'jobs',jobs)
        return job
    raise ValueError('未知操作')


def alert(board,b,h):
    for a in board.get('alerts',[]):
        if a==b.get('alert') and a['day']==ix.shift(h.now()[:10],-1):
            return a
    raise ValueError('诊断已变化，请刷新')


def execute(job,ai):
    ai.usage_sink=[]
    prompt=('只读分析脱敏门店聚合数字。禁止工具、文件、命令和外部操作。day为昨日，week为上周同日，trend7为近7天较前7天变化，stage为门店阶段（新店爬坡/冲量期允许短期让利换单量）。'
            'code为snapshot时做常规经营对比，否则指触发的规则，conversion为单日订单与下单率下降，orders为三天订单下滑，review为多条差评，profit为毛利为负，ticket为单均收入下滑。'
            '只有聚合快照，不推断因果。'+('结合订单趋势、推广ROI与活动力度，给出推广与活动改进方向。' if job['task']=='诊断' else '独立复核，找反例、数据缺口并校验推广/活动建议风险。')+
            '仅输出180字以内中文，不建议自动操作平台。'+json.dumps(job['data'],allow_nan=False))
    try:
        if job['task']=='故障独立复核':
            prompt=('只读故障复核，禁止工具、命令和外部操作。只提供核对步骤、恢复判据与停止条件，禁止请求验证码或重新提交。'
                    '无法确认现场时明确写待核实，120字内。'+json.dumps(job['data'],ensure_ascii=False))
        if job['task']=='稳定性评估':
            prompt=('仅分析七日匿名汇总。禁止调用工具或执行操作。失败记录含重试，后续成功不等于全部恢复。'
                    '给出一个最值得改进的环节、验证方法与下一版通过标准，少于180字。覆盖不足时说明限制。'
                    +json.dumps(job['data'],ensure_ascii=False))
        reply=ai.invoke(job['provider'],prompt,timeout=75).strip()
        if not reply:
            raise ValueError('empty')
        job.update(status='已返回',reply=reply[:1000])
    except Exception:
        job.update(status='未成功',reply='登录、额度或模型服务不可用，请参考原诊断。未自动重试。')
    job.update(ix.metering(ai.usage_sink))
