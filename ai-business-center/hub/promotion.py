"""Read the two local fleet reports. Never contact the platforms."""
from datetime import datetime, timedelta, timezone
import json
from insights import STORES

CST = timezone(timedelta(hours=8))
DIRECT = {'银泰城','万象城','金融城','保利中心','朝阳门'}
FILES = {'美团':'xiong-dianjin-fleet-test/fleet-public-status.json',
         '淘宝闪购':'xiong-eleme-fleet/eleme-fleet-status.json'}


def number(value):
    return value if type(value) is int and value >= 0 else None


def stamp(ms,now):
    if not number(ms) or ms > now.timestamp()*1000+60000:
        return None
    t=datetime.fromtimestamp(ms/1000,CST)
    return t if t.date()==now.date() else None


def report(data,platform,now):
    day=now.date().isoformat()
    generated=stamp(data.get('generatedAt'),now)
    mt=platform=='美团'
    if data.get('day')!=day or not generated or data.get('error'):
        return {}
    rows={}
    for s in data['stores']:
        name='丽泽' if s['name']=='丽泽门店' else s['name'].removesuffix('店')
        if name not in STORES or name in rows:
            return {}
        state=s.get('status' if mt else 'state')
        paused=s.get('paused') or s.get('promotionStatus')=='paused' or state=='lunch_paused'
        t=stamp(s.get('dataUpdatedAt') or s.get('snapshotAt'),now) if mt else generated
        if mt and (s.get('day')!=day or not s.get('bound')):
            t=None
        spend=number(s.get('spend')) if t else None
        plan=number(s.get('expected'))
        bid=number(s.get('bid')) if t else None
        if paused:
            label='暂停巡检' if state=='inspection_paused' else '已暂停'
        elif not t or spend is None:
            label='缺读数'
        elif now-min(generated,t)>timedelta(minutes=15):
            label='旧读数'
        elif mt and (state!='running' or s.get('promotionStatus')!='running' or s.get('pending')):
            label='待核实'
        elif not mt and (state!='ok' or not s.get('live') or s.get('simulation')):
            label='待核实'
        elif not plan:
            label='无分时目标'
        else:
            label='偏慢' if spend-plan<=-500 else '偏快' if spend-plan>=500 else '正常'
        rows[name]=dict(name=name,direct=name in DIRECT,at=t.strftime('%H:%M') if t else None,
                        spend=spend,bid=bid,plan=plan,label=label,
                        gap=spend-plan if label in ('偏慢','偏快','正常') else None)
    for name in STORES:
        rows.setdefault(name,dict(name=name,direct=name in DIRECT,label='缺读数',gap=None))
    active=[r for r in rows.values() if r['gap'] is not None]
    return dict(at=generated.strftime('%H:%M'),stale=now-generated>timedelta(minutes=15),
                count=len(active),spend=sum(r['spend'] for r in active) if active else None,
                plan=sum(r['plan'] for r in active) if active else None,
                rows=sorted(rows.values(),key=lambda r:(r['gap'] is None,-abs(r['gap'] or 0))))


def read(folder,now):
    result={}
    for platform,path in FILES.items():
        try:
            result[platform]=report(json.loads((folder/path).read_text()),platform,now)
        except (OSError,AttributeError,TypeError,ValueError,KeyError):
            result[platform]={}
    return result
