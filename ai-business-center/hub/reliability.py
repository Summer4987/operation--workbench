"""Local incident classification, follow-up and bounded model review."""
from collections import Counter
from datetime import datetime
import hashlib
import json
import center
import insights as ix

NAMES={'ops.morning_collection':'上午运营','ops.realtime_order_income':'实时采集',
       'growth.promo_budget':'推广预算','ops.inventory_warning_daily':'库存预警'}
GUIDE={'验证':'暂停受影响账号，由本人通过官方入口验证，不索取验证码',
       '超时':'先核实前次进程、账号排队和页面响应，再用获准的采集入口核验一次',
       '范围':'核对平台、绑定门店和全国范围，禁止用局部数据覆盖全量',
       '网络':'核对服务连通性和上次回执，提交状态不明不重发',
       '执行':'核对上游输入、步骤退出状态与最新完整结果，勿凭退出码重复提交'}

def classify(r):
    v=' '.join(str(r.get(k,'')) for k in ('message','failure_type')).lower()
    for name,terms in [('验证',('auth_block','验证码','滑块','重新登录','扫码','登录失效')),
                       ('范围',('门店范围','全国范围','门店切换')),('超时',('超时','timeout','timed out')),
                       ('网络',('network','网络','连接失败'))]:
        if any(t in v for t in terms):
            return name
    return '执行'

def incidents(events,day):
    valid={}
    for e in events:
        ts=str(e.get('created_at',''))[:19].replace('T',' ')
        if e.get('task_id') not in NAMES or e.get('status') not in ('success','failed') or not ix.shift(day,-29)<=ts[:10]<=day:
            continue
        try:
            datetime.strptime(ts,'%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
        valid[ts,e['task_id'],e['status'],str(e.get('step',''))]=e
    groups=[]
    pending={}
    for (ts,k,status,step),e in sorted(valid.items()):
        name=NAMES[k]
        slot='晚' if k=='growth.promo_budget' and ts[11:16]>='15:00' else '日'
        key=name,ts[:10],slot,step
        old=pending.get(key)
        if status=='success':
            if old:
                old['later']=ts
                old['minutes']=round((datetime.fromisoformat(ts)-datetime.fromisoformat(old['first'])).total_seconds()/60,1)
                pending.pop(key)
            continue
        if not old or (datetime.fromisoformat(ts)-datetime.fromisoformat(old['last'])).total_seconds()>1800:
            safe=step if 0<len(step)<32 and all(c.isalpha() or c in '/ ' for c in step) else '阶段未标明'
            old=dict(first=ts,name=name,step=safe,count=0,types=[],later='',minutes=None)
            groups.append(old)
            pending[key]=old
        reason=classify(e)
        if reason not in old['types']:
            old['types'].append(reason)
        old.update(last=ts,count=old['count']+1)
    return groups,len(valid),len({k[0][:10] for k in valid})

def queue(db,h,stamp,counts,source):
    jobs=center.read(db,'jobs',[])
    today=stamp[:10]
    if sum(j['day']==today for j in jobs)>=6 or any(j['ref']==source for j in jobs):
        return False
    jobs.insert(0,dict(id=hashlib.sha256(source.encode()).hexdigest()[:16],day=today,ref=source,
                       task='故障独立复核',status='排队中',provider='Antigravity',created=stamp,data=counts))
    center.write(db,'jobs',jobs)
    return True

def scan(db,h,root,stamp):
    today=stamp[:10]
    doc=ix.load(root/'outputs/task_runs/latest.json')
    events=doc.get('events',[])
    groups,total,coverage=incidents(events,today)
    recent=[x for x in groups if x['first'][:10]>=ix.shift(today,-6)]
    patterns=Counter((x['name'],category) for x in recent for category in x['types'])
    repeats=Counter((x['name'],x['step']) for x in recent)
    same=sum(1 for x in recent if x['count']>1 or repeats[x['name'],x['step']]>1)
    tasks=h.latest(db)
    links=[]
    for (name,category),n in patterns.most_common():
        if n<2 or category=='验证' or not any(x['name']==name and category in x['types'] and (x['count']>1 or repeats[name,x['step']]>1) for x in recent):
            continue
        tag='故障-'+name+category
        t=next((t for t in tasks if t.get('fault')==tag),None)
        last=max(x['last'] for x in recent if x['name']==name and category in x['types'])
        if t and t['status']=='系统已完成' and t['time'][:19].replace('T',' ')>=last:
            continue
        if not t or t['status']=='系统已完成':
            t=h.change(db,dict(action='建单',scope='内核改进',actor='技术值守',title=name+' · '+category+'重复故障核查',
                        goal=f'近七天 {n} 组，最近 {last}。'+GUIDE[category]+'。核查同类事件是否同因，先复现并加回归，再走主分支上线与正式验证，比较前后各七日。'),
                        extra=dict(improvement=tag+today,fault=tag,role='技术值守'))
        links.append(dict(id=t['id'],title=t['title'],count=n,status=t['status']))
    state=ix.load(root/'outputs/ai_watch/auto_state.json')
    if state.get('day')!=today:
        state={}
    releases=center.read(db,'evo-releases',[])
    release=next((r for r in releases if r['state']=='回归及正式入口通过'),None)
    split=release['installed'][:19].replace('T',' ') if release else ''
    def window(start,end):
        selected=[e for e in events if start<=str(e.get('created_at',''))[:19].replace('T',' ')<end]
        items,count,days=incidents(selected,today)
        return dict(days=days,total=count,failed=sum(x['count'] for x in items),groups=len(items))
    comparison={}
    if split:
        comparison=dict(day=split,before=window(ix.shift(split[:10],-7)+split[10:],split),after=window(split,ix.shift(split[:10],7)+split[10:]))
    locks=[]
    for label,path in [('AI 值守','ai_watch/lock'),('总部浏览器','eleme_browser_lock/9222.lock'),('推广浏览器','eleme_browser_lock/9223.lock')]:
        if (root/'outputs'/path).exists():
            locks.append(label)
    for name in ('eleme','meituan'):
        if ix.load(root/'outputs/platform_auth_guard'/(name+'.json')).get('status')=='blocked':
            locks.append(('美团' if name=='meituan' else '淘宝闪购')+'待本人验证')
    running=[NAMES[k] for k,r in doc.get('tasks',{}).items() if k in NAMES and r.get('status')=='running']
    for item in groups:
        item['plan']='。'.join(GUIDE[c] for c in item['types'])
    closed=[x['minutes'] for x in groups if x['minutes'] is not None]
    return dict(repeated=same,weekGroups=len(recent),events=total,days=coverage,groups=len(groups),closed=len(closed),failed=sum(x['count'] for x in groups),
                minutes=round(sum(closed)/len(closed),1) if closed else None,history=groups[::-1][:35],links=links,
                comparison=comparison,locks=locks,running=running,repairs=state.get('recovery_stats',{}))

def finish_review(db,h,job):
    if job['task']!='故障独立复核':
        return
    if job['status']!='已返回':
        job['reply']='备用复核未取得结论，请核对现场与最后成功记录。'
    center.write(db,'fault-review',dict(day=job['day'],reply=job['reply'],status=job['status']))
    if job['ref'].startswith('值守复核 '):
        center.write(db,'fault-notice',dict(id=job['id'],status='待发送',day=job['day'],family=job['data'].get('任务','定时任务')))

def notify(db,h,send):
    with db:
        db.execute('BEGIN IMMEDIATE')
        n=center.read(db,'fault-notice',{})
        if n.get('status')!='待发送' or n['day']!=h.now()[:10]:
            return
        n.update(status='发送待核实')
        center.write(db,'fault-notice',n)
    if send('【技术值守】'+n['family']+'尚未确认恢复。请在总经理页核对独立复核结果，未重复提交。\n'+h.now()[:16].replace('T',' ')):
        with db:
            center.write(db,'fault-notice',dict(n,status='已送达接口'))

def fallback(db,h,root,stamp):
    state=ix.load(root/'outputs/ai_watch/auto_state.json')
    done=center.read(db,'fault-seen',[])
    for f in state.get('fallback',[]):
        if f['ref'] in done or f['day']!=stamp[:10] or f['category'] not in GUIDE or f['category']=='验证':
            continue
        if not queue(db,h,stamp,{'故障类别':f['category'],'任务':f['name'],'处理阶段':f['stage'],'次数':1},'值守复核 '+f['ref']):
            center.write(db,'fault-notice',dict(status='待发送',family=f['name'],day=f['day'],id=f['ref']))
            center.write(db,'fault-review',dict(day=f['day'],reply='当日分析额度已用完，未重复调用。'+GUIDE[f['category']],status='需人工核查'))
        center.write(db,'fault-seen',([f['ref']]+done)[:60])
        break
