"""Read only the timing keys for known production services; never expose launch arguments."""
from pathlib import Path
from datetime import datetime, timedelta
import plistlib
import subprocess

JOBS={
 'morning':('上午运营','运营经理','平台账号与浏览器'),
 'activity-audit':('活动巡检','运营经理','双平台只读配置与活动数据'),
 'realtime-order-income':('实时单量收入','运营经理','上午运营锁、全国校验'),
 'inventory-warning-daily':('库存预警','运营经理','库存报表'),
 'business-recap':('经营复盘','运营经理','经营日报'),
 'feishu-direct-ratings':('直营评分','运营经理','当日直营看板'),
 'bid-funds':('余额检查','推广经理','余额记录、浏览器锁'),
 'bid-ai':('推广分析','推广经理','本机投放记录'),
 'evening':('晚间预算','推广经理','授权、账号与平台校验'),
 'promo-period-summary':('分餐汇总','推广经理','双平台状态文件'),
 'meituan-roi-review':('美团推广复盘','推广经理','美团门店账号'),
 'eleme-roi-review':('淘宝推广复盘','推广经理','淘宝全国范围'),
 'order-margin':('订单毛利','财务助手','订单快照与成本表'),
 'meituan-login-expiry':('登录到期检查','技术值守','本机登录记录'),
 'ai-watch-auto':('故障值守','技术值守','值守锁与冷却'),
 'hub-worker':('中枢巡检','总经理','本机报表与分析额度'),
 'watch-release':('值守版本检查','技术值守','已验证主分支')}

def next_run(doc,stamp):
    if doc.get('StartInterval'):
        return '每 '+str(doc['StartInterval'])+' 秒'
    times=doc.get('StartCalendarInterval',[])
    now=datetime.fromisoformat(stamp)
    choices=[]
    for k in range(8):
        day=now+timedelta(days=k)
        for clock in times if isinstance(times,list) else [times]:
            if 'Weekday' in clock and clock['Weekday']%7!=day.isoweekday()%7:
                continue
            if 'Hour' not in clock or 'Minute' not in clock:
                continue
            dt=day.replace(hour=clock['Hour'],minute=clock['Minute'],second=0,microsecond=0)
            if dt>now:
                choices.append(dt)
        if choices:
            return min(choices).strftime('%m-%d %H:%M')
    return '待核实'

def services(root,stamp):
    if root!=Path.home()/'Library/Application Support/xiong-operation/production':
        return []
    try:
        raw=subprocess.check_output(['/bin/launchctl','list'],text=True,timeout=5)
    except (OSError,subprocess.SubprocessError):
        return []
    states={v[2]:v[:2] for v in map(str.split,raw.splitlines()) if len(v)==3}
    result=[]
    for suffix,(title,role,resource) in JOBS.items():
        label='com.summer.operation.'+suffix
        pid,rc=states.get(label,('-',''))
        state='未加载' if label not in states else '运行中' if pid!='-' else '上次退出异常' if rc not in ('0','-') else '已加载'
        try:
            doc=plistlib.loads((Path.home()/'Library/LaunchAgents'/(label+'.plist')).read_bytes())
            at=next_run(doc,stamp) if doc.get('Label')==label else '待核实'
        except (OSError,ValueError,TypeError,plistlib.InvalidFileException):
            at='待核实'
        result.append(dict(title=title,role=role,resource=resource,at=at,state=state))
    return sorted(result,key=lambda x:x['at'])
