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
        paused=s.get('paused') or s.get('promotionStatus')=='paused' or state in ('inspection_paused','lunch_paused') or (not mt and s.get('switchOn') is False)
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


def closed_period(now):
    minute=now.hour*60+now.minute
    if 630<=minute<750 or 1020<=minute<1200:
        return None
    day=now.date()-timedelta(days=int(minute<630))
    return str(day),'lunch' if 750<=minute<1020 else 'dinner'


def official(folder,day,meal,now):
    try:
        doc=json.loads((folder/f'{day}-{meal}-review.json').read_text())
        t=datetime.fromisoformat(doc['at'])
        if (doc['meal']==meal and str(t.date())==day and t.replace(tzinfo=None)<=now.replace(tzinfo=None)
                and (750<=t.hour*60+t.minute<1020 if meal=='lunch' else t.hour>=20)
                and isinstance(doc['rows'],dict) and doc['rows']):
            return doc
    except (OSError,KeyError,ValueError,TypeError):
        pass
    return {}


def closing(folder,platform,day,meal,now):
    # The non-trading status can be simulated. Only use observed costs, never simulated bids.
    try:
        doc=json.loads((folder/FILES[platform]).read_text())
        mt=platform=='美团'
        rows={}
        if doc['day']!=day or doc.get('error'):
            return {}
        for s in doc['stores']:
            key=('mt:' if mt else 'el:')+str(s['id' if mt else 'shopId'])
            if s.get('paused') or s.get('status')=='inspection_paused':
                rows[key]=dict(name=s['name'],paused=True,lastSnapshot=[None,None,None])
                continue
            ms=(s.get('dataUpdatedAt') or s.get('snapshotAt')) if mt else doc['generatedAt']
            if not number(ms) or ms>now.timestamp()*1000+60000:
                continue
            t=datetime.fromtimestamp(ms/1000,CST)
            lag=t.hour*60+t.minute-(750 if meal=='lunch' else 1200)
            if str(t.date())!=day or not -15<=lag<=45:
                continue
            if mt and (not s.get('bound') or s.get('day')!=day or s.get('pending')):
                continue
            rows[key]=dict(name=s['name'],at=t.strftime('%H:%M'),
                           paused=s.get('paused') or s.get('status')=='inspection_paused',
                           lastSnapshot=[s.get('spend'),s.get('expected'),None])
        return rows
    except (OSError,KeyError,ValueError,TypeError,AttributeError,OverflowError):
        return {}


def recap(root,folder,now):
    period=closed_period(now)
    if not period:
        return None
    day,meal=period
    path=root/'outputs/bid_ai'
    doc=official(path,day,meal,now)
    base=official(path,day,'lunch',now).get('rows',{}) if meal=='dinner' else {}
    import intraday
    from datetime import date
    closed=set()
    for direct in (True,False):
        frames=intraday.snapshots(root/'outputs/realtime_order_income',date.fromisoformat(day),direct)
        if frames and max(frames).hour>=20:
            closed.update(n for n,r in frames[max(frames)].items() if r['total'][0]==0)
    result=dict(day=day,meal=meal,at=doc.get('at','')[11:16],reports={})
    for platform,tag in [('美团','mt:'),('淘宝闪购','el:')]:
        source=doc['rows'] if doc else closing(folder,platform,day,meal,now)
        last=closing(folder,platform,day,meal,now) if doc else {}
        rows={n:dict(name=n,label='暂停') for n in (
            r['name'].replace('丽泽门店','丽泽').removesuffix('店') for r in last.values() if r.get('paused'))}
        for key,r in source.items():
            if not key.startswith(tag):
                continue
            try:
                name=r['name'].replace('丽泽门店','丽泽').removesuffix('店')
                if name not in STORES:
                    continue
                if name in closed or rows.get(name,{}).get('label')=='暂停':
                    continue
                if name in rows:
                    rows[name]=dict(name=name,label='重复记录')
                    continue
                spend,plan,bid=map(number,r['lastSnapshot'])
                if r.get('paused'):
                    rows[name]=dict(name=name,label='暂停',spend=spend)
                    continue
                if meal=='dinner':
                    ref=base[key]
                    if ref['name']!=r['name']:
                        continue
                    start,target,_=map(number,ref['lastSnapshot'])
                    if not target:
                        continue
                    spend,plan=number(spend-start),number(plan-target)
                if spend is None or not plan:
                    continue
                gap=spend-plan
                flags=[f for f in r.get('flags',[]) if f in ('封顶落后','连续读数不增','多次反向','加价后缺口扩大')]
                label=('余额耗尽' if r.get('fundsExhausted') else '、'.join(flags) or
                       ('未达计划' if gap<=-500 else '超计划' if gap>=500 else '接近计划'))
                # Use only real intrameal decisions, compared with their own cumulative targets.
                points=[v for v in r.get('points',[]) if isinstance(v,list) and len(v)==4
                        and all(number(n) is not None for n in v)]
                phase=''
                if doc and gap<=-500 and not r.get('fundsExhausted'):
                    if not points:
                        label='缺盘中记录'
                    elif points[-1][0]<(750 if meal=='lunch' else 1200)-30:
                        label='盘中记录提前结束'
                        last=points[-1][0]
                        phase=f'末次有效调价判断在 {last//60:02d}:{last%60:02d}，此后缺少盘中记录。'
                if not phase and len(points)>1 and abs(gap)>=500 and meal=='lunch':
                    sign=1 if gap>0 else -1
                    run=[]
                    for minute,actual,target,_ in points:
                        if (actual-target)*sign>=500:
                            run.append(minute)
                        else:
                            run=[]
                    if len(run)>=2:
                        first=run[0]
                        phase=f'从 {first//60:02d}:{first%60:02d} 起连续多轮'+('落后' if gap<0 else '超前')+'至少 5 元。'
                rows[name]=dict(name=name,spend=spend,plan=plan,bid=bid,gap=gap,label=label,phase=phase,
                                edits=len(r['edits']) if doc else None,at=r.get('at',result['at']))
            except (ValueError,TypeError,AttributeError,KeyError):
                continue
        rows.update({n:dict(name=n,label='暂停营业') for n in closed})
        valid=[r for r in rows.values() if 'gap' in r]
        result['reports'][platform]=dict(rows=sorted(valid,key=lambda r:r['gap']),
            spend=sum(r['spend'] for r in valid),plan=sum(r['plan'] for r in valid),
            excluded=[rows.get(name,dict(name=name,label='缺可比记录')) for name in STORES
                      if 'gap' not in rows.get(name,{})])
    return result
