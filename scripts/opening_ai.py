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


def history(state, now, meal, observations=False):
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
        if day not in days or (not observations and day not in opened) or not 0<=minute<=40:
            continue
        if all(type(r.get(k)) is int for k in ("expected","actual","before")):
            days[day].append((minute,r["expected"],r["actual"],r["before"]))
    records = []
    for n,d in enumerate(dates,1):
        key = d.isoformat()
        if key not in opened and not (observations and days[key]):
            continue
        points = sorted(days[key])
        pace = None
        typical = None
        if points:
            typical = round(median(p[3] for p in points))
            last = points[-1]
            # Dinner totals include lunch. Measure only the increment after the first observation.
            first = points[0] if meal=="dinner" else (0,0,0,0)
            if last[0]-first[0]>=12 and first[0]<=12 and last[1]>first[1] and last[2]>=first[2]:
                pace = round((last[2]-first[2])/(last[1]-first[1]),2)
        records.append([n,opened.get(key),pace,typical, int((d.weekday()<5)==(now.weekday()<5))])
    return records


def prepare(now,meal,data):
    inputs = {}
    for key,value in data.items():
        tag,ident = key.split(":")
        if not re.fullmatch(r"[a-zA-Z0-9-]+",ident):
            raise ValueError("invalid shop")
        folder = ai.FLEET if tag=="mt" else ai.BASE/"xiong-eleme-fleet"
        state=ai.meal.load(folder/f"state-{ident}.json")
        records = history(state,now,meal)
        # The observed bid before an edit and reported consumption are real even in
        # preview rounds. Never use the simulated "after" field as an opening price.
        observed = history(state,now,meal,observations=True)
        confirmed = sum(r[2] is not None for r in records)
        base = records[0][1] if records else 50
        if confirmed<3:
            records=observed
        matched = [r for r in records if r[4] and r[2] is not None]
        usable = [r for r in records if r[2] is not None]
        recent = (matched if len(matched)>=3 else usable)[:7]
        speeds = [r[2] for r in recent]
        # Incomplete days may contribute the last confirmed price, never a fake zero.
        inputs[key] = [tag,base,records[0] if records and records[0][0]==1 else None,
                       len(speeds),round(median(speeds),2) if speeds else None,
                       [r[3] for r in recent],*([None,None] if tag=="el" else value[2:4]),confirmed]
    return inputs


def plan(now,meal,inputs,live):
    doc = dict(schema=1,mode="live" if live else "preview",day=now.date().isoformat(),
               meal=meal,at=int(now.timestamp()*1000),provider="history",errors={},rows={})
    if not inputs:
        raise ValueError("no stores")
    prompt = ("仅作此次"+("午餐" if meal=="lunch" else "晚餐")+"开场价判断，禁止工具。按每个编号独立决定相对上次开场价调几档。"
              "只输出JSON对象，键为全部编号字符串，值只能是整数-1、0或1，每档一角。"
              "目标按分时计划均匀花费，留足高峰预算。el只看同餐段消耗速度和出价，持续慢则加、显著快则降，不参考经营指标，经营列为空不影响判断。"
              "仅mt以近期同餐段实际速度为主，昨日及转化为辅。"
              "速度显著快于1优先降，持续慢且转化稳才加；相互矛盾或不足则维持。"
              "输入[平台,上次开场分,昨日[距今天数,开场分,前40分钟内实际与计划消耗比,期间典型出价分,是否同类日],"
              "近期样本数,近期速度中位数,对应典型出价分列表,昨日全天指标,过去五周同星期均值,有完整实盘开场记录的天数]。实盘不足3天时速度包含平台观察值，不推断因果。"
              "指标是订单、曝光、进店率、下单率、新客单量。空值意味着未知。"
              +json.dumps(dict(enumerate(inputs.values())),allow_nan=False))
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
    for i,(key,(_,base,yesterday,n,speed,_,_,_,confirmed)) in enumerate(inputs.items()):
        delta = choices.get(str(i),0)
        # A single slow day is insufficient evidence to increase. Never chase an overspent opening.
        if speed is None or (confirmed<3 and n<3) or (delta>0 and (n<2 or speed>=0.95 or
                (yesterday and yesterday[2] is not None and yesterday[2]>1.1))):
            delta=0
        if delta<0 and speed<=1 and not (yesterday and yesterday[2] is not None and yesterday[2]>1.1):
            delta=0
        doc["rows"][key]=dict(base=base,bid=max(30,min(110,base+delta*10)),samples=n,speed=speed,confirmed=confirmed)
    return doc
