"""One serial launchd worker. Scheduled scans use only local business reports."""
import fcntl
import os
import sys
from contextlib import closing
from datetime import datetime,timedelta

import hub
import center

PRODUCTION=hub.ROOT.parent/'production'


def work(db,force=False):
    stamp=hub.now()
    board=center.read(db,'board',{})
    if force or not board or datetime.fromisoformat(stamp)-datetime.fromisoformat(board['updated'])>=timedelta(minutes=30):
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
        jobs=center.read(db,'jobs',[])
        for j in jobs:
            if j['status']=='分析中':
                j.update(status='中断，未重试')
        job=next((j for j in reversed(jobs) if j['status']=='排队中'),None)
        if job:
            job['status']='分析中'
        center.write(db,'jobs',jobs)
    if not job:
        return
    try:
        sys.path.insert(0,str(hub.PAGE.parents[2]/'scripts'))
        import longxia_advisor
        center.execute(job,longxia_advisor)
    except Exception:
        job.update(status='未成功',reply='分析环境不可用，保留原诊断。')
    with db:
        db.execute('BEGIN IMMEDIATE')
        jobs=center.read(db,'jobs',[])
        center.write(db,'jobs',[job if j['id']==job['id'] else j for j in jobs])


if __name__=='__main__':
    os.umask(0o077)
    with (hub.ROOT/'worker.lock').open('a') as lock, closing(hub.connect(hub.ROOT)) as db:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        work(db,'--refresh' in sys.argv)
