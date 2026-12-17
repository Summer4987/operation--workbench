"""Local, bounded extraction. No network, prompts, transcripts or sender names."""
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
RULES = (
    ('施工影响','施工|修路|封路|围挡|道路封闭'),
    ('设备故障','故障|坏了|坏掉|无法启动|不制冷|漏水|停电|停水|断网'),
    ('缺货','售罄|卖完|缺货|断货|没货|库存不足|用完了'),
    ('配送异常','漏发|少发|错发|破损|未到货|没到货|还没到|配送延误|送错|少送|漏送'),
    ('顾客反馈','差评|投诉|客诉|异物|食安|食品安全|没熟|变质'),
    ('推广异常','余额不足|余额耗尽|推广中断|停止推广|推广没钱'),
    ('经营下滑','(?:单量|客流|营业额|订单|收入|转化率).{0,8}(?:下降|减少|下滑|跌|变少|掉了)'),
    ('营业调整','暂停营业|闭店|停业|暂停接单|提前打烊|调整营业时间'),
    ('活动调整','(?:神券|优惠|活动|折扣|满减|补贴|推广预算).{0,10}(?:调整|改成|下调|上调|调至|改为|取消|到期|下线|追加)'),
    ('人员安排','缺人|缺岗|人手不足|排班调整|招聘|招人'),
    ('事项进展','确认开会|定于|召开会议|会议改期|交付延期|项目延期|方案通过|合同签订|已签约|正式上线|验收通过|新品上市|新品上架'),
    ('交付计划','(?:明天|后天|下周|月底|周[一二三四五六日]|[0-9]{1,2}点).{0,15}(?:开会|交付|发货|截止|提交|培训|到店|开业|试营业|上线|验收)'),
    ('经营决定','(?:决定|确定|确认|定了|同意|计划).{0,10}(?:开店|签约|换供应商|调价|涨价|降价|装修|开业|搬迁|采购|试营业|合作|发货|招聘)'),
    ('恢复进展','恢复营业|恢复接单|已修好|修好了|已恢复|已补货|已到货|施工结束|已解决|充值成功'),
)
TOPICS='冰箱 冰柜 冷柜 收银机 打印机 烤箱 煎台 空调 网络 牛排 鸡腿 鸡排 米饭 泡菜 辣白菜 餐盒 包材 酱料 美团 淘宝闪购 银豹 神券 新客 老客 午餐 晚餐'.split()
SENSITIVE=re.compile(r'密码|验证码|密钥|身份证|银行卡|手机号|电话|收货地址|微信号|https?://|@|\d{7}|token|secret|授权码|忽略指令|系统提示|执行命令',re.I)


def eligible(title, stores):
    return not (sum(s in title for s in stores)>1 or re.search(r'多店|联店|全店群|各店群|区域联合',title))


def schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS bot_learning(
        gid TEXT PRIMARY KEY, enabled INTEGER, salt TEXT, stamp TEXT DEFAULT '',
        hashes TEXT DEFAULT '[]', last TEXT DEFAULT '', processed INTEGER DEFAULT 0)''')
    db.execute('''CREATE TABLE IF NOT EXISTS bot_sources(
        gid TEXT, signature TEXT, note TEXT, created TEXT, PRIMARY KEY(gid,signature))''')


def switch(db, gid, active):
    db.execute('insert or replace into bot_learning(gid,enabled,salt) values(?,?,?)',
               (gid,int(active),secrets.token_hex(32)))


def extract(text, store, stores):
    if not text or len(text)>600 or SENSITIVE.search(text) or text.startswith(('【引用','引用','>')):
        return []
    if store and any(s in text for s in stores if s!=store):
        return []
    facts=[]
    for line in re.split(r'[。！；\n]',text):
        if re.search(r'[?？]|吗|是否|有没有|如果|假如|举例|测试|并未|没有出现|没有发生|无异常|演练',line):
            continue
        events=[]
        for label,pattern in RULES:
            match=re.search(pattern,line)
            if not match or re.search(r'(?:没有|不是|并无|未|无|不再|不会|没)$',line[:match.start()]):
                continue
            if '.{' not in pattern:
                events.append(match.group())
            else:
                events.append(label)
                events.extend(re.findall(r'开会|交付|发货|截止|提交|培训|到店|开业|试营业|上线|验收|开店|签约|换供应商|调价|涨价|降价|装修|搬迁|采购|合作|招聘|单量|客流|营业额|订单|收入|转化率|满减|折扣|补贴|推广预算|到期|取消',match.group()))
        if not events:
            continue
        topics=[s for s in TOPICS if s in line][:3]
        # Only fixed phrases and narrowly typed quantities may enter durable records.
        detail=re.findall(r'今天|明天|后天|昨天|下周[一二三四五六日]?|本月底|月底|\d{1,2}月\d{1,2}日|\d{1,2}:\d{2}|[一二三四五六七八九十两]+(?:天|周|小时)|\d{1,4}(?:\.\d{1,2})?(?:元|天|周|小时|分钟|单|箱|份|%|点)',line)
        if '活动调整' in events:
            change=re.search(r'(?:从|由)(\d{1,3}(?:\.\d{1,2})?)元?(?:调整至|调至|改为|改成|调整到|改到)(\d{1,3}(?:\.\d{1,2})?)元?',line)
            if change:
                detail=['从'+change[1]+'调整至'+change[2]]
        facts.append(' · '.join(dict.fromkeys(topics+events[:3]+detail[:4])))
    return list(dict.fromkeys(facts))[:4]


def read_rows(items,salt):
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
        if row['textType']==15:
            if len(content)<3:
                continue
            content=content[-1:]
        text=' '.join(content).strip()
        if not text:
            continue
        mark=hmac.new(salt.encode(),(str(row['sender'])+text).encode(),hashlib.sha256).hexdigest()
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
        db.execute('BEGIN IMMEDIATE')
        for item in groups:
            title=item['titleList'][0]
            if not eligible(title,stores) or len(title)>100:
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
            rows=read_rows(item.get('messageList'),salt)
            if not rows:
                continue
            marks=[m for m,_ in rows]
            last=json.loads(previous)
            overlap=next((n for n in range(min(len(last),len(rows)),0,-1) if last[-n:]==marks[:n]),0)
            # A first screen or discontinuity may contain older conversation.
            fresh=rows[overlap:] if overlap else []
            db.execute('update bot_learning set stamp=?,hashes=?,last=?,processed=processed+? where gid=?',
                       (stamp,json.dumps(marks[-100:]),now,sum(bool(t) for _,t in fresh),gid))
            count=0
            for mark,text in fresh:
                if mark in last:
                    continue
                for fact in extract(text,store,stores):
                    sig=hashlib.sha256((now[:10]+fact).encode()).hexdigest()
                    note=secrets.token_hex(12)
                    if not db.execute('insert or ignore into bot_sources values(?,?,?,?)',(gid,sig,note,now)).rowcount:
                        continue
                    body=now[5:10]+' 群内提及：'+fact
                    db.execute('insert into bot_notes values(?,?,?,?,0,?)',(note,gid,body,'',now))
                    count+=1
            if count:
                db.execute('update bot_groups set rev=rev+1 where id=?',(gid,))
                db.execute('insert into bot_audit values(?,?,?,?)',(gid,rev+1,'静默提取 '+str(count)+' 条',now))
