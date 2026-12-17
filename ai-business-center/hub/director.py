"""Serial evidence queue and owner decisions. No platform or financial writes."""
from collections import Counter
from datetime import datetime,timedelta,date
import json
import activity_audit
import center
import evidence
import insights as ix
import materials
import reliability
import schedule
import store_advisor
import team

from skill_center import catalog,sweep

def options(jobs):
    known={x['skill']:x['status']=='通过' for x in jobs}
    picks=[('查可售商品、库存和起送条件','恢复下单转化','核查，无新增投放','低','menu-audit'),
           ('核对主餐组合与成交价格','减少主力商品流失','核对规格和优惠承担','中','dish-sales'),
           ('复核同餐推广与进店','找出消耗变化时段','维持当前授权范围','低','promo-roi')]
    return [dict(title=a,benefit=b,cost=c,risk=d,skill=e,ready=known.get(e,False)) for a,b,c,d,e in picks]

def check(jobs):
    seen=set()
    for j in jobs:
        if j['skill'] in seen or any(k not in seen for k in j['depends']) or not j['detail'] or not j['source']:
            raise ValueError('核查步骤或证据有缺口')
        seen.add(j['skill'])
    return sum(j['status']=='通过' for j in jobs)

def brief(x):
    blocked=[j['title'] for j in x['jobs'] if j['status']!='通过']
    return f"{x['store']}{x['platform']} · {x['day']}，已核实 {x['passed']}/{len(x['jobs'])} 项。"+('仍需核实'+'、'.join(blocked)+'。' if blocked else '证据已齐，原因仍需验证。')

def process_followups(db,h,plans,records):
    for task in records.values():
        if task.get('status') not in ('待领取','待接手') or not task.get('role') or not task.get('parent'):
            continue
        plan=plans.get(task['parent'])
        if task['status']=='待接手' and not task.get('autoReview'):
            continue
        if not plan or task['scope']!=plan['store']:
            continue
        jobs=[j for j in plan['jobs'] if task['role'] in (j['role'],'总经理') and (not task.get('requested') or j['skill'] in task['requested'])]
        if not jobs:
            continue
        summary='\n'.join(j['title']+' · '+j['status']+' · '+j['detail'] for j in jobs)
        if task.get('progress')==summary:
            continue
        actor='本机核查·'+task['role']
        t=h.change(db,dict(action='领取',actor=actor,id=task['id'],rev=task['rev']))
        ready=all(j['status']=='通过' for j in jobs)
        h.change(db,dict(action='提交' if ready else '交接',actor=actor,id=t['id'],rev=t['rev'],
                         delivery=brief(plan)+'\n'+summary,progress=summary,next='补齐材料后系统自动重查，不重复建单'),extra=dict(autoReview=True))

def refresh(db,h,root,stamp):
    records={t['id']:t for t in h.latest(db) if t['kind']=='task'}
    day=ix.shift(stamp[:10],-1)
    board=center.read(db,'board',{})
    inputs=center.read(db,'materials',{})
    prev=center.read(db,'director',{})
    rows,issues=ix.read(root,day)
    full=board.get('day')==day and not board.get('issues') and not issues
    available=day if full else prev.get('dataDay',ix.shift(day,-1))
    # Preserve an independent read-only analysis of lower-priority signals. No extra tickets or model calls.
    minor=[]
    if full:
        for a in board['alerts']:
            if a['priority']>=2:
                continue
            jobs=evidence.investigate(root,a['store'],a['platform'],a['day'],rows,inputs)
            minor.append(dict(store=a['store'],platform=a['platform'],reason=a['evidence'],jobs=[
                j for j in jobs if j['skill'] in ('ticket-change','dish-sales','promo-stack')]))
    else:
        minor=prev.get('minor',[])
    plans={}
    work=center.read(db,'manager',{})
    targets={k:dict(day=c['day'],store=c['scope'],platform=c['platform'],priority=1)
             for k,c in center.read(db,'team-cases',{}).items()}
    targets.update(work)
    for k,w in sorted(targets.items(),key=lambda t:(-t[1]['priority'],t[1]['day'])):
        t=records.get(k)
        if not t or w['day']<ix.shift(day,-30) or w['store'] not in ix.STORES or w['platform'] not in ix.PLATFORMS:
            continue
        last=prev.get('plans',{}).get(k,{})
        d=w['day']
        when=last.get('created',stamp) if last.get('day')==d else stamp
        deadline=(datetime.fromisoformat(when)+timedelta(hours=1)).isoformat(timespec='seconds')
        jobs=evidence.investigate(root,w['store'],w['platform'],d,rows,inputs)
        passed=check(jobs)
        for j in jobs:
            old=next((x for x in last.get('jobs',[]) if x['skill']==j['skill'] and last.get('day')==d),{})
            same=old.get('detail')==j['detail'] and old.get('status')==j['status']
            j.update(at=old['at'] if same else stamp,attempts=old.get('attempts',0)+int(not same or j['status']!='通过'),
                     next='完成' if j['status']=='通过' else '下轮重查' if stamp<deadline else '已催办，等待补证')
        version=h.digest(json.dumps([d,[(x['skill'],x['status'],x['detail']) for x in jobs]],ensure_ascii=False))
        plans[k]=dict(id=k,store=w['store'],platform=w['platform'],day=d,created=when,due=deadline,priority=w['priority'],
                      passed=passed,jobs=jobs,options=options(jobs),version=version,checked=stamp,
                      overdue=stamp>=deadline and passed<len(jobs),status='证据齐全' if passed==len(jobs) else '需补证')
    process_followups(db,h,plans,records)
    sweep(db,h,root,plans,rows,stamp)
    accounts=materials.compute(root,available,rows,inputs)
    health=reliability.scan(db,h,root,stamp)
    grouped=Counter(x['role'] for v in plans.values() for x in v['jobs'] if x['status']!='通过')
    decision=center.read(db,'selections',{})
    pending=[k for k in plans if k not in decision and records[k]['status'] in ('待验收','已验收')]
    reminders=center.read(db,'reminders',{})
    for k in team.overdue([t for t in records.values() if not h.tv.system(t)],stamp)+[k for k,v in plans.items() if v['overdue']]:
        if reminders.get(k,{}).get('day')!=stamp[:10]:
            reminders[k]=dict(day=stamp[:10],count=reminders.get(k,{}).get('count',0)+1,at=stamp)
    center.write(db,'reminders',reminders)
    center.write(db,'director',dict(minor=minor,dataDay=available,current=full,stamp=stamp,plans=plans,accounts=accounts,health=health,
                 activityAudit=activity_audit.overview(root),
                 gaps=dict(grouped),pending=pending,reminders={k:r for k,r in reminders.items() if r['day']==stamp[:10]}))
    center.write(db,'director-dirty',False)
    center.write(db,'director-error','')

def tick(db,h,root,force=False):
    stamp=h.now()
    last=center.read(db,'director',{}).get('stamp')
    if not force and not center.read(db,'director-error','') and not center.read(db,'director-dirty') and last and last[:10]==stamp[:10] and datetime.fromisoformat(stamp)-datetime.fromisoformat(last)<timedelta(minutes=15):
        return
    with db:
        db.execute('BEGIN IMMEDIATE')
        refresh(db,h,root,stamp)

def choose(db,h,b):
    k=h.field(b,'id',24)
    t=h.history(db,k)
    plan=center.read(db,'director',{}).get('plans',{}).get(k)
    h.require(plan and t and t[0]['rev']==b.get('rev') and t[0]['status'] in ('待验收','已验收') and
              b.get('version')==plan['version'],'调查已更新，请重新核对')
    selected=center.read(db,'selections',{})
    h.require(k not in selected,'已安排，请查看原单')
    option=next((o for o in plan['options'] if o['title']==b.get('option')),None)
    h.require(option,'请选择方案')
    task=h.change(db,dict(action='建单',scope=plan['store'],title=plan['platform']+' · '+option['title']+' '+k,
                     goal=brief(plan)+' 仅核查方案。经独立授权实际调整后登记日期、措施和验证证据，不得凭本单操作平台。'),True,
                     extra=dict(parent=k,requested=[option['skill']],role={'menu-audit':'产品经理','dish-sales':'产品经理','promo-roi':'推广经理'}[option['skill']]))
    selected[k]=dict(task=task['id'],at=h.now(),version=plan['version'],title=option['title'],goal=h.field(b,'goal',400))
    center.write(db,'selections',selected)
    center.write(db,'director-dirty',True)
    return task

def score(db,h):
    now=h.now()[:10]
    records=h.latest(db)
    tasks=[t for t in records if t['kind']=='task' and not h.tv.system(t)]
    calls=[j for j in center.read(db,'jobs',[])+center.read(db,'board',{}).get('calls',[]) if j['day'][:7]==now[:7]]
    center.budget(calls,center.read(db,'rates',{}))
    rated=[j for j in calls if j.get('rating')]
    dec=center.read(db,'decisions',[])
    watch_list=center.read(db,'watches',[])
    approval_list=center.read(db,'approvals',[])
    experiences=sum(r.get('kind')=='memory' and r.get('status')=='有效' and r.get('category') in ('经验','推广经验','经营决策') for r in records)
    return dict(accepted=sum(t['status']=='已验收' for t in tasks),investigations=sum(bool(t.get('signal')) for t in tasks),
                adopted=sum(j['rating']=='采用' for j in rated),rated=len(rated),closed=sum(bool(d.get('closed')) for d in dec),
                decisions=len(dec),watchesActive=sum(w.get('status')!='已结束' for w in watch_list),
                watchesReady=sum(w.get('status')=='待看结论' for w in watch_list),
                watchesClosed=sum(w.get('status')=='已结束' for w in watch_list),
                watchesLearned=sum(bool(w.get('memoryId')) for w in watch_list),
                approvalsPending=sum(a.get('status')=='待审批' for a in approval_list),
                approvalsManual=sum(a.get('status') in ('待人工核实','已批准·待受控落位') for a in approval_list),
                approvalsVerified=sum(a.get('status')=='已核实生效' for a in approval_list),
                approvalsTotal=len(approval_list),
                experiences=experiences,
                owner=sum(t['status'] in ('待验收','待修改') for t in tasks),
                estimate=round(sum(j.get('cost',0) for j in calls),4),unknown=sum('cost' not in j for j in calls))

def view(db,h):
    data=center.read(db,'director',{})
    cases=center.read(db,'team-cases',{})
    records={t['id']:t for t in h.latest(db)}
    selected=center.read(db,'selections',{})
    for k,p in data.get('plans',{}).items():
        t=records.get(k,{})
        p.update(rev=t.get('rev'),state=t.get('status'),decision=cases.get(k,{}).get('decision'),selection=selected.get(k))
        if p['selection']:
            p['selection']['status']=records.get(p['selection']['task'],{}).get('status')
    data['queue']=[]
    data['services']=schedule.services(h.ROOT.parent/'production',h.now()) if db.execute('PRAGMA database_list').fetchone()[2]==str(h.ROOT/'hub.sqlite') else []
    overdue=team.overdue([v for v in records.values() if v['kind']=='task' and not h.tv.system(v)],h.now())
    for v in records.values():
        if h.tv.deferred(v) or v['kind']!='task' or v['status'] in ('已验收','系统已完成'):
            continue
        system=h.tv.system(v)
        role=v['holder'] or ('技术值守' if system else v.get('role') or ('财务助手' if any(x in v['title'] for x in ('财务','对账','净利')) else '运营经理'))
        limit=1 if v.get('signal') and v['status'] in ('待领取','进行中') else {'待验收':48,'待接手':12}.get(v['status'],24)
        due=(datetime.fromisoformat(v['time'])+timedelta(hours=limit)).isoformat(timespec='minutes')
        data['queue'].append(dict(id=v['id'],role=role,title=h.tv.name(v),scope=v['scope'],state=h.tv.label(v),due=due,
                   priority=1 if v['id'] in overdue else 2 if v.get('signal') else 3,
                   dependency=v.get('parent') or ('本人核验' if v['status']=='待验收' else '补齐数据' if v['status']=='待接手' else '岗位核查')))
    data['queue'].sort(key=lambda x:(x['priority'],x['due']))
    if data.get('dataDay')!=ix.shift(h.now()[:10],-1):
        data['current']=False
    data['outcomes']=[]
    for k,c in cases.items():
        if k not in data.get('plans',{}):
            continue
        for node in c.get('checks',[]):
            if node['status']=='观察中':
                continue
            data['outcomes'].append(dict(scope=c['scope'],platform=c['platform'],id=k,
                mode='实施观察' if c.get('decision') else '自然观察',**node))
    data.update(score=score(db,h),error=center.read(db,'director-error',''),skills=catalog(),templates=materials.TEMPLATES,
                version=center.read(db,'materials-version',0),review=center.read(db,'fault-review',{}))
    if data.get('activityAudit'):
        store_advisor.attach_activity_metrics(data['activityAudit'],center.read(db,'board',{}))
    return data
