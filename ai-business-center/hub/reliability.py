"""Local incident classification, follow-up and bounded model review."""
from collections import Counter
from datetime import datetime
import hashlib
import subprocess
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
    if center.general_quota_used(jobs,today)>=center.GENERAL_DAILY_LIMIT or any(j['ref']==source for j in jobs):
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
    linked={x['id'] for x in links}
    for t in tasks:
        if t.get('repair') and t['status']!='系统已完成' and t['id'] not in linked:
            links.append(dict(id=t['id'],title=t['title'],count=1,status=t['status']))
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


# Only local, fixed wording can enter a group message. Model output stays private.
IMPACT={
    '淘宝闪购调价':'实际推广出价可能仍沿用上餐价格，请立即核对点金后台与本餐回读',
    '上午运营':'上午运营部分步骤未确认完成，请以上次核实结果为准',
    '私聊值守':'本次报修尚未解决，具体业务范围请看私聊回复',
    '实时采集':'本轮单量和收入未核实，请先看上次成功时间',
    '推广预算':'晚餐预算是否生效待核实，暂勿重复提交',
    '库存预警':'本轮缺货提醒可能不完整，请先核对库存',
    '美团推广 ROI 采集':'美团推广回报数据可能滞后',
    '淘宝闪购推广回报采集':'淘宝闪购推广回报数据可能滞后',
    '订单毛利统计':'当天毛利尚未核实，暂勿据此判断盈亏',
    '推广时段汇总':'本餐推广消耗汇总可能不完整',
    '美团登录到期检查':'账号到期提醒可能遗漏，请留意登录状态',
}
ALIASES={'实时单量和营业额采集':'实时采集','晚间推广预算':'推广预算','每日库存预警':'库存预警'}
CAUSE={
    '错列':('页面字段疑似跨行或错列，数据校验未通过','核对原始行和字段对应关系，修复读取逻辑并复测'),
    '范围':('门店范围未通过核对','核对门店选择和完整名单'),
    '结构':('页面结构可能已变化','核实页面变化并修复采集规则'),
    '程序':('值守发现程序异常','复现异常，修复程序并回归测试'),
    '数据':('结果未通过完整性校验','核实缺失数据和校验规则'),
    '网络':('服务连接异常','核查连接和上次操作回执'),
    '超时':('任务未在规定时间内返回','核查排队情况及前次执行结果'),
    '执行':('值守未能确认执行结果，具体原因待查','核对最后成功记录，复现故障并修复'),
}
STAGES={'主模型不可用':'值守模型不可用','次数已用完':'今日自动值守次数已用完','超时':'值守超时'}


def repair(db,h,f,stamp):
    name=ALIASES.get(f['name'],f['name'])
    if name not in IMPACT:
        name='定时任务'
    clue=f.get('clue') if f.get('clue') in CAUSE else f['category']
    reason,action=CAUSE.get(clue,CAUSE['执行'])
    stage=STAGES.get(f.get('stage'))
    if stage:
        reason=stage+'，'+reason
    impact=IMPACT.get(name,'本轮结果待核实')
    platform=f.get('platform') if f.get('platform') in ('美团','淘宝闪购') and name in ('实时采集','推广预算','上午运营') else ''
    category=clue if clue in GUIDE else '执行'
    tag='故障-'+name+category
    key=tag+'-'+platform+clue
    task=next((t for t in h.latest(db) if t.get('fault')==tag and t.get('repair')==key
               and t['status'] not in ('系统已完成','已验收')),None)
    label='美团推广回报采集' if name=='美团推广 ROI 采集' else platform+name
    title=label+' · '+clue+'故障技术修复'
    goal=f'{reason}。影响：{impact}。请{action}。核实业务结果与正式入口后归档。禁止重复提交或变更经营设置。'
    if not task:
        task=h.change(db,dict(action='建单',scope='内核改进',actor='技术值守',title=title,goal=goal),
                      extra=dict(improvement=key+stamp[:10],fault=tag,repair=key,role='技术值守',systemWork=True))
    text=(f'【技术值守】{label}未确认恢复，已登记技术修复单。\n'
          f'原因：{reason}。\n影响：{impact}。\n'
          f'下一步：待技术人员{action}，核验后结单。可在系统记录查看，无需重复操作。\n'
          f'时间：{stamp[:16].replace("T"," ")}')
    return task,text


def notify(db,h,send):
    # Reserve each attempt before I/O. A crash or an unknown receipt never causes a resend.
    for item in center.read(db,'repair-notices',[]):
        if item['status']!='待发送':
            continue
        with db:
            db.execute('BEGIN IMMEDIATE')
            notices=center.read(db,'repair-notices',[])
            entry=next((n for n in notices if n['ref']==item['ref'] and n['status']=='待发送'),None)
            if not entry:
                continue
            entry['status']='发送待核实'
            center.write(db,'repair-notices',notices)
        try:
            accepted=send(entry['text'])
        except (OSError,TimeoutError,subprocess.TimeoutExpired):
            continue
        if accepted:
            with db:
                db.execute('BEGIN IMMEDIATE')
                notices=center.read(db,'repair-notices',[])
                for n in notices:
                    if n['ref']==item['ref']:
                        n['status']='已送达接口'
                center.write(db,'repair-notices',notices)


def reports(root,stamp):
    state=ix.load(root/'outputs/ai_watch/auto_state.json')
    days=(stamp[:10],ix.shift(stamp[:10],-1))
    for f in state.get('fallback',[]):
        if f.get('day') in days and f.get('category') in GUIDE and f['category']!='验证':
            yield f
    directory=root/'outputs/ai_watch/repairs'
    for day in days:
        for path in directory.glob(day+'-??????-*.txt'):
            mode=path.stem.split('-')[-1]
            if mode not in ('morning','chat'):
                continue
            try:
                line=path.read_text().strip()
            except (OSError,UnicodeError):
                continue
            clue=line.removeprefix('技术未恢复：')
            if clue not in CAUSE or line==clue:
                continue
            yield dict(ref=path.stem,day=day,category=clue if clue in GUIDE else '执行',clue=clue,
                       name='上午运营' if mode=='morning' else '私聊值守',stage='现场未核实恢复',local=True)


def fallback(db,h,root,stamp):
    done=center.read(db,'fault-seen',[])
    notices=center.read(db,'repair-notices',[])
    for f in reports(root,stamp):
        if f['ref'] in done:
            continue
        task,text=repair(db,h,f,stamp)
        # Same unresolved issue gets one alert per day, even if it is retried.
        duplicate=any(n['task']==task['id'] and n['day']==f['day'] for n in notices)
        done.insert(0,f['ref'])
        if duplicate:
            continue
        notices.append(dict(ref=f['ref'],task=task['id'],day=f['day'],text=text,
                            status='已由值守处理' if f.get('direct') else '待发送'))
        center.write(db,'director-dirty',True)
        if f.get('local'):
            continue
        name=f['name'] if f['name'] in IMPACT or f['name'] in ALIASES else '定时任务'
        stage=f.get('stage') if f.get('stage') in STAGES else '现场未核实恢复'
        if not queue(db,h,stamp,{'故障类别':f['category'],'任务':name,'处理阶段':stage,'次数':1},'值守复核 '+f['ref']):
            center.write(db,'fault-review',dict(day=f['day'],reply='当日分析额度已用完，未重复调用。'+GUIDE[f['category']],status='需人工核查'))
    if done!=center.read(db,'fault-seen',[]):
        center.write(db,'fault-seen',done[:100])
        center.write(db,'repair-notices',[n for n in notices if n['status']=='待发送' or n['day']>=ix.shift(stamp[:10],-30)])
