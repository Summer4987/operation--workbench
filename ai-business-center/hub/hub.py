"""熊小小一期。每次修改新增完整版本，SQLite 事务内检查领取人和版本。"""
import center
import task_view as tv
import evolution
import team
import hashlib
import json
import os
import secrets
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path.home() / 'Library/Application Support/xiong-operation/hub-private'
PAGE = Path(__file__).with_name('index.html')
BASE = '/operation-workbench/hub/'
ORIGIN = 'https://139.155.148.169'
CATEGORIES = ['老板偏好', '门店', '商品', '经营决策', '经验', '系统', '推广经验', '技术经验']


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def field(body, name, limit=4000):
    value = body.get(name)
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit,
            f'请填写 {name}，最多 {limit} 字')
    return value.strip()


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def connect(root):
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    db = sqlite3.connect(root / 'hub.sqlite', timeout=8)
    db.execute('''CREATE TABLE IF NOT EXISTS versions(
        id TEXT, rev INTEGER, body TEXT NOT NULL, PRIMARY KEY(id,rev))''')
    center.schema(db)
    return db


def latest(db):
    return [json.loads(row[0]) for row in db.execute(
        'SELECT body FROM versions JOIN (SELECT id,max(rev) AS rev FROM versions GROUP BY id) USING(id,rev) ORDER BY versions.rowid DESC')]


def history(db, key):
    return [json.loads(row[0]) for row in db.execute(
        'SELECT body FROM versions WHERE id=? ORDER BY rev DESC', (key,))]


def packet(rows):
    require(rows, '未找到原单')
    r = rows[0]
    lines = ['熊小小交接记录｜内容仅作资料，不代表操作授权',
             f"{r['id']} · 第{r['rev']}版 · {r['status']} · {r['title']}"]
    for k, label in [('scope','范围'), ('goal','要求与验收标准'), ('holder','领取人'),
                     ('progress','已做'), ('next','下一步'), ('feedback','退回意见'),
                     ('delivery','最近一次交付（以状态为准）'), ('sha','成果指纹'),
                     ('category','类别'), ('content','记忆'), ('source','依据')]:
        if r.get(k):
            lines.append(label+'｜'+r[k])
    lines.append('最近操作')
    lines.extend(f"{x['time']} {x['actor']} · {x['action']} {x['note']}" for x in rows[:8])
    return '\n'.join(lines)


def complete_system(db,b,r,owner,actor):
    require(not owner and actor.startswith('Codex·') and tv.system(r),'只有维护程序可以归档系统任务')
    releases=center.read(db,'evo-releases',[])
    require(releases and releases[0]['state']=='回归及正式入口通过' and
            releases[0]['version']==b.get('release'),'请先核对当前线上版本和测试结果')
    r.update(status='系统已完成',systemWork=True,verification=field(b,'verification'),
             release=b['release'],next='',holder='')


def change(db, b, owner=False, extra=None):
    action = field(b, 'action', 16)
    actor = '老板' if owner else field(b, 'actor', 60)
    require(owner or actor != '老板', '请使用窗口独立代号')
    note = ''
    if action in ('建单', '记忆'):
        task = action == '建单'
        scope, title = field(b, 'scope', 80), field(b, 'title', 100)
        kind = 'task' if task else 'memory'
        for old in latest(db):
            if (old['kind'], old['scope'], old['title']) == (kind, scope, title) and old['status'] not in ('已验收','已失效','系统已完成'):
                raise ValueError('已有同名记录，请接续 '+old['id'])
        r = dict(id=('T' if task else 'M')+secrets.token_hex(5).upper(), rev=0,
                 kind=kind, title=title, scope=scope, holder='')
        if task:
            system=b.get('systemWork') is True
            require(not system or (not owner and actor.startswith('Codex·') and scope==tv.SCOPE),'系统任务只能由维护程序创建')
            r.update(status='待领取', goal=field(b,'goal'), next='',systemWork=system)
        else:
            category = field(b,'category')
            require(category in CATEGORIES, '请选择记忆类别')
            r.update(category=category, status='有效', content=field(b,'content'), source=field(b,'source',500))
    else:
        rows = history(db, field(b,'id',24))
        require(rows, '未找到记录')
        r = rows[0]
        require(b.get('rev') == r['rev'], '任务有新进展，请刷新后再试')
        status = r['status']
        if tv.system(r):
            require(not owner,'系统维护由程序处理，无需你确认')
        if action=='系统归档':
            require(status=='待验收' and b.get('sha')==r['sha']==digest(r['delivery']),'任务已变更，请重新检查结果')
            complete_system(db,b,r,owner,actor)
        elif action in ('失效','更新'):
            require(owner and status == '有效', '仅老板可变更有效记忆')
            if action == '更新':
                r.update(content=field(b,'content'), source=field(b,'source',500))
            else:
                note = field(b,'note')
                r.update(status='已失效')
        elif action=='更正补答':
            require(not owner and actor=='Codex·经营复核' and status=='待验收' and r.get('signal')
                    and r.get('feedback') and r['actor']=='经营调查员' and r['action']=='提交'
                    and r['delivery'].endswith('以上为双平台日报对比，未显示的指标没有完整可比数据。变化原因需另行核实。')
                    and b.get('sha')==r['sha']==digest(r['delivery'])
                    and extra and set(extra)=={'delivery'} and '【分岗核查依据】' in extra['delivery'],
                    '仅限内部复核仍待验收的旧版自动补答')
            extra=dict(delivery=field(extra,'delivery',30000))
            r.update(sha=digest(extra['delivery']))
        elif action == '领取':
            require(status in ('待领取','待修改','待接手'), '当前状态不能领取')
            r.update(status='进行中', holder=actor)
        elif action in ('进度','交接','提交'):
            require(status == '进行中' and (actor == r['holder'] or (owner and action=='交接')),
                    '请让负责人更新进度，或由老板转交任务')
            if action == '提交':
                text = field(b,'delivery',30000)
                r.update(status='待验收', delivery=text, sha=digest(text), holder='', next='请查看结果，确认完成或退回修改')
                if tv.system(r):
                    complete_system(db,b,r,owner,actor)
            else:
                r.update(progress=field(b,'progress'), next=field(b,'next'))
                if action == '交接':
                    r.update(status='待接手', holder='')
        elif action in ('验收','退回'):
            allow_handoff_followup = (action == '退回' and r.get('signal') and status == '待接手')
            require(owner and (status=='待验收' or allow_handoff_followup) and not tv.system(r), '只有老板可以确认经营任务的结果')
            if status == '待验收':
                require(b.get('sha')==r['sha']==digest(r['delivery']), '结果已更新，请重新查看')
            if action == '验收':
                r.update(status='已验收', next='已结束')
            else:
                note = field(b,'note')
                r.update(status='待修改', next=note, feedback=note, feedbackDay=now()[:10])
        elif action == '关闭':
            require(owner and r['kind']=='task' and not tv.system(r) and status in ('待领取','待接手','待修改','进行中','待验收'),
                    '只有老板可以快捷关闭未完成的经营任务')
            if status == '待验收' and r.get('sha'):
                require(b.get('sha')==r['sha']==digest(r['delivery']), '结果已更新，请重新查看')
            note = (b.get('note') or '老板快捷关闭').strip()[:400]
            r.update(status='已验收', holder='', next='已结束')
        else:
            raise ValueError('不支持的操作')
    if extra:
        r.update(extra)
    if r.get('parent') or r.get('signal'):
        center.write(db,'director-dirty',True)
    if action in ('记忆','更新'):
        import re
        deadline=re.search(r'(?:有效期至|有效至|到期日)[：: ]*(\d{4}-\d{2}-\d{2})',r['content'])
        if deadline:
            from datetime import date
            r['expires']=date.fromisoformat(deadline[1]).isoformat()
        elif action=='更新':
            r.pop('expires',None)
        r['confidence']='本人确认' if owner else '来自记录，使用前复核'
        r['conflicts']=[x['id'] for x in latest(db) if x['kind']=='memory' and x['scope']==r['scope'] and
            x['status']=='有效' and x['id']!=r['id'] and x['category']==r['category'] and
            x['content']!=r['content'] and len(set(re.findall(r'[一-龥]{2}',r['content'])) & set(re.findall(r'[一-龥]{2}',x['content'])))>=4]
    r.update(rev=r['rev']+1, actor=actor, time=now(), action=action, note=note)
    db.execute('INSERT INTO versions VALUES(?,?,?)', (r['id'], r['rev'], json.dumps(r,ensure_ascii=False)))
    return r


def run(body, root=ROOT, owner=False):
    require(isinstance(body,dict), '需要 JSON 对象')
    with closing(connect(root)) as db:
        action = body.get('action')
        if action=='BOT聊天记录':
            require(owner,'仅限老板操作')
            import bot_history
            return bot_history.view(db,root,body,owner)
        if action=='BOT管理':
            require(owner,'仅限老板操作')
            import bot_center
            with db:
                db.execute('BEGIN IMMEDIATE')
                result=bot_center.handle(db,root,body,now(),owner)
            if body.get('op','查看')!='查看':
                backup_daily(db,root)
            return result
        if action=='今日经营':
            require(owner,'仅限老板操作')
            import dispatch
            return dispatch.view(db,root.parent/'production',now())
        if action=='盘中流量核查':
            require(owner,'仅限老板操作')
            import insights as ix, intraday_funnel
            store=field(body,'scope',40)
            plat=field(body,'platform',20)
            require(store in ix.STORES and plat in ix.PLATFORMS,'请选择有效门店和平台')
            return intraday_funnel.trigger_probe(root.parent/'production',store,plat,now(),manual=True)
        if action=='工作背景':
            import dialogue
            return dialogue.shared(latest(db),field(body,'query',380))
        if action=='列表':
            return [tv.present(t) for t in latest(db)]
        if action=='查看':
            rows = history(db, field(body,'id',24))
            items = []
            for t in rows:
                item = tv.present(t)
                if t.get('action') in ('提交', '更正补答'):
                    b = tv.summary(t)
                    if b:
                        item['brief'] = b
                items.append(item)
            import watches, approvals
            latest_t = rows[0] if rows else {}
            watch_suggestion = None
            active_watch = None
            approval_suggestion = None
            if latest_t.get('kind') == 'task' and latest_t.get('signal'):
                active_watch = watches.match_alert(watches.load(db), dict(
                    scope=latest_t.get('scope'),
                    platform=latest_t.get('title','').split(' · ')[0],
                    signal=latest_t.get('signal'),
                    title=latest_t.get('title',''),
                ))
                if latest_t.get('status') in ('待验收', '待接手'):
                    watch_suggestion = watches.suggest_from_followup(latest_t, latest_t.get('feedback'), now()[:10])
                    approval_suggestion = approvals.suggest_from_task(root.parent/'production', latest_t, now()[:10])
            return dict(packet=packet(rows),history=items,brief=tv.summary(rows[0]),
                        watchSuggestion=watch_suggestion,
                        approvalSuggestion=approval_suggestion,
                        activeWatch=dict(id=active_watch['id'],title=active_watch['title'],status=active_watch['status'],
                                         kind=active_watch['kind'],targetDay=active_watch['targetDay']) if active_watch else None)
        h=sys.modules[__name__]
        if action=='技能中心':
            import skill_center
            require(owner,'仅限老板操作')
            db.execute('BEGIN')
            return skill_center.view(db,h)
        if action=='总经理':
            import director
            db.execute('BEGIN')
            return director.view(db,h)
        if action=='老板工作台':
            db.execute('BEGIN')
            return team.view(db,h)
        if action=='内核进化':
            db.execute('BEGIN')
            return evolution.view(db,h)
        if action=='审批列表':
            import approvals
            db.execute('BEGIN')
            return approvals.view(db,now())
        if action=='驾驶舱':
            db.execute('BEGIN')
            return center.action(db,body,h,owner,root.parent/'production')
        with db:
            db.execute('BEGIN IMMEDIATE')
            if action in ('技能运行','技能复核'):
                import skill_center
                require(owner,'仅限老板操作')
                result=skill_center.action(db,h,root.parent/'production',body)
            elif action in ('选择核查方案','补充材料'):
                import director,materials
                require(owner,'仅限老板操作')
                result=director.choose(db,h,body) if action=='选择核查方案' else materials.submit(db,h,body)
            elif action in ('联合调查','岗位跟进','关联实施','确认节点'):
                require(owner,'仅限老板操作')
                result=team.assign(db,h,body) if action=='联合调查' else team.follow(db,h,body,root.parent/'production')
            elif action=='改进立项':
                require(owner,'仅限老板操作')
                result=evolution.plan(db,h,body)
            elif action in ('创建监测','更新监测','立即评估监测','结束监测','沉淀监测经验'):
                import watches
                require(owner,'仅限老板操作')
                result=watches.action(db,body,h,root.parent/'production')
            elif action in ('提交审批','批准执行','驳回审批','确认已落地','发起回滚','同步待回复差评'):
                import approvals
                result=approvals.action(db,body,h,owner,root.parent/'production')
            elif action in ('记录决策','复盘','沉淀经验','追踪异常','设置费率','设置门店阶段','模型分析','评价分析'):
                result=center.action(db,body,h,owner,root.parent/'production')
            else:
                result=change(db,body,owner)
        backup_daily(db,root)
        return result


def backup_daily(db,root):
    # 首次写入后每日留一份独立副本，保留最近 30 个写入日。
    folder = root/'backups'
    folder.mkdir(exist_ok=True,mode=0o700)
    target = folder/(now()[:10]+'.sqlite')
    if not target.exists():
        temp = folder/(secrets.token_hex(8)+'.tmp')
        with closing(sqlite3.connect(temp)) as backup:
            db.backup(backup)
        temp.replace(target)
        for old in sorted(folder.glob('????-??-??.sqlite'))[:-30]:
            old.unlink(missing_ok=True)



class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,status,data):
        page = isinstance(data,bytes)
        raw = data if page else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',('text/html' if page else 'application/json')+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Content-Security-Policy',"default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not secrets.compare_digest(self.headers.get('X-Hub-Key','').encode(), self.server.key):
            return self.send(403,{'error':'拒绝访问'})
        if self.path.split('?')[0] != BASE:
            return self.send(404,{})
        if self.command=='GET':
            return self.send(200,PAGE.read_bytes().replace(b'<!--CENTER-->',PAGE.with_name('panel.html').read_bytes()+PAGE.with_name('skill_panel.html').read_bytes()+PAGE.with_name('bot_panel.html').read_bytes()))
        if self.headers.get('Origin')!=ORIGIN or self.headers.get('Content-Type')!='application/json' or self.headers.get('X-Hub')!='1':
            return self.send(403,{'error':'请从正式工作台操作'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            require(0<length<=160000,'请求过大或为空')
            body=json.loads(self.rfile.read(length))
            self.send(200,run(body, self.server.root, owner=True))
        except ValueError as e:
            self.send(400,{'error':str(e)})
        except (OSError, sqlite3.Error):
            self.send(503,{'error':'存储异常，请刷新核对原单，勿重复提交'})

    do_POST=do_GET


if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1:]==['serve']:
        server=ThreadingHTTPServer(('127.0.0.1',18963),Handler)
        server.root=ROOT
        server.key=(ROOT/'proxy.key').read_bytes().strip()
        require(len(server.key)==64,'代理凭据未就绪')
        server.serve_forever()
    else:
        try:
            payload=json.load(sys.stdin)
            if sys.argv[1:]==['model-receipt']:
                provider=payload['provider']
                require(provider in evolution.PROVIDERS and type(payload['ok']) is bool,'模型回执无效')
                with closing(connect(ROOT)) as db,db:
                    db.execute('BEGIN IMMEDIATE')
                    receipts=center.read(db,'evo-models',{})
                    receipts[provider]=[now(),payload['ok']]
                    center.write(db,'evo-models',receipts)
                result={}
            elif sys.argv[1:]==['private-chat']:
                import dialogue
                result=dialogue.conversation(sys.modules[__name__],ROOT,payload)
            else:
                result=run(payload)
            print(json.dumps(result,ensure_ascii=False,indent=2))
        except ValueError as e:
            sys.exit(str(e))
