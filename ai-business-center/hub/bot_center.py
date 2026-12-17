"""Owner-only register. No group principal, chat history or model has access."""
import bot_learning as learning
import secrets
import sqlite3
import time
import unicodedata
import re
from contextlib import closing
from datetime import date, datetime
from insights import STORES
from promotion import DIRECT

KINDS = ('直营店', '加盟店', '供应商', '其他')
OPS = ('开启静默学习','停止静默学习','登记','暂停','恢复','允许记录','关闭记录','添加','修改','确认','删除','归档')


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def title_key(title):
    return ''.join(unicodedata.normalize('NFKC', title).casefold().split())


def text(b, key, size):
    s = b.get(key)
    check(isinstance(s, str) and 0 < len(s.strip()) <= size and
          not any(unicodedata.category(ch) in ('Cc','Cf') for ch in s), '请核对文字长度及特殊字符')
    return s.strip()


def sightings(root):
    path = root/'bot-seen.sqlite'
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        rows = db.execute('select stamp,title,hint,at from seen where at>=? order by at desc',
                          (time.time()-30*86400,)).fetchall()
    names, hints = {}, {}
    for stamp, name, hint, _ in rows:
        names.setdefault(title_key(name), set()).add((stamp,name))
        if hint:
            hints.setdefault(stamp,set()).add(name)
    return [dict(title=name, last=datetime.fromtimestamp(at).strftime('%m-%d %H:%M'),
                 conflict=len(names[title_key(name)])>1 or len(hints.get(stamp,()))>1,
                 hint=bool(hint)) for stamp,name,hint,at in rows]


def schema(db):
    learning.schema(db)
    db.execute('CREATE TABLE IF NOT EXISTS bot_multi(gid TEXT PRIMARY KEY)')
    db.execute('''CREATE TABLE IF NOT EXISTS bot_groups(
        id TEXT PRIMARY KEY,title TEXT,normalized TEXT,kind TEXT,store TEXT,
        rev INTEGER DEFAULT 1,paused INTEGER DEFAULT 0,writable INTEGER DEFAULT 0,
        archived INTEGER DEFAULT 0)''')
    db.execute('''CREATE TABLE IF NOT EXISTS bot_notes(
        id TEXT PRIMARY KEY,gid TEXT,body TEXT,until_day TEXT,confirmed INTEGER,updated TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS bot_audit(
        gid TEXT,rev INTEGER,op TEXT,at TEXT,PRIMARY KEY(gid,rev))''')


def write(db, b, op, now, seen):
    if op == '登记':
        title = text(b,'title',100)
        key = title_key(title)
        kind, store = b.get('kind'), b.get('store','')
        check(kind in KINDS, '请选择群类型')
        check(store in STORES if kind in KINDS[:2] else store=='', '请核对门店归属')
        if store:
            check((store in DIRECT)==(kind=='直营店'), '门店类型与总部档案不符')
        check(not any(x['conflict'] and title_key(x['title'])==key for x in seen),'身份线索冲突，请先核对群名')
        check(not db.execute('select 1 from bot_groups where normalized=? and archived=0',(key,)).fetchone(),
              '同名档案已存在，不能重复绑定')
        gid = secrets.token_hex(12)
        db.execute('insert into bot_groups(id,title,normalized,kind,store) values(?,?,?,?,?)',
                   (gid,title,key,kind,store))
        if b.get('multiStore'):
            db.execute('insert into bot_multi values(?)',(gid,))
        learning.switch(db,gid,learning.eligible(title,STORES) and not b.get('multiStore'))
        rev = 1
    else:
        gid = text(b,'id',24)
        row = db.execute('select rev,paused,writable,normalized from bot_groups where id=? and archived=0',(gid,)).fetchone()
        check(row and type(b.get('rev')) is int and row[0]==b['rev'], '档案已变动，请刷新核对')
        rev, paused, writable, key = row
        conflict = any(x['conflict'] and title_key(x['title'])==key for x in seen)
        if op not in ('停止静默学习','暂停','关闭记录','删除','归档'):
            check(not conflict, '群身份存在冲突，已锁定')
            check(not paused or op=='恢复', '档案已暂停')
        if op in ('暂停','归档'):
            learning.switch(db,gid,False)
        if op in ('开启静默学习','停止静默学习'):
            title=db.execute('select title from bot_groups where id=?',(gid,)).fetchone()[0]
            if op=='开启静默学习':
                check(learning.eligible(title,STORES) and not db.execute('select 1 from bot_multi where gid=?',(gid,)).fetchone(), '多店群不参与学习')
            learning.switch(db,gid,op=='开启静默学习')
        elif op in ('暂停','恢复','允许记录','关闭记录','归档'):
            if op in ('暂停','恢复'):
                paused = int(op=='暂停')
            if op != '恢复':
                writable = int(op=='允许记录')
            db.execute('update bot_groups set paused=?,writable=?,archived=? where id=?',
                       (paused,writable,int(op=='归档'),gid))
        else:
            check(writable or op=='删除' or (op=='确认' and db.execute('select 1 from bot_sources where gid=? and note=?',(gid,text(b,'note',24))).fetchone()), '先允许老板手工记录')
            if op in ('添加','修改'):
                body = text(b,'body',500)
                check(not re.search(r'密码|验证码|密钥|身份证|1[3-9]\d{9}|token\s*[:=]',body,re.I),
                      '请移除凭据或个人信息')
                until = b.get('until','')
                check(isinstance(until,str) and (not until or
                      (re.fullmatch(r'\d{4}-\d{2}-\d{2}',until) and until>=now[:10])), '有效期不能早于今天')
                if until:
                    date.fromisoformat(until)
            if op=='添加':
                db.execute('insert into bot_notes values(?,?,?,?,0,?)',(secrets.token_hex(12),gid,body,until,now))
            else:
                note = text(b,'note',24)
                where = ' where gid=? and id=?'
                if op=='删除':
                    result=db.execute('delete from bot_notes'+where,(gid,note))
                elif op=='修改':
                    result=db.execute('update bot_notes set body=?,until_day=?,confirmed=0,updated=?'+where,
                                      (body,until,now,gid,note))
                else:
                    result=db.execute("update bot_notes set confirmed=1,updated=?"+where+
                                      " and (until_day='' or until_day>=?)",(now,gid,note,now[:10]))
                check(result.rowcount==1,'本群没有对应的有效记录')
        rev += 1
        db.execute('update bot_groups set rev=? where id=?',(rev,gid))
    db.execute('insert into bot_audit values(?,?,?,?)',(gid,rev,op,now))
    return gid


def handle(db, root, b, now, owner):
    check(owner,'仅限老板操作')
    op=b.get('op','查看')
    check(op in OPS+('查看',),'不支持该操作')
    seen=sightings(root)
    schema(db)
    gid=write(db,b,op,now,seen) if op!='查看' else b.get('id','')
    groups=[]
    for i,title,key,kind,store,rev,paused,writable,archived in db.execute('select * from bot_groups order by rowid desc'):
        conflict=any(x['conflict'] and title_key(x['title'])==key for x in seen)
        state=db.execute('select enabled,last,processed from bot_learning where gid=?',(i,)).fetchone() or (0,'',0)
        eligible=learning.eligible(title,STORES) and not db.execute('select 1 from bot_multi where gid=?',(i,)).fetchone()
        groups.append(dict(learning=bool(state[0] and eligible and not (conflict or paused or archived)),
                           eligible=eligible,last=state[1],processed=state[2],id=i,title=title,kind=kind,store=store,rev=rev,paused=paused,
                           writable=writable,archived=archived,conflict=conflict))
    check(not gid or any(g['id']==gid for g in groups),'没有该档案')
    auto=dict(db.execute('select note,created from bot_sources where gid=?',(gid,)))
    notes=[dict(auto=auto.get(i,''),id=i,body=s,until=u,confirmed=c,updated=t,expired=bool(u and u<now[:10]))
           for i,s,u,c,t in db.execute('select id,body,until_day,confirmed,updated from bot_notes where gid=? order by updated desc',(gid,))]
    audit=[dict(op=o,time=t) for o,t in db.execute('select op,at from bot_audit where gid=? order by rev desc limit 30',(gid,))]
    return dict(groups=groups,selected=gid,notes=notes,audit=audit,seen=seen,stores=STORES,direct=sorted(DIRECT),kinds=KINDS)
