"""One serial launchd worker. Scheduled scans use only local business reports."""
import fcntl
import os
import sys
from contextlib import closing
from datetime import datetime,timedelta

import hub
import investigate
import center
import recap_priority
import insights as ix
import evolution
import team
import director
import reliability
import watches

PRODUCTION=hub.ROOT.parent/'production'


def work(db,force=False):
    stamp=hub.now()
    # Commit the ticket before contacting WeCom, independently of report/model health.
    with db:
        db.execute('BEGIN IMMEDIATE')
        reliability.fallback(db,hub,PRODUCTION,stamp)
    reliability.notify(db,hub,lambda text:investigate.send_live(PRODUCTION,text))
    import dispatch
    dispatch.process(db,PRODUCTION,stamp)
    board=center.read(db,'board',{})
    pending=(not board.get('storeSeries')
             or board.get('recapPriorities')!=recap_priority.load(PRODUCTION,stamp[:10],ix.STORES)
             or (not board.get('issues')
                 and (any('analysis' not in a for a in board.get('alerts',[]))
                      or (stamp[11:16]>=center.AUTO_ASSIGN_AT and any('task' not in a and not a.get('suppressedByWatch') for a in board.get('alerts',[]))))))
    if (force or not board or pending or board['updated'][:10]!=stamp[:10]
            or datetime.fromisoformat(stamp)-datetime.fromisoformat(board['updated'])>=timedelta(minutes=30)):
        try:
            with db:
                center.refresh(db,PRODUCTION,hub,stamp)
                center.write(db,'health','')
            hub.backup_daily(db,hub.ROOT)
        except Exception:
            with db:
                center.write(db,'health','最近一次巡检失败，以下保留上次结果。请核对源报表。')
            raise
    with db:
        db.execute('BEGIN IMMEDIATE')
        deferred=center.read(db,'review-deferred')
        if deferred:
            evolution.queue_review(db,hub,deferred[0],stamp,deferred[1])
        jobs=center.read(db,'jobs',[])
        for j in jobs:
            if j['status']=='分析中':
                j.update(status='中断，未重试')
                if j['task']=='故障独立复核':
                    reliability.finish_review(db,hub,j)
        queued=[j for j in reversed(jobs) if j['status']=='排队中']
        job=next((j for j in queued if j['task']=='故障独立复核'),queued[0] if queued else None)
        if job:
            job['status']='分析中'
        center.write(db,'jobs',jobs)
    sys.path.insert(0,str(hub.PAGE.parents[2]/'scripts'))
    try:
        import longxia_advisor
    except ImportError:
        longxia_advisor=None
    if not job:
        import approvals
        investigate.process(db,hub,PRODUCTION,longxia_advisor,lambda text:investigate.send_live(PRODUCTION,text))
        watches.process_pending(db,hub,PRODUCTION,longxia_advisor)
        with db:
            db.execute('BEGIN IMMEDIATE')
            approvals.sync_unreplied_reviews(db,hub,PRODUCTION,hub.now())
        approvals.process_queue(db,hub,PRODUCTION)
        team.backfill(db,hub,PRODUCTION,longxia_advisor)
        return
    try:
        center.execute(job,longxia_advisor)
    except Exception:
        job.update(status='未成功',reply='分析环境不可用，保留原诊断。')
    with db:
        db.execute('BEGIN IMMEDIATE')
        jobs=center.read(db,'jobs',[])
        reliability.finish_review(db,hub,job)
        evolution.release_plan(db,hub,job)
        center.write(db,'jobs',[job if j['id']==job['id'] else j for j in jobs])


if __name__=='__main__':
    os.umask(0o077)
    with (hub.ROOT/'worker.lock').open('a') as lock, closing(hub.connect(hub.ROOT)) as db:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            work(db,'--refresh' in sys.argv)
        finally:
            try:
                director.tick(db,hub,PRODUCTION,'--refresh' in sys.argv)
            except Exception:
                with db:
                    center.write(db,'director-error','岗位巡检未通过，保留上次结果，下一轮重试。')
                import traceback
                traceback.print_exc()
            try:
                team.tick(db,hub,PRODUCTION,lambda t: investigate.send_live(PRODUCTION,t))
            except Exception:
                with db:
                    center.write(db,'team-error','团队巡检未完成，保留上次结果，请核实数据源。')
            try:
                evolution.scan(db,hub,PRODUCTION,hub.now(),lambda t: investigate.send_live(PRODUCTION,t),'--refresh' in sys.argv)
            except Exception:
                with db:
                    center.write(db,'evo-error','复盘检查未完成，保留上次结果。')
                raise
