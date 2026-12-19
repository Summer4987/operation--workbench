"""Read-only intraday checks. Keep till totals separate from platform totals."""
from datetime import datetime, timedelta
import json
import math
from promotion import DIRECT, STORES

PLAT=('美团','淘宝闪购')
FRANCHISE=set(STORES)-DIRECT


def pair(row):
    n,y=row['orders'],row['income']
    if type(n)!=int or n<0 or type(y) not in (int,float) or not math.isfinite(y) or y<0:
        raise ValueError()
    return n,round(y*100)


def frame(doc,direct):
    when=datetime.fromisoformat(doc['generated_at'][:16])
    if direct:
        doc=doc['pospal']
        stamp=datetime.fromisoformat(doc['generated_at'][:16])
        if stamp.date()!=when.date() or abs((stamp-when).total_seconds())>300 or doc['today']['date']!=str(stamp.date()):
            raise ValueError()
        when=stamp
    elif (set(doc['target_stores'])!=FRANCHISE or any(doc['summary'][k] for k in
            ('missing_count','income_missing_count','account_out_count'))):
        raise ValueError()
    if doc['status']!='ok':
        raise ValueError()
    out={}
    for row in (doc['today'] if direct else doc)['stores']:
        name=row['store'].removesuffix('店')
        if name in out:
            raise ValueError()
        total=pair(row)
        channels={}
        for key,x in row.get('platforms',{}).items():
            k='淘宝闪购' if key=='饿了么' else key
            if k not in PLAT or k in channels or x.get('income_status','trusted')!='trusted':
                raise ValueError()
            if direct and (x.get('orders') is None or x.get('income') is None):
                continue
            channels[k]=pair(x)
        if not direct and (len(channels)!=2 or tuple(map(sum,zip(*channels.values())))!=total):
            raise ValueError()
        out[name]=dict(total=total,channels=channels)
    if set(out)!=(DIRECT if direct else FRANCHISE):
        raise ValueError()
    if not direct and tuple(map(sum,zip(*(v['total'] for v in out.values()))))!=pair(
            dict(orders=doc['summary']['total_orders'],income=doc['summary']['total_income'])):
        raise ValueError()
    return when,out


def snapshots(folder,day,direct):
    result={}
    try:
        lines=(folder/(str(day)+'.jsonl')).read_text().splitlines()
    except OSError:
        return result
    for line in lines:
        try:
            at,rows=frame(json.loads(line),direct)
            if at.date()==day:
                result[at]=rows
        except (KeyError,ValueError,TypeError,AttributeError,OverflowError):
            continue
    return result


def nearest(data,when):
    return min((k for k in data if abs((when-k).total_seconds())<=300),
               key=lambda k:abs((when-k).total_seconds()),default=None)


def large(change,base,minimum,rate):
    return abs(change)>=minimum and abs(change)>=base*rate


def explain(name,a,b,prior,promo,at,peers=()):
    n,y=a['total']
    m,z=b['total']
    dn,dy=m-n,z-y
    delta={k:b['channels'][k][0]-a['channels'][k][0] for k in PLAT
           if k in a['channels'] and k in b['channels']}
    lost=[k for k,v in delta.items() if v<0 and large(v,a['channels'][k][0],5,.3)]
    trend=''
    sudden=False
    if prior:
        x,w=prior
        if w<=m and x<=n:
            diff=(m-w)-(n-x)
            sudden=diff<=-5 and -diff>=(n-x)*.35
            if dn<0:
                trend='差距扩大' if diff<0 else '正在追回' if diff>0 else '差距持平'
            elif sudden:
                trend='本段转弱'
    volume=large(dn,n,5,.2)
    revenue=large(dy,y,15000,.2)
    if not (lost or volume or revenue or sudden):
        return
    risk=bool(lost or sudden or volume and dn<0 or revenue and dy<0)
    key=min(lost,key=delta.get) if lost else None
    if not key and delta:
        key=max(delta,key=lambda k:abs(delta[k]))
    evidence=[]
    if prior and w<=m and x<=n:
        evidence.append(f'本段新增 {m-w} 单，对照时段 {n-x} 单')
    if delta:
        evidence.append('，'.join(f'{k} {v:+d} 单' for k,v in delta.items()))
    reason=''
    if lost and dn>=0:
        reason='全店单量没有下滑，但'+key+'少了 '+str(-delta[key])+' 单。'
    elif sudden and dn>=0:
        reason='累计单量尚未落后，最近一段已比对照时段少 '+str(-diff)+' 单。'
    elif len(delta)==2 and all(v<0 for v in delta.values()):
        reason='两个平台都在掉单，先排查门店共同环节。'
    elif key and delta[key]*dn>0:
        reason=f'{key}{"少" if dn<0 else "多"}了 {abs(delta[key])} 单。'
        other=next(k for k in PLAT if k!=key)
        if delta.get(other,0)*dn<0:
            reason+=other+'走势相反。'
    ticket=False
    if n and m:
        volume_effect=dn*y/n
        price_effect=dy-volume_effect
        ticket=abs(price_effect)>abs(volume_effect) and dy<0
        evidence.append(f'按原客单折算，单量影响 {volume_effect/100:+.0f} 元，客单影响 {price_effect/100:+.0f} 元')
        if ticket:
            reason+='收入下降主要来自客单降低。'
        elif dy<0 and dn<0:
            reason+='收入下降主要来自单量减少。'
        elif dy>0 and dn<0:
            reason+='客单上升弥补了单量损失。'
        elif dy>0 and dn>0:
            reason+='收入增长主要来自'+('单量增加。' if volume_effect>=price_effect else '客单提高。')
    stopped=next((k for k in lost if not b['channels'][k][0]),None)
    if stopped:
        reason=stopped+'截至本轮仍为零单。'+reason
    if not risk:
        action='核对主餐备货和出餐时间，防止高峰缺货。'
    elif stopped:
        action='先核对'+stopped+'营业状态、配送范围和能否下单。'
    elif ticket:
        action='先对比主餐组合、折扣和券后实收。'
    elif len(delta)==2 and all(v<0 for v in delta.values()):
        action='核对主餐售罄、接单状态和预计送达时间。'
    else:
        action='先查'+(key if key and delta[key]<0 else '门店')+'的主餐可售、到手价和配送时长。'
    if risk and key and delta[key]<0:
        comparisons=[(u['channels'][key][0],v['channels'][key][0]) for u,v in peers
                     if key in u['channels'] and key in v['channels'] and u['channels'][key][0]>=5]
        if len(comparisons)>=3:
            falling=sum(y<x for x,y in comparisons)
            evidence.append(f'{key}另有 {len(comparisons)} 家同类型可比店，其中 {falling} 家掉单')
            if falling*4>=len(comparisons)*3:
                reason+=key+'同类门店多数也在掉单。'
            elif falling*4<=len(comparisons):
                reason+=key+'同类门店多数没有掉单。'
        row=next((r for r in promo.get(key,{}).get('rows',[]) if r['name']==name),{})
        if row.get('at') and abs((datetime.fromisoformat(str(at.date())+' '+row['at'])-at).total_seconds())<=900:
            if row['label'] in ('已暂停','暂停巡检'):
                evidence.append(key+'推广'+row['label']+'，不据此判断停业')
            elif row['label']=='偏慢':
                reason+=key+'推广消耗也落后于计划。'
                action+='同步核对推广是否在投。'
            elif row['label'] in ('正常','偏快'):
                evidence.append(key+'推广消耗未落后于计划，不能据此判断成交率')
    return dict(name=name,risk=risk,trend=trend,orders=dn,income=round(dy/100,2),
                reason=reason or '订单或收入明显偏离对照时段。',action=action,
                evidence='。'.join(evidence),zero=bool(stopped))


def compare_days(day):
    """Weekends (Sat/Sun) compare only against last week's same weekday; weekdays compare against both."""
    return (7,) if day.weekday()>=5 else (7,1)


def scan(folder,now,promo,direct,closed_platforms=None):
    now=now.replace(tzinfo=None)
    closed_platforms=closed_platforms or {}
    result=dict(direct=direct,alerts=[],rows=[],closing=now.hour>=20,partialClosed=[])
    try:
        at,rows=frame(json.loads((folder/'latest.json').read_text()),direct)
        if at.date()!=now.date() or at>now+timedelta(minutes=2):
            return result
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):
        return result
    result.update(at=at.strftime('%H:%M'),orders=sum(x['total'][0] for x in rows.values()),
                  income=sum(x['total'][1] for x in rows.values())/100)
    result['closed']=at.hour>=20
    expired=(now-at).total_seconds()>(75 if 13<=at.hour<17 else 45)*60
    result['stale']=not result['closed'] and expired
    result['reviewOnly']=result['closed'] and expired
    # Detect single-platform closure (0 orders on one platform while the other platform operates normally)
    partial_map={}
    if not direct:
        for name,r in rows.items():
            chs=r.get('channels') or {}
            if len(chs)!=2:
                continue
            zeros=[k for k,v in chs.items() if v[0]==0]
            opens=[k for k,v in chs.items() if v[0]>0]
            if len(zeros)==1 and len(opens)==1:
                zp,op=zeros[0],opens[0]
                note=closed_platforms.get((name,zp))
                if note or (at.hour>=14 and chs[op][0]>=3):
                    partial_map[name]=(zp,op,note or f'{zp}今日截至 {at:%H:%M} 为 0 单（视为未营业，已排除）')
    # Replay today's valid pairs so a refresh or a service restart keeps the first warning.
    recent={t:r for t,r in snapshots(folder,at.date(),direct).items() if t<at}
    recent[at]=rows
    days_list=compare_days(at.date())
    result.update(comparisons=[],compareDays=list(days_list),recovered=[],pending=[])
    active={}
    past={}
    for days in days_list:
        history=snapshots(folder,at.date()-timedelta(days=days),direct)
        compare_day(folder,at,recent,history,days,promo,result,active,past,partial_map)
    available={c['days'] for c in result['comparisons']}
    result['closedStores']=[n for n,r in rows.items() if result['closed'] and r['total'][0]==0]
    # Build independent performance summary for the operating platform of single-platform-closed stores
    partial_days=tuple(reversed(days_list))
    for name,(zp,op,note) in partial_map.items():
        cur_orders,cur_income=rows[name]['channels'][op]
        comps=[]
        for days in partial_days:
            hist=snapshots(folder,at.date()-timedelta(days=days),direct)
            old_t=nearest(hist,at-timedelta(days=days))
            if not old_t or name not in hist[old_t] or op not in hist[old_t][name]['channels']:
                continue
            bo,bi=hist[old_t][name]['channels'][op]
            do,di=cur_orders-bo,round((cur_income-bi)/100,2)
            pct=round(do*100/bo,1) if bo>0 else None
            comps.append(dict(days=days,base=old_t.strftime('%m-%d %H:%M'),
                              baseOrders=bo,deltaOrders=do,deltaPct=pct,
                              baseIncome=round(bi/100,2),deltaIncome=di))
        result['partialClosed'].append(dict(
            name=name,closedPlatform=zp,closedNote=note,openPlatform=op,
            openOrders=cur_orders,openIncome=round(cur_income/100,2),comparisons=comps))
    for name in rows:
        if name in result['closedStores']:
            continue
        signals=active.get(name,[])
        risks=[a for a in signals if a['risk']]
        previous=past.get(name,[])
        if risks:
            a=min(risks,key=lambda x:(not x['zero'],x['income'],x['orders']))
            a['trend']='正在追回' if all(x['trend']=='正在追回' for x in risks) else '持续下滑'
            a['reason']=('较昨天同期，' if a['days']==1 else '较上周同期，')+a['reason']
        elif previous:
            missing=result['stale'] or (result['closing'] and not result['closed']) or any(x['days'] not in available for x in previous)
            bucket='pending' if missing else 'recovered'
            result[bucket].append(dict(name=name,history=previous))
            continue
        elif signals:
            a=max(signals,key=lambda x:x['income'])
        else:
            continue
        a['history']=previous
        result['alerts'].append(a)
    return result


def _only_channel(row, ch):
    pair_val=row['channels'][ch]
    return dict(total=pair_val,channels={ch:pair_val})


def compare_day(folder,at,recent,history,days,promo,result,active,past,partial_map=None):
    partial_map=partial_map or {}
    shift=timedelta(days=days)
    aligned=[]
    first=set()
    for t in sorted(recent):
        old=nearest(history,t-shift)
        if not old:
            continue
        prior=next(((history[u],recent[v]) for v,u in reversed(aligned)
                    if 1200<=(t-v).total_seconds()<=4500 and u<old),None)
        aligned.append((t,old))
        rows=recent[t]
        current=t==at
        if current:
            comparison=dict(days=days,base=old.strftime('%m-%d %H:%M'),rows=[])
            result['comparisons'].append(comparison)
            if 'base' not in result:
                result.update(comparison)
        for name,row in rows.items():
            ref=history[old][name]
            if name in partial_map:
                zp,op,_=partial_map[name]
                if op not in row.get('channels',{}) or op not in ref.get('channels',{}):
                    continue
                eval_row=_only_channel(row,op)
                eval_ref=_only_channel(ref,op)
                pair0=(prior[0][name]['channels'][op][0],prior[1][name]['channels'][op][0]) if (prior and op in prior[0][name].get('channels',{}) and op in prior[1][name].get('channels',{})) else None
                peers=((history[old][k],v) for k,v in rows.items() if k!=name) if current else ()
                alert=explain(name,eval_ref,eval_row,pair0,promo if current else {},t,peers)
                if alert:
                    alert['partialClosed']=f'{zp}未营业（已排除），以下仅按{op}独立核算'
                    alert['independentPlatform']=op
            else:
                pair0=tuple(x[name]['total'][0] for x in prior) if prior else None
                peers=((history[old][k],v) for k,v in rows.items() if k!=name) if current else ()
                alert=explain(name,ref,row,pair0,promo if current else {},t,peers)
            if alert and alert['risk'] and name not in first:
                first.add(name)
                past.setdefault(name,[]).append(dict(days=days,time=t.strftime('%H:%M'),
                                                     orders=alert['orders'],income=alert['income']))
            if not current:
                continue
            comparison['rows'].append([name,row['total'][0],ref['total'][0],row['total'][1]/100,ref['total'][1]/100])
            if not alert or result['stale']:
                continue
            alert['days']=days
            if alert['risk'] and prior and alert['trend']!='正在追回':
                prev,cur=(x[name] for x in prior)
                if name in partial_map:
                    op=partial_map[name][1]
                    if op in prev.get('channels',{}) and op in cur.get('channels',{}):
                        if alert['income']<0 and alert['orders']>=0 and row['channels'][op][1]-ref['channels'][op][1]>cur['channels'][op][1]-prev['channels'][op][1]:
                            alert['trend']='正在追回'
                elif alert['income']<0 and alert['orders']>=0 and row['total'][1]-ref['total'][1]>cur['total'][1]-prev['total'][1]:
                    alert['trend']='正在追回'
            if alert['risk']:
                add_checks(alert,folder,name,at,old,aligned,recent,history)
            active.setdefault(name,[]).append(alert)


def add_checks(alert,folder,name,at,old,aligned,recent,history):
    checks=[]
    for channel in PLAT:
        series=[]
        for t,u in aligned:
            curr=recent[t][name]['channels'].get(channel)
            past=history[u][name]['channels'].get(channel)
            if curr and past:
                series.append((t,curr[0],past[0]))
        if not series or series[-1][0]!=at:
            continue
        _,n,m=series[-1]
        if n>=m:
            continue
        segments=[((b-a)-(d-c),t,v) for (t,a,c),(v,b,d) in zip(series,series[1:])
                  if b>=a and d>=c and timedelta(minutes=20)<=v-t<=timedelta(minutes=75)]
        if segments and min(segments)[0]<0:
            loss,t,v=min(segments)
            checks.append(f'{channel}差距扩大最多在 {t:%H:%M}–{v:%H:%M}，该段少 {-loss} 单。')
        if channel=='美团':
            import fieldcheck
            checks+=fieldcheck.facts(folder.parent.parent,name,str(at.date()),str(old.date()),at.hour*60+at.minute)
    alert['checks']=checks
    alert['asof']=str(at)
