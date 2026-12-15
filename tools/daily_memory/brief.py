"""Read-only owner answers and a once-per-day private reminder."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import time
import memo
from memory import ROOT

DAY=dt.timedelta(days=1)
SCRIPTS=Path(__file__).resolve().parents[2]/"scripts"
sys.path.insert(0,str(SCRIPTS))


def clean(s):
    return re.sub(r"\s+"," ",str(s or "")).strip()


def date_of(text, base):
    match=re.search(r"(?:(20\d\d)[年-])?(\d{1,2})[月-](\d{1,2})[日号]?",text)
    if match:
        try:
            return dt.date(int(match[1] or base.year),int(match[2]),int(match[3]))
        except ValueError:
            return None
    for pattern,n in [('昨天|昨晚',-1),('后天',2),('明天|明早|明晚|明上午',1),('今天|今晚|今早',0)]:
        if re.search(pattern,text):
            return base+n*DAY
    return None


def terms(q):
    explicit=re.search(r'(?:查记忆|回忆|微信记录|极米记得)[：: ]+(.+)',q)
    if explicit:
        return [explicit[1].strip()]
    words=re.findall(r'(?:跟|和|给)(.{2,12}?)(?:谈|聊|说|约|定|报)',q)
    words+=re.findall('价格|报价|合同|供应商|答应|承诺|发票|还款|订票',q)
    return list(dict.fromkeys(words))


def wechat():
    with sqlite3.connect((ROOT/'inbox.db').as_uri()+'?mode=ro',uri=True) as db:
        for stamp,raw in db.execute('SELECT stamp,record FROM scans ORDER BY stamp DESC,rowid DESC LIMIT 60'):
            yield dt.date.fromisoformat(stamp[:10]),json.loads(raw)


def hub():
    return json.loads(subprocess.run([str(Path.home()/'bin/xiong-hub')],input='{"action":"列表"}',
        text=True,capture_output=True,timeout=4,check=True).stdout)


def answer(q,today):
    target=date_of(q,today) or today
    keys=terms(q)
    history=bool(keys or re.search('上次|之前|昨天.*说',q))
    days=(today-6*DAY,today)
    groups={}
    notes=[]
    seen=set()
    reminders=set()

    def add(group,text):
        text=clean(text)
        k=re.sub(r'\W','',text)
        if '提醒' in group or '极米待办' in group:
            key=re.sub(r'[^一-龥0-9]|提醒我|事项|设置|处理|问题|明天|上午|一个|待办|的','',text)
            if len(key)>=5 and any(key in prev or prev in key for prev in reminders):
                return
            if len(key)>=5:
                reminders.add(key)
        if not k or k in seen or re.search('验证码|密码|密钥|Bearer |https?://',text,re.I):
            return
        seen.add(k)
        groups.setdefault(group,[]).append(text[:100])

    def matches(s):
        return any(k in s for k in keys) if keys else bool(re.search('答应|承诺|价格|报价|约定',s))

    def clue(src,date,text):
        if history:
            if matches(text):
                add(src+'记录',f'{date:%m月%d日} {text}')
        elif date_of(text,date)==target and re.search('去|约|来|带|见|办|确认|安排|开会|提醒|交付|接|寄|联系|出发|赶|记得|答应',text):
            if re.search('取消|不用了|不去啦|已完成|快递|明天到[。？ ]*$|我操|你妈的|记得呀',text):
                return
            if re.search('提醒我|设置.{0,6}提醒|记得.{0,3}要',text):
                add(src+'明确提醒',text)
            else:
                add(src+'线索，待确认',f'{date:%m月%d日}说过「{text}」')

    try:
        latest=None
        summary_date=None
        for date,item in wechat():
            latest=latest or date
            summary=item['summary']
            if summary and summary_date is None:
                summary_date=date
                if not history and date>=today-3*DAY:
                    for x in summary.get('todos',[]):
                        task=clean(x.get('task'))
                        deadline=clean(x.get('deadline'))
                        when=date_of(deadline,date) or date_of(task,date)
                        if when==target or (not when and target==today):
                            add('微信待办' if when else '微信待核实进度',clean(x.get('source'))+' '+task)
                    if target==today:
                        for x in summary.get('replies',[]):
                            add('微信待核实进度','是否已回复'+clean(x.get('who'))+' '+clean(x.get('summary')))
            if history or (not summary_date and date>=today-DAY) or (target!=today and date>=today-DAY):
                for title,body in item['chats']:
                    for line in body.splitlines():
                        if history and matches(title):
                            if re.search('价格|报价|元|块钱|合同|约|答应',line):
                                add('微信记录',f'{date:%m月%d日} {title} {line}')
                        else:
                            clue('微信',date,line)
        notes.append('微信扫描至'+latest.strftime('%m月%d日') if latest else '暂无微信扫描')
        if summary_date and summary_date<today-3*DAY:
            notes.append('微信摘要已超过三天，未列为今日待办')
        if not summary_date or summary_date!=latest:
            notes.append('最新微信待办摘要未同步')
    except Exception:
        notes.append('微信未查全')

    try:
        tasks=hub()
        for x in tasks:
            if x.get('systemWork'):
                continue
            title=clean(x.get('scope'))+' '+clean(x.get('displayTitle') or x.get('title'))
            if history:
                if matches(title+clean(x.get('content'))) and x.get('status')!='已作废':
                    add('中枢记录',title+' '+clean(x.get('content')))
            elif x['kind']=='task' and x['status'] not in ('已验收','已取消','已归档','系统已完成'):
                when=date_of(x.get('title',''),dt.date.fromisoformat(x['time'][:10]))
                if when==target or (target==today and not when):
                    add('经营未结，非指定日期' if not when else '经营待办',clean(x.get('displayStatus') or x['status'])+' '+title)
    except Exception:
        notes.append('经营中枢未查全')

    def timeout(*args):
        raise TimeoutError()
    signal.signal(signal.SIGALRM,timeout)
    signal.alarm(18)
    try:
        h=memo.connect()
        if not history:
            for x in memo.fetch(h,'todos',*days):
                if x.get('done'):
                    continue
                due=x.get('due_at_ms')
                title=clean(x.get('title'))
                when=dt.datetime.fromtimestamp(int(due)/1000).date() if due else date_of(title,dt.date.fromisoformat(x['date']))
                if when==target or (not when and target==today):
                    add('极米待办' if when else '极米未定日期',title)
        word=keys[0] if keys else ('明天' if target>=today else '答应')
        queries=[('memories',keys[0] if keys else ''),('transcripts',word)]
        if not history:
            queries.extend([('transcripts','今天'),('transcripts','明早'),('transcripts','后天'),('transcripts',f'{target.day}号')])
        for scene,key in queries:
            start=today-30*DAY if history and key else days[0]
            for x in memo.fetch(h,scene,start,today,key):
                clue('极米',dt.date.fromisoformat(x['date']),clean(x.get('text')))
    except Exception:
        notes.append('极米未查全')
    finally:
        signal.alarm(0)
    out=['【记忆查询】' if history else f'【{target:%m月%d日}待办】']
    if not groups:
        out.append('已查到的资料中没有明确匹配项。')
    for name in sorted(groups,key=lambda n:0 if '提醒' in n or '极米待办' in n else 2 if '线索' in n else 1):
        items=groups[name]
        limit=10 if history or '线索' not in name else 3
        out.append(name+f'（{len(items)}）')
        out.extend('· '+v for v in items[:limit])
        if len(items)>limit:
            out.append(f'另有{len(items)-limit}条未展开')
    return '\n'.join(out)[:1550]+'\n'+'，'.join(notes)


def push(now):
    import ops_notify
    import ops_wechat
    if now.hour!=10 or now.minute>=15:
        return
    marker=ROOT/(now.date().isoformat()+'.state')
    if marker.exists():
        return
    text=answer('今天有什么待办',now.date())
    folder=ROOT/'private-receipts'
    with marker.open('x') as f:
        f.write('pending')
    for attempt in range(3):
        if ops_notify.private_todo(text,folder):
            break
        if attempt<2:
            time.sleep(45)
    else:
        marker.write_text('not queued')
        sys.exit(1)
    marker.write_text('submitted, receipt unknown')
    def receipt(body,channel,ok,status):
        if body==ops_notify.notify_text.clean(text):
            marker.write_text(status)
    for _ in range(12):
        time.sleep(5)
        ops_wechat.reconcile(folder,receipt,lambda *args:None)
        if not list(folder.glob('*.pending')):
            break



if __name__=='__main__':
    os.umask(0o077)
    now=dt.datetime.now()
    if sys.argv[1:]==['--send']:
        push(now)
    else:
        print(answer(sys.stdin.read().strip() if sys.argv[1:]==['ask'] else '今天有什么待办',now.date()))
