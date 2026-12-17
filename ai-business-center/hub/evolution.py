"""Owner-only local learning. No generated code, platform writes or automatic policy changes."""
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta
from difflib import SequenceMatcher
from pathlib import Path
import hashlib
import json
import re

import center
import insights as ix

PROJECT=Path(__file__).resolve().parents[2]
LABELS={'ops.morning_collection':'上午运营','ops.realtime_order_income':'实时采集',
        'growth.promo_budget':'推广预算','ops.inventory_warning_daily':'库存预警'}
PROVIDERS=('Codex','DeepSeek','Antigravity')


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def simplify(text):
    return re.sub(r'[\W_\d]+','',text.lower())


def expired(content,day):
    match=re.search(r'(?:有效期至|截止到?|到期日|有效至|截至)[：: ]*(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})',content)
    if not match:
        return False
    try:
        return date(*map(int,match.groups())).isoformat()<day
    except ValueError:
        return False


def skills(project=PROJECT,installed=None):
    source=project/'ops-skills'
    installed=installed or Path.home()/'.codex/skills'
    folders=sorted((source/'skills').glob('*/SKILL.md'))
    bad=[]
    try:
        catalogue=json.loads((source/'index.html').read_text().split('const data=',1)[1].split(',get=s=>',1)[0])
        names={s['name'] for s in catalogue}
        if names!={f.parent.name for f in folders}:
            bad.append('目录不一致')
    except (OSError,ValueError,IndexError,KeyError):
        bad.append('目录无法核对')
    for f in folders:
        name=f.parent.name
        try:
            text=f.read_text()
            if ('## 执行边界' not in text or '## 处理步骤' not in text or
                not (f.parent/'agents/openai.yaml').is_file() or
                not (installed/name/'SKILL.md').is_file()):
                bad.append(name)
        except (OSError,ValueError):
            bad.append(name)
    return dict(total=len(folders),bad=bad)


def archive(db,doc,stamp):
    """Keep just terminal-event identities, timestamps and status. Never store logs."""
    book=center.read(db,'evo-ledger',{})
    day=stamp[:10]
    cutoff=ix.shift(day,-35)
    book={k:v for k,v in book.items() if k>=cutoff}
    for e in doc.get('events',[]):
        ts=str(e.get('created_at',''))[:19].replace('T',' ')
        if len(ts)!=19 or not cutoff<=ts[:10]<=day or e.get('status') not in ('success','failed'):
            continue
        name=LABELS.get(e.get('task_id'),'其他运营任务')
        identity=key(str(e.get('task_id'))+ts+e['status']+str(e.get('step','')))
        book.setdefault(ts[:10],{})[identity]=[ts,name,e['status']]
    center.write(db,'evo-ledger',book)
    return book


def suggested_experience(t):
    lines=[s.strip() for s in t.get('delivery','').splitlines() if s.strip()]
    evidence=next((s for s in lines if any(w in s for w in ('建议','注意','应当','核对','需要','避免'))),lines[0] if lines else '')
    return (f"适用范围：{t['scope']}，{t['title']}。\n"
            f"处理结果：{evidence[:300]}\n"
            "复用前核对日期、门店范围与证据是否仍然成立。请补充例外和复查标准。")


def snapshot(db,h,stamp,skill,doc):
    day=stamp[:10]
    records=[t for t in h.latest(db) if not h.tv.system(t)]
    tasks=[t for t in records if t['kind']=='task']
    memories=[t for t in records if t['kind']=='memory' and t['status']=='有效']
    suggestions=[]
    checks=[]
    def issue(group,title,evidence,plan,ids=()):
        suggestions.append(dict(key=key(group+title+'|'.join(sorted(ids))),group=group,title=title,
                                evidence=evidence,plan=plan,ids=list(ids)))
    def check(name,state,detail):
        checks.append(dict(name=name,state=state,detail=detail))
    for i,m in enumerate(memories):
        if expired(m['content'],day):
            issue('记忆','核对已到期的规则',m['title'],'检查有效期，确认后更新或标为失效。',[m['id']])
        for n in memories[:i]:
            if m['scope']!=n['scope'] or m['category']!=n['category']:
                continue
            a,b=[simplify(re.sub('不允许|不得|禁止|不再|不要|不','',r['content']))[:350] for r in (m,n)]
            if len(a)>=4 and len(b)>=4 and SequenceMatcher(None,a,b).ratio()>=.8:
                label='可能重复' if m['content']==n['content'] else '可能冲突'
                issue('记忆','核对'+label+'的记忆',m['scope']+'，两条有效记录内容相近。','核对数字、否定词、来源和生效日，再决定保留哪条。',[m['id'],n['id']])
    check('经营记忆','待核对' if suggestions else '正常',f'{len(memories)} 条有效记录，{len(suggestions)} 处需核对。按明确到期日和同范围相似文本筛查。')
    pending=defaultdict(list)
    for t in tasks:
        if t['status']!='已验收':
            pending[t['scope'],simplify(t['title'])].append(t)
    duplicates=0
    for (scope,title),group in pending.items():
        if title and len(group)>1:
            duplicates+=1
            issue('任务','核对重复待办',scope+'，同主题未结单 '+str(len(group))+' 张。','保留一张主单，核对旧任务进度后决定如何处理。',[t['id'] for t in group])
    check('任务去重','待核对' if duplicates else '正常',f'{duplicates} 组同范围、同主题未结单。')
    check('技能目录','待核对' if not skill['total'] or skill['bad'] else '正常',
          f"核对 {skill['total']} 项的结构、目录和安装入口。"+'、'.join(skill['bad'][:10]))
    if skill['bad']:
        issue('技能','修复技能目录或安装缺口','、'.join(skill['bad'][:10]),'先比对版本和独立改动，再做离线测试，禁止直接覆盖。')
    if not doc.get('events'):
        check('任务账本','缺数据','没有可读的运行事件，不能判定零失败。')
    else:
        age=ix.shift(day,-1)
        last=str(doc['events'][-1].get('created_at',''))[:16]
        check('任务账本','正常' if last[:10]>=age else '待核对','最近记录 '+last)
    board=center.read(db,'board',{})
    health=center.read(db,'health','')
    stale=not board.get('updated') or datetime.fromisoformat(stamp)-datetime.fromisoformat(board['updated'])>timedelta(minutes=75)
    check('经营巡检','待核对' if stale or health or board.get('issues') else '正常',
          health or '；'.join(board.get('issues',[])) or '最近更新 '+board.get('updated','暂无')[:16].replace('T',' '))
    jobs=center.read(db,'jobs',[])
    probes=center.read(db,'evo-models',{})
    for provider in PROVIDERS:
        signals=[(j['created'],j['status']=='已返回') for j in jobs if j.get('provider')==provider and j.get('created') and j['status'] not in ('排队中','分析中')]
        if provider in probes:
            signals.append(tuple(probes[provider]))
        if not signals:
            check(provider,'未验证','尚无可用调用回执，未额外调用模型。')
            continue
        at,ok=max(signals)
        state='未验证' if at[:10]<ix.shift(day,-6) else '正常' if ok else '待核对'
        check(provider,state,'最近一次有记录的调用 '+at[:16].replace('T',' ')+(' 成功' if ok else ' 未成功')+'，不代表实时可用。')
    unknown=sum(n['status']=='发送待核实' for n in center.read(db,'notices',[]))
    check('调查通知','待核对' if unknown else '正常',f'{unknown} 批发送回执待核实，不自动重发。')
    return checks,suggestions


def report(db,h,stamp,days,book,checks,issues):
    end=stamp[:10]
    start=ix.shift(end,1-days)
    since=ix.shift(start,-1)+' 22:00:00'
    until=min(end+' 22:00:00',stamp[:19].replace('T',' '))
    entries=[v for events in book.values() for v in events.values() if since<=v[0]<until]
    entries.sort()
    count=Counter(name for _,name,status in entries if status=='failed')
    failures=[]
    proposals=list(issues)
    def propose(group,title,evidence,plan,ids=()):
        proposals.append(dict(key=key(group+title+''.join(sorted(ids))),group=group,title=title,evidence=evidence,plan=plan,ids=list(ids)))
    for name,n in count.most_common():
        last=next(x for x in reversed(entries) if x[1]==name)
        state='后续有成功记录' if last[2]=='success' and name!='其他运营任务' else '待核实'
        failures.append(dict(name=name,count=n,state=state,last=last[0][:16]))
        if n>=2 or state=='待核实':
            propose('运行',name+'失败排查',f'{n} 条失败事件，{state}。','对照失败时段、重试和成功记录，区分同一次重试和独立故障。')
    events=[json.loads(x[0]) for x in db.execute("SELECT body FROM versions WHERE replace(substr(json_extract(body,'$.time'),1,19),'T',' ')>=? AND replace(substr(json_extract(body,'$.time'),1,19),'T',' ')<?",(since,until))]
    tasks=[r for r in events if r['kind']=='task' and not h.tv.system(r)]
    # Investigation follow-up chat threads reuse action=='退回' on signal tasks; track them separately from real rejections.
    returned=Counter(t['id'] for t in tasks if t['action']=='退回' and not t.get('signal'))
    followups=sum(t['action']=='退回' and bool(t.get('signal')) for t in tasks)
    titles={t['id']:t['title'] for t in tasks}
    for tid,n in returned.items():
        if n>=2:
            propose('技能','写清楚任务怎样才算完成',titles[tid]+f'，被退回 {n} 次。','对照每次退回意见，整理交付前自检清单，并判断是否需更新对应技能。',[tid])
    manual=defaultdict(set)
    for t in tasks:
        if t['action'] in ('领取','提交') and not t.get('signal') and not t.get('improvement'):
            manual[simplify(t['title'])].add(t['id'])
    for topic,ids in manual.items():
        if len(topic)>=3 and len(ids)>=2:
            propose('自动化','评估自动化：'+topic[:42],f'有 {len(ids)} 张同主题单由人工或窗口处理。','对比输入与输出，先设计只读试跑，核实节省时间与误判风险。',sorted(ids))
    jobs=[j for j in center.read(db,'jobs',[]) if since<=(j.get('created') or j.get('day',''))[:19].replace('T',' ')<until and j['status'] in ('未成功','中断，未重试')]
    if jobs:
        propose('模型','核对模型调用失败',f'{len(jobs)} 次未成功或中断。','核对登录、额度和返回格式，不自动重试。')
    accepted=[r for r in tasks if r['action']=='验收']
    if accepted:
        propose('经验','记下这次有效的做法',f'{len(accepted)} 项经营任务已完成。','在经验草稿中选择值得复用的做法，补齐适用条件和例外。',[r['id'] for r in accepted])
    if not proposals:
        propose('抽查','检查下一次任务结果','暂时没有发现需要改进的地方。','选一张新交付，核对数据来源、日期与实际成果是否一致。')
    return dict(start=since[:16],end=until[:16],stamp=stamp,first=entries[0][0][:16] if entries else '',
                covered=len({ix.shift(v[0][:10],int(v[0][11:16]>='22:00')) for v in entries}),days=days,failed=sum(count.values()),
                failures=failures,delivered=sum(t['action']=='提交' for t in tasks),accepted=len(accepted),
                returned=sum(returned.values()),followups=followups,repeated=sum(n>=2 for n in returned.values()),
                modelFailures=len(jobs),proposals=proposals,checks=checks)


def summary(r):
    title='内核每日复盘' if r['days']==1 else '内核每周升级建议'
    intro=f"【{title}】{r['start']} 至 {r['end']}，运行账本有记录 {r['covered']} 天。"
    extra_f=f"，工作室追问 {r['followups']} 次" if r.get('followups') else ''
    line=f"经营任务提交 {r['delivered']} 次，确认完成 {r['accepted']} 项，退回 {r['returned']} 次{extra_f}。"
    line+=f"账本记录 {r['failed']} 条失败事件。" if r['covered'] else '账本缺数据。'
    parts=[f"{x['name']} {x['count']} 条，{x['state']}" for x in r['failures'][:4]]
    # No task titles, memory content, paths, commands or raw model replies in notifications.
    hints={'技能':'完善技能自检','自动化':'评估重复操作自动化','任务':'核对重复待办','记忆':'检查规则冲突或到期',
           '模型':'核实模型连接','经验':'审核经验草稿','运行':'排查反复失败的环节','抽查':'抽查交付质量'}
    plans=list(dict.fromkeys(hints[p['group']] for p in r['proposals']))
    return '\n'.join([intro,line]+parts+['建议'+'、'.join(plans)+'。请在经营中枢的「持续进化」查看依据并决定是否立项。',r['stamp'][:16].replace('T',' ')])


def scan(db,h,root,stamp,send,force=False,inventory=None):
    last=center.read(db,'evo-stamp','')
    day=stamp[:10]
    evening=stamp[11:16]>='22:00'
    cutoff=day if evening else ix.shift(day,-1)
    # Never send a report for a period before installation.
    first=last[:10] or day
    due=cutoff>=first and center.read(db,'evo-closed','')<cutoff
    if not (force or due or not last or last[:10]!=day or datetime.fromisoformat(stamp)-datetime.fromisoformat(last)>=timedelta(minutes=30)):
        return
    doc=ix.load(root/'outputs/task_runs/latest.json')
    inventory=inventory or skills()
    with db:
        db.execute('BEGIN IMMEDIATE')
        book=archive(db,doc,stamp)
        checks,issues=snapshot(db,h,stamp,inventory,doc)
        daily=report(db,h,stamp,1,book,checks,issues)
        week=report(db,h,stamp,7,book,checks,issues)
        center.write(db,'evo-live',dict(daily=daily,week=week))
        center.write(db,'evo-stamp',stamp)
        center.write(db,'evo-error','')
        # Bootstrap weekly stability evaluation if >=3 days of ledger exist and none ran in the last 7 days.
        if week['covered']>=3:
            existing_jobs=center.read(db,'jobs',[])
            if not any(j.get('task')=='稳定性评估' and j.get('day','')>=ix.shift(day,-6) for j in existing_jobs):
                queue_review(db,h,week,stamp,day)
        if not due or center.read(db,'evo-closed','')>=cutoff:
            return
        center.write(db,'evo-closed',cutoff)
        history=center.read(db,'evo-history',[])
        if cutoff!=day:
            closed=cutoff+'T22:00:00+08:00'
            daily=report(db,h,closed,1,book,checks,issues)
            week=report(db,h,closed,7,book,checks,issues)
        history.insert(0,daily)
        sunday=date.fromisoformat(cutoff).weekday()==6
        if sunday:
            history.insert(0,week)
            center.write(db,'evo-notice',dict(day=cutoff,status='发送待核实'))
            queue_review(db,h,week,stamp,cutoff)
        center.write(db,'evo-history',history[:105])
    if sunday:
        day=cutoff
        try:
            ok=send(summary(week))
        except Exception:
            ok=False
        with db:
            center.write(db,'evo-notice',dict(day=day,status='已送达接口' if ok else '发送待核实'))


def view(db,h):
    import watches
    records=[t for t in h.latest(db) if not h.tv.system(t)]
    learned={m.get('source','').split(' ')[0] for m in records if m['kind']=='memory'}
    watch_drafts=[
        dict(id=w['id'],kind='watch',title=f"监测观察 · {w['scope']} · {w['title']}",scope=w['scope'],
             status=w.get('status',''),text=watches.build_experience_draft(w))
        for w in watches.load(db)
        if (w.get('status') in ('待看结论','已结束') or w.get('summary',{}).get('conclusion'))
        and not w.get('memoryId') and w['id'] not in learned
    ]
    task_drafts=[dict(id=t['id'],kind='task',title=t['title'],scope=t['scope'],text=suggested_experience(t))
                 for t in records if t['status']=='已验收' and t.get('delivery') and t['id'] not in learned]
    drafts=watch_drafts+task_drafts
    live=center.read(db,'evo-live',{})
    history=center.read(db,'evo-history',[])
    system_ids={t['id'] for t in h.latest(db) if h.tv.system(t)}
    for r in [*live.values(),*history]:
        r['proposals']=[p for p in r['proposals'] if not system_ids.intersection(p['ids'])]
    return dict(stability=next((j for j in center.read(db,'jobs',[]) if j['task']=='稳定性评估'),{}),**live,drafts=drafts,history=history,
                notice=center.read(db,'evo-notice',{}),error=center.read(db,'evo-error',''),
                releases=center.read(db,'evo-releases',[]),links={t['improvement']:t['id'] for t in records if t.get('improvement')})


def plan(db,h,b):
    k=h.field(b,'key',30)
    for t in h.latest(db):
        if t.get('improvement')==k:
            return t
    data=center.read(db,'evo-live',{})
    for r in list(data.values())+center.read(db,'evo-history',[]):
        for p in r['proposals']:
            if p['key']==k:
                return h.change(db,dict(action='建单',scope='内核改进',title=p['title'][:82]+' '+k[:5],
                    goal=r['end']+' '+p['evidence']+' '+p['plan']+' 只写改进办法和检查步骤，先不改系统。'),True,extra={'improvement':k})
    raise ValueError('建议已更新，请刷新后再试')


def queue_review(db,h,week,stamp,cutoff):
    jobs=center.read(db,'jobs',[])
    ref='稳定性评估 · '+cutoff
    if any(j['ref']==ref for j in jobs):
        return
    today=stamp[:10]
    data={'有记录天数':week['covered'],'失败记录':week['failed'],'模型失败':week['modelFailures'],
          '重复退回':week['repeated'],'待核实类别':sum(x['state']=='待核实' for x in week['failures']),
          '各类别失败次数':sorted([x['count'] for x in week['failures']],reverse=True)}
    if center.general_quota_used(jobs,today)>=center.GENERAL_DAILY_LIMIT:
        center.write(db,'review-deferred',[week,cutoff])
        return
    job=dict(id=key(ref),ref=ref,day=today,task='稳定性评估',provider='Codex',status='排队中',data=data,created=stamp)
    center.write(db,'jobs',[job]+jobs)
    center.write(db,'review-deferred',None)


def release_plan(db,h,job):
    if job['task']!='稳定性评估':
        return
    if any(t.get('improvement')==job['id'] for t in h.latest(db)):
        return
    h.change(db,dict(action='建单',actor='技术值守',scope='内核改进',title=job['ref']+' · 版本核查',
        goal='核对本周失败记录、修复证据和已验证主分支版本。模型建议仅供核查。'+job['reply']+
        ' 对比升级前后同类失败率。经开发测试、主分支发布和正式入口回归后记录版本。值守不直接改代码或配置。'),
        extra=dict(improvement=job['id'],role='技术值守'))
