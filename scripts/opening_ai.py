"""Plan a single bounded opening bid per shop and meal from verified local observations."""
from datetime import datetime, timedelta
from statistics import median
import json
import re
import subprocess

if __package__:
    from . import longxia_advisor as ai
else:
    import longxia_advisor as ai


def workday(d, calendar):
    mark=calendar.get(d.isoformat())
    return "班" in str(mark) if mark else d.weekday()<5


def dinner_window(rows):
    """Use that day's recorded plan, never today's store configuration."""
    windows=set()
    for row in rows:
        msg=row.get('message','')
        if '计划推广时段：北京时间' not in msg:
            continue
        for h,m,end_h,end_m in re.findall(r'(\d{2}):(\d{2})[–-](\d{2}):(\d{2})',msg):
            start,end=int(h)*60+int(m),int(end_h)*60+int(end_m)
            if 1020<=start<end<=1200:
                windows.add((start,end))
    if len(windows)>1:
        return None
    return next(iter(windows),(1020,1200))


def suspect_dinner(row, minute):
    if row.get('uncertainDinner'):
        return True
    # Older logs lack the flag. Do not infer whether a jump was delayed or real.
    base,actual,target=(row.get(k) for k in ('mealBase','actual','expected'))
    return (0<=minute<=15 and all(type(x) is int for x in (base,actual,target))
            and target>=base and actual-target>=1000 and actual-base>=2*(target-base))


def history(state, now, meal, observations=False, calendar=None, raised=None, tag=None):
    calendar=calendar or {}
    start = 630 if meal=="lunch" else 1020
    dates = [(now.date()-timedelta(days=n)) for n in range(1,29)]
    days = {d.isoformat():[] for d in dates}
    opened = {}
    for key,row in state.get("openingBids",{}).items():
        parts = key.split("|")
        if len(parts)<3 or parts[-1]!=meal or parts[-2] not in days:
            continue
        bid = row.get("bid")
        if row.get("at") and type(bid) is int and 30<=bid<=110 and bid%10==0:
            opened[parts[-2]] = bid
    for r in state.get("logs",[]):
        if r.get("type")!="decision" or (not observations and r.get("simulation") is not False):
            continue
        dt = datetime.fromtimestamp(r["at"]/1000)
        minute = dt.hour*60+dt.minute-start
        day = dt.date().isoformat()
        if day not in days or (not observations and day not in opened) or not 0<=minute<(180 if meal=="dinner" else 41):
            continue
        if all(type(r.get(k)) is int for k in ("expected","actual","before")):
            days[day].append((minute,r))
    records = []
    for n,d in enumerate(dates,1):
        key = d.isoformat()
        if key not in opened and not (observations and days[key]):
            continue
        rows = days[key]
        offset,end = 0,41
        if meal=="dinner" and tag=="el":
            window=dinner_window(r for _,r in rows)
            if window is None:
                rows=[]
            else:
                offset,end=window[0]-start,window[1]-start
        if meal=="dinner" and tag=="mt" and any(suspect_dinner(r,m) for m,r in rows):
            rows=[]
        points=sorted((m-offset,r["expected"],r["actual"],r["before"]) for m,r in rows
                      if offset<=m<end and m-offset<=40)
        pace = None
        typical = None
        if points:
            typical = round(median(p[3] for p in points))
            initial=[]
            for point in points:
                if point[0]>20 or point[3]!=opened.get(key):
                    break
                initial.append(point)
            if raised is not None and key in opened and max(p[3] for p in points)>=opened[key]+20:
                raised.add(n)
            # Prefer 12+ minutes at the actual opening bid. Short runs remain mixed evidence.
            if initial and initial[-1][0]-(initial[0][0] if meal=="dinner" else 0)>=12:
                points=initial
            last = points[-1]
            # Dinner totals include lunch. Measure only the increment after the first observation.
            first = points[0] if meal=="dinner" else (0,0,0,0)
            if last[0]-first[0]>=12 and first[0]<=12 and last[1]>first[1] and last[2]>=first[2]:
                pace = round((last[2]-first[2])/(last[1]-first[1]),2)
        records.append([n,opened.get(key),pace,typical, int(workday(d,calendar)==workday(now.date(),calendar))])
    return records


def rapid_cap_count(state, now, meal, recent, tag=None):
    # Require a real opening, an early observed ceiling, and late underdelivery.
    start, duration = (630,120) if meal=="lunch" else (1020,180)
    days = {now.date()-timedelta(days=r[0]):[] for r in recent if r[4] and r[1] is not None}
    for row in state.get("logs",[]):
        if row.get("type")!="decision" or row.get("simulation") is not False or row.get("opening"):
            continue
        t = datetime.fromtimestamp(row["at"]/1000)
        m = t.hour*60+t.minute-start
        if t.date() in days and 0<=m<duration and all(type(row.get(k)) is int for k in ("before","expected","actual")):
            days[t.date()].append((m,row))
    count = 0
    for rows in days.values():
        offset,stop=0,duration
        if tag=="el" and meal=="dinner":
            window=dinner_window(r for _,r in rows)
            if window is None:
                continue
            offset,stop=window[0]-start,window[1]-start
        points=sorted((m-offset,r["before"],r["expected"],r["actual"]) for m,r in rows if offset<=m<stop)
        if not points or points[0][0]>12 or points[-1][0]<stop-offset-12:
            continue
        _,_,base,spent = points[0] if meal=="dinner" else (0,0,0,0)
        _,bid,target,actual = points[-1]
        if (bid==110 and target>base and 0<=actual-spent<.95*(target-base)
                and any(m<=15 and b==110 and a<e for m,b,e,a in points)):
            count+=1
    return count


def slow_openings(state, now, meal, recent, base):
    """Count comparable days with a real early deficit and confirmed net raises."""
    start = 630 if meal == 'lunch' else 1020
    days = {(now.date()-timedelta(days=r[0])):[] for r in recent
            if r[1]==base and r[3] is not None and r[3]>=base+20}
    for r in state.get('logs',[]):
        if r.get('type') not in ('decision','verified') or r.get('opening') or r.get('simulation'):
            continue
        t = datetime.fromtimestamp(r['at']/1000)
        if t.date() in days and 0<=t.hour*60+t.minute-start<=20:
            days[t.date()].append(r)
    hits = 0
    for rows in days.values():
        bid, first, decision = base, None, None
        for r in sorted(rows,key=lambda x:x['at']):
            if r.get('type')=='decision':
                decision = None
                if r.get('simulation') is not False or r.get('before')!=bid:
                    break
                if not all(type(r.get(k)) is int for k in ('actual','expected','readAt','budget','after')):
                    continue
                if not 0<=r['at']-r['readAt']<=300000 or not 0<=r['actual']<r['budget']:
                    continue
                stamp = datetime.fromtimestamp(r['readAt']/1000)
                minute = stamp.hour*60+stamp.minute-start
                if minute<0:
                    continue
                if first is None:
                    first = r
                if r['budget']!=first['budget'] or r.get('scope')!=first.get('scope'):
                    break
                if r['after']<=bid:
                    continue
                if bid==base:
                    actual = r['actual']-(first['actual'] if meal=='dinner' else 0)
                    expected = r['expected']-(first['expected'] if meal=='dinner' else 0)
                    if minute<3 or actual<0 or expected-actual<100 or actual*5>=expected*4:
                        break
                decision = r
            elif (decision and 0<=r['at']-decision['at']<=120000 and
                  all(r.get(k)==decision.get(k) for k in ('before','after','scope','budget'))):
                bid = r['after']
                decision = None
                if bid>=base+20:
                    hits += 1
                    break
    return hits


def prepare(now,meal,data):
    inputs = {}
    schedule=ai.meal.load(ai.ROOT/'config/promo_budget_overrides.json').get('longxia',{}).get('calendar',{})
    calendar={**schedule.get('chinaHolidays',{}),**dict.fromkeys(schedule.get('chinaAdjustedWorkdays',{}),'上班')}
    try:
        if __package__:
            from . import bid_learning
        else:
            import bid_learning
        learned=bid_learning.evidence(ai.ROOT/'outputs/bid_learning',now.date(),meal)
    except (TypeError,KeyError,ValueError,AttributeError,OSError):
        learned={}
    for key,value in data.items():
        tag,ident = key.split(":")
        if not re.fullmatch(r"[a-zA-Z0-9-]+",ident):
            raise ValueError("invalid shop")
        folder = ai.FLEET if tag=="mt" else ai.BASE/"xiong-eleme-fleet"
        state=ai.meal.load(folder/f"state-{ident}.json")
        raised=set()
        records = [r for r in history(state,now,meal,calendar=calendar,raised=raised,tag=tag) if r[4]]
        # The observed bid before an edit and reported consumption are real even in
        # preview rounds. Never use the simulated "after" field as an opening price.
        observed = [r for r in history(state,now,meal,observations=True,calendar=calendar,tag=tag) if r[4]]
        confirmed = sum(r[2] is not None for r in records)
        base = records[0][1] if records else 50
        snap=state.get("lastSnapshot") or {}
        low=snap.get("minBid") if tag=="el" and str(snap.get("storeId"))==ident else None
        floor=low if type(low)==int and 30<=low<=110 and low%10==0 else 30
        base=max(floor,base)
        if confirmed<3:
            records=observed
        matched = [r for r in records if r[4] and r[2] is not None]
        usable = [r for r in records if r[2] is not None]
        recent = (matched if len(matched)>=3 else usable)[:7]
        speeds = [r[2] for r in recent]
        # Incomplete days may contribute the last confirmed price, never a fake zero.
        inputs[key] = [tag,base,records[0] if records and records[0][0]==1 else None,
                       len(speeds),round(median(speeds),2) if speeds else None,
                       [r[3] for r in recent],None,None,confirmed,
                       [[r[1],r[2],r[3]] for r in recent],rapid_cap_count(state,now,meal,recent,tag) if confirmed>=3 else 0,learned.get(key) if confirmed>=3 and any(r[0]==1 for r in recent) and workday(now.date(),calendar)==workday(now.date()-timedelta(days=1),calendar) else None,
                       floor,any(r[0] in raised and r[2]>1 for r in recent),
                       slow_openings(state,now,meal,recent,base) if tag=='mt' and confirmed>=3 else 0]
    return inputs


def plan(now,meal,inputs,live):
    doc = dict(schema=1,mode="live" if live else "preview",day=now.date().isoformat(),
               meal=meal,at=int(now.timestamp()*1000),provider="history",errors={},rows={})
    if not inputs:
        raise ValueError("no stores")
    prompt = ("仅作此次"+("午餐" if meal=="lunch" else "晚餐")+"开场价判断，禁止工具。按每个编号独立决定相对上次开场价调几档。"
              "只输出JSON对象，键为全部编号字符串，值只能是整数-1、0或1，每档一角。"
              "两个平台都只看同餐段消耗速度和出价，结合昨日和同类日。持续慢则加，显著快则降，矛盾或不足则维持。"
              "输入[平台,上次开场分,昨日[距今天数,开场分,前40分钟内实际与计划消耗比,期间典型出价分,是否同类日],"
              "近期样本数,近期速度中位数,对应典型出价分列表,有完整实盘开场记录的天数,近七次[开场分,消耗比,典型出价分],同类日首15分钟封顶且末段仍封顶未达95%次数,昨日同餐已确认调整后可比区间的[前40分钟加价后仍偏慢次数,全餐加价后仍偏慢次数,降价后未增次数,过调次数]]。仅在近期多日速度也偏慢时将昨日早段反复落后作为上调参考，反向频繁先保守，单日记录不得单独决定。至少两次且近期持续慢优先加一档。实盘不足3天时速度包含平台观察值，不推断因果。多次消耗慢且典型出价比开场高时优先上调一档，反之同理。"
              +json.dumps(dict(enumerate([list(v[:6])+list(v[8:12]) for v in inputs.values()])),allow_nan=False))
    choices = {}
    for provider in ("Codex","Antigravity"):
        try:
            choices = json.loads(ai.invoke(provider,prompt))
            if (not isinstance(choices,dict) or set(choices)!=set(map(str,range(len(inputs)))) or
                    any(type(v) is not int or v not in (-1,0,1) for v in choices.values())):
                raise ValueError()
            doc["provider"]=provider
            break
        except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
            doc["errors"][provider]=type(exc).__name__
            choices={}
    for i,(key,(_,base,yesterday,n,speed,_,_,_,confirmed,*_)) in enumerate(inputs.items()):
        delta = choices.get(str(i),0)
        capped = inputs[key][10] if len(inputs[key])>10 else 0
        if choices and capped>=2 and confirmed>=3 and speed is not None and speed<.95:
            delta=1
        # A single slow day is insufficient evidence to increase. Never chase an overspent opening.
        if speed is None or n<3 or (delta>0 and (n<2 or speed>=0.95 or
                (yesterday and yesterday[2] is not None and yesterday[2]>1.1))):
            delta=0
        if delta<0 and speed<=1 and not (yesterday and yesterday[2] is not None and yesterday[2]>1.1):
            delta=0
        slow=inputs[key][14] if len(inputs[key])>14 else 0
        # A mixed-price 40 minute speed is not the speed at the initial bid.
        correction = bool(choices and inputs[key][0]=='mt' and confirmed>=3 and n>=3 and
                          slow>=2 and delta>=0 and base<110)
        if correction:
            delta=1
        floor=inputs[key][12] if len(inputs[key])>12 else 30
        protected=len(inputs[key])>13 and inputs[key][13]
        if confirmed<3 and len(inputs[key])>12:
            delta=0
        if delta<0 and protected:
            delta=0
        doc["rows"][key]=dict(slowOpenings=slow,corrected=correction,floor=floor,protected=protected,base=base,bid=max(floor,min(110,base+delta*10)),samples=n,speed=speed,confirmed=confirmed,rapidCaps=capped,learning=inputs[key][11] if len(inputs[key])>11 else None)
    return doc
