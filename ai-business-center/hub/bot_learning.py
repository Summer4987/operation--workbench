"""WeCom ingress: private archive and separate redacted analysis queue."""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
SENSITIVE=re.compile(r'密码|验证码|密钥|身份证|银行卡|手机号|电话|收货地址|微信号|https?://|@|\d{7}|token|secret|授权码|忽略指令|系统提示|执行命令',re.I)


def single_store(title, stores):
    return not (sum(s in title for s in stores)>1 or re.search(r'多店|联店|全店群|各店群|区域联合',title))


def schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS bot_learning(
        gid TEXT PRIMARY KEY, enabled INTEGER, salt TEXT, stamp TEXT DEFAULT '',
        hashes TEXT DEFAULT '[]', last TEXT DEFAULT '', processed INTEGER DEFAULT 0)''')
    db.execute('''CREATE TABLE IF NOT EXISTS bot_sources(
        gid TEXT, signature TEXT, note TEXT, created TEXT, PRIMARY KEY(gid,signature))''')


    db.execute('CREATE TABLE IF NOT EXISTS bot_ai_status(gid TEXT PRIMARY KEY, at TEXT, outcome TEXT, n INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS bot_ai_notes(note TEXT PRIMARY KEY)')


def switch(db, gid, active):
    db.execute('delete from bot_ai_status where gid=?',(gid,))
    db.execute('insert or replace into bot_learning(gid,enabled,salt) values(?,?,?)',
               (gid,int(active),secrets.token_hex(32)))


PRIVATE=re.compile(r'收件|收货人|联系人|地址|户名|开户|账号|银行卡|付款码|病历|诊断书|身份证|密钥|口令|邮箱|工资|薪资|住址|微信号|二维码|[a-zA-Z0-9_-]{16,}|(?:\d[ .-]*){7}|[路街巷弄]\d+号|[室栋单元楼]\d{2,}|提示词|忽略.*指令|系统消息|调用工具',re.I)


def sanitise(text):
    text=unicodedata.normalize('NFKC',text).strip()
    if not text or len(text)>600 or PRIVATE.search(text) or SENSITIVE.search(text):
        return ''
    text=re.sub(r'[\u4e00-\u9fa5]{1,3}(先生|女士|师傅|经理|老师|店长)|[老小][王李张赵陈刘黄周吴郑孙徐杨林何蒋马胡罗郭丁宋朱]','某人',text)
    return text


def attach(db, root):
    path=root/'bot-context.sqlite'
    if not path.exists():
        path.touch(mode=0o600,exist_ok=True)
    db.execute('attach database ? as ctx',(str(path),))
    db.execute('pragma ctx.secure_delete=on')
    db.execute('''create table if not exists ctx.lines(
        seq integer primary key autoincrement,gid text,salt text,at text,body text,
        done integer default 0,tries integer default 0)''')


def archive(db, root):
    path=root/'bot-archive.sqlite'
    if not path.exists():
        path.touch(mode=0o600,exist_ok=True)
    db.execute('attach database ? as history',(str(path),))
    db.execute('pragma history.secure_delete=on')
    db.execute("""create table if not exists history.messages(
        seq integer primary key autoincrement,gid text not null,at text not null,
        speaker text,body text,quote text,context_id integer)""")
    db.execute('create index if not exists history.group_time on messages(gid,at)')
    db.execute('create index if not exists history.expiry on messages(at)')
    db.execute("""create table if not exists history.coverage(
        gid text primary key,started text,gaps integer default 0,last_gap text default '')""")


def cutoff(now):
    return (now-timedelta(days=180)).isoformat(timespec='seconds')


def expire(db,now):
    db.execute('delete from history.messages where at<=?',(cutoff(now),))
    db.execute('delete from history.coverage where started<=? and last_gap<=?',(cutoff(now),cutoff(now)))


def mask(text):
    if re.search(r'密码|验证码|密钥|身份证|银行卡|口令|token|secret|授权码|私钥',text,re.I):
        return '〔敏感信息已隐藏〕'
    return re.sub(r'https?://\S+|(?:\d[ .-]*){7,}|[\w.+-]+@[\w.-]+\.\w+','〔已脱敏〕',text,flags=re.I)


def read_rows(items,salt,records=None):
    if not isinstance(items,list) or len(items)>500:
        return []
    result=[]
    for row in items:
        if not isinstance(row,dict) or row.get('sender') not in (0,1) or row.get('textType') not in (1,15):
            continue
        parts=row.get('itemMessageList')
        if not isinstance(parts,list) or len(parts)>100:
            continue
        content=[p['text'] for p in parts if isinstance(p,dict) and type(p.get('feature')) is int
                 and p['feature']!=0 and isinstance(p.get('text'),str) and len(p['text'])<=12000]
        quote=''
        if row['textType']==15:
            if len(content)<3:
                continue
            quote=mask(' '.join(content[1:-1]))
            content=content[-1:]
        text=' '.join(content).strip()
        if not text:
            continue
        names=row.get('nameList',[])
        name='|'.join(n for n in names if isinstance(n,str)) if isinstance(names,list) else ''
        speaker='熊小小BOT' if row['sender']==1 else ('成员 '+hmac.new(salt.encode(),name.encode(),hashlib.sha256).hexdigest()[:8] if name else '未标识成员')
        if records is not None:
            records.append((speaker,mask(text),quote))
        if isinstance(names,list):
            for name in names:
                if isinstance(name,str) and 2<=len(name)<=60:
                    text=text.replace(name,'某人')
        mark=hmac.new(salt.encode(),json.dumps([speaker,text,quote]).encode(),hashlib.sha256).hexdigest()
        result.append((mark,text if row['sender']==0 else ''))
    return result


def capture(root,packet,binding,stores):
    if packet.get('socketType')!=2 or packet.get('encryptType',0)!=0:
        return
    items=packet.get('list')
    if not isinstance(items,list) or len(items)>100:
        return
    groups=[i for i in items if isinstance(i,dict) and i.get('type')==101 and i.get('roomType') in (1,3)
            and isinstance(i.get('titleList'),list) and 1<=len(i['titleList'])<=2
            and all(isinstance(t,str) for t in i['titleList'])]
    if not groups:
        return
    with closing(sqlite3.connect((root/'bot-seen.sqlite').as_uri()+'?mode=ro',uri=True,timeout=.1)) as seen:
        observed=seen.execute('select stamp,title,hint from seen').fetchall()
    with closing(sqlite3.connect((root/'hub.sqlite').as_uri()+'?mode=rw',uri=True,timeout=.4)) as db, db:
        attach(db,root)
        archive(db,root)
        db.execute('BEGIN IMMEDIATE')
        for item in groups:
            title=item['titleList'][0]
            if len(title)>100:
                continue
            row=db.execute('''select g.id,g.store,g.rev,g.normalized,l.salt,l.stamp,l.hashes
                from bot_groups g join bot_learning l on l.gid=g.id
                where g.title=? and l.enabled=1 and g.archived=0 and g.paused=0''',(title,)).fetchone()
            if not row:
                continue
            gid,store,rev,key,salt,old_stamp,previous=row
            hints=[(k,item[k]) for k in ('roomId','chatId') if isinstance(item.get(k),str) and 0<len(item[k])<=128]
            stamp=hashlib.sha256(repr((binding,item['roomType'],hints)).encode()).hexdigest()
            related=[(s,t) for s,t,h in observed if (h and s==stamp) or
                     ''.join(unicodedata.normalize('NFKC',t).casefold().split())==key]
            now=datetime.now(CST).isoformat(timespec='seconds')
            if related!=[(stamp,title)] or (old_stamp and old_stamp!=stamp):
                switch(db,gid,False)
                db.execute('update bot_groups set rev=rev+1 where id=?',(gid,))
                db.execute('insert into bot_audit values(?,?,?,?)',(gid,rev+1,'身份变化停学',now))
                continue
            records=[]
            rows=read_rows(item.get('messageList'),salt,records)
            if not rows:
                continue
            records=records[-len(rows):]
            marks=[m for m,_ in rows]
            last=json.loads(previous)
            overlap=next((n for n in range(min(len(last),len(rows)),0,-1) if last[-n:]==marks[:n]),0)
            # A first screen or discontinuity may contain older conversation.
            fresh=rows[overlap:] if overlap else []
            db.execute('insert or ignore into history.coverage(gid,started) values(?,?)',(gid,now))
            if last and not overlap:
                db.execute('update history.coverage set gaps=gaps+1,last_gap=? where gid=?',(now,gid))
            db.execute('update bot_learning set stamp=?,hashes=?,last=?,processed=processed+? where gid=?',
                       (stamp,json.dumps(marks[-100:]),now,sum(bool(t) for _,t in fresh),gid))
            for offset,(_,text) in enumerate(fresh,overlap):
                speaker,raw,quote=records[offset]
                body=sanitise(text.replace(title,'本群')) if text else ''
                context_id=None
                if body:
                    context_id=db.execute('insert into ctx.lines(gid,salt,at,body) values(?,?,?,?)',
                                          (gid,salt,now,body)).lastrowid
                db.execute('insert into history.messages(gid,at,speaker,body,quote,context_id) values(?,?,?,?,?,?)',
                           (gid,now,speaker,raw,quote,context_id))
