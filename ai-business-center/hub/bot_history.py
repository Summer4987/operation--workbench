"""Owner-only local search. Never submit the archive to a model."""
from datetime import date, datetime, timedelta
import bot_learning as learning
from bot_center import check, text


def view(db,root,b,owner):
    check(owner,'仅限老板操作')
    gid=text(b,'id',24)
    check(db.execute('select 1 from bot_groups where id=?',(gid,)).fetchone(),'档案不存在')
    now=datetime.now(learning.CST)
    learning.archive(db,root)
    if b.get('op')=='删除':
        seq=b.get('seq')
        check(type(seq) is int and 0<seq<2**63,'记录编号无效')
        learning.attach(db,root)
        with db:
            db.execute('begin immediate')
            row=db.execute('select context_id from history.messages where gid=? and seq=?',(gid,seq)).fetchone()
            check(row,'记录不存在或已删除')
            db.execute('delete from ctx.lines where gid=? and seq=?',(gid,row[0]))
            db.execute('delete from history.messages where gid=? and seq=?',(gid,seq))
            db.execute('update bot_groups set rev=rev+1 where id=?',(gid,))
            db.execute("insert into bot_audit select id,rev,'删除聊天记录',? from bot_groups where id=?",
                       (now.isoformat(timespec='seconds'),gid))
        return {'deleted':True}
    check(b.get('op','查看')=='查看','操作无效')
    q=b.get('q','')
    before=b.get('before',0)
    check(isinstance(q,str) and len(q)<=100 and type(before) is int and 0<=before<2**63,'筛选条件无效')
    cond=['gid=?','at>?']
    args=[gid,learning.cutoff(now)]
    if b.get('day'):
        day=date.fromisoformat(text(b,'day',10))
        cond.extend(['at>=?','at<?'])
        args.extend([day.isoformat(),(day+timedelta(days=1)).isoformat()])
    if q.strip():
        cond.append('(instr(body,?) or instr(quote,?) or instr(speaker,?))')
        args.extend([q.strip()]*3)
    where=' where '+' and '.join(cond)
    total=db.execute('select count(*) from history.messages'+where,args).fetchone()[0]
    if before:
        where+=' and seq<?'
        args.append(before)
    rows=db.execute('select seq,at,speaker,body,quote from history.messages'+where+' order by seq desc limit 31',args).fetchall()
    coverage=db.execute('select started,gaps,last_gap from history.coverage where gid=?',(gid,)).fetchone()
    def summary(days):
        start=(now.date()-timedelta(days=days-1)).isoformat()
        return [dict(body=body,confirmed=bool(c),day=at[:10]) for body,c,at in db.execute(
            """select n.body,n.confirmed,s.created from bot_notes n join bot_ai_notes m on n.id=m.note
               join bot_sources s on s.note=n.id and s.gid=n.gid
               where n.gid=? and s.created>=? and (n.until_day='' or n.until_day>=?)
               order by s.created desc limit 30""",(gid,start,now.date().isoformat()))]
    return dict(total=total,coverage=coverage,week=summary(7),
                today=now.date().isoformat(),more=len(rows)>30,
                rows=[dict(seq=r[0],at=r[1],speaker=r[2],body=r[3],quote=r[4]) for r in rows[:30]])
