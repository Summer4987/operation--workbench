"""Local evidence only. Model replies are diagnostic categories, never executable bids."""
import json
if __package__:
    from . import operating_scope as scope
else:
    import operating_scope as scope
import subprocess
from datetime import datetime

if __package__:
    from . import longxia_advisor as ai
else:
    import longxia_advisor as ai

LABELS = ("继续观察","复查开场偏低","复查开场偏高","复查加价后仍落后","复查频繁反向","检查到顶后消耗","检查统计更新")


def summarize(logs, now, meal):
    start,end = (630,750) if meal=="lunch" else (1020,1200)
    points, edits, bases, exhausted = [], [], [], None
    for r in sorted(logs,key=lambda x:x["at"]):
        dt = datetime.fromtimestamp(r["at"]/1000)
        minute = dt.hour*60+dt.minute
        if dt.date()!=now.date() or dt>now or not start<=minute<end or r.get("opening"):
            continue
        if r["type"]=="decision" and r.get("simulation") is False and not r.get("message","").startswith("开场") and all(
                type(r.get(k)) is int for k in ("actual","expected","before")):
            if type(r.get("mealBase")) is int:
                bases.append(r["mealBase"])
            if exhausted is None and (r.get("message","").startswith("今日预算已达到") or
                    (type(r.get("budget")) is int and r["actual"]>=r["budget"])):
                exhausted=minute
            points.append([minute,r["actual"],r["expected"],r["before"]])
        if r["type"]=="verified" and all(type(r.get(k)) is int for k in ("before","after")):
            edits.append([minute,r["after"]-r["before"]])
    reversals = sum(a[1]*b[1]<0 for a,b in zip(edits,edits[1:]))
    flags = []
    if points:
        m,x,t,b = points[-1]
        anchor=bases[-1] if bases else points[0][1] if meal=="dinner" else 0
        if t-x>=1000 and (x-anchor)*100<(t-anchor)*85 and b>=110:
            flags.append("封顶落后")
        if len(points)>=3 and m-points[-3][0]>=6 and t-x>=500 and all(p[1]==x for p in points[-3:]):
            flags.append("连续读数不增")
        if reversals>=3:
            flags.append("多次反向")
        if len(points)>=3 and edits and edits[-1][1]>0 and m-edits[-1][0]>=5:
            prev = [p for p in points if p[0]<=edits[-1][0]]
            if prev and t-x>=1000 and t-x>prev[-1][2]-prev[-1][1]:
                flags.append("加价后缺口扩大")
    bids=[p[3] for p in points]
    base=bases[-1] if bases and meal=="dinner" else 0
    ratio=None
    if points:
        actual,target=points[-1][1]-base,points[-1][2]-base
        if meal=="dinner" and not bases:
            actual-=points[0][1]
            target-=points[0][2]
        if target>0 and actual>=0:
            ratio=round(actual/target,4)
    runs=[0,0]
    streak=0
    for _,delta in edits:
        streak=(streak if delta*streak>0 else 0)+(1 if delta>0 else -1)
        runs[0]=max(runs[0],streak)
        runs[1]=max(runs[1],-streak)
    quality=dict(first20Raise=sum(max(0,d) for m,d in edits if m<start+20),
                 maxBid=max(bids,default=None),minBid=min(bids,default=None),
                 raiseRun=runs[0],cutRun=runs[1],exhaustedMinute=exhausted,
                 quickReversals=sum(a[1]*b[1]<0 and b[0]-a[0]<=10 for a,b in zip(edits,edits[1:])),
                 ceilingMinutes=sum(b[0]-a[0] for a,b in zip(points,points[1:]) if a[3]==b[3]==110 and 0<b[0]-a[0]<=10),
                 observedPlanRatio=ratio)
    return dict(points=points,edits=edits,reversals=reversals,flags=flags,quality=quality)


def analyze(rows):
    inputs = []
    for key,r in rows.items():
        # Only fixed fields and numeric trajectories leave this host.
        inputs.append([key.split(":")[0],r["points"],r["edits"],r["flags"]])
    prompt = ("只读复盘，禁止工具。输入按编号为平台、各轮[分钟,实耗分,计划分,原价分]、已确认[分钟,调价分]、提示。"
              "金额为当日累计，晚餐看增量。检查开场、调价后追赶、反向和封顶，不推断因果。"
              "只返回JSON对象，编号映射到以下最需关注的一个类别序号，从0开始。"+
              json.dumps(LABELS,ensure_ascii=False)+json.dumps(dict(enumerate(inputs)),ensure_ascii=False,separators=(',',':')))
    for provider in ("Codex","Antigravity"):
        try:
            reply = json.loads(ai.invoke(provider,prompt,timeout=75))
            if isinstance(reply,dict) and set(reply)==set(map(str,range(len(rows)))) and all(
                    type(v) is int and 0<=v<len(LABELS) for v in reply.values()):
                return provider,{k:LABELS[reply[str(i)]] for i,k in enumerate(rows)}
        except (ValueError,OSError,RuntimeError,subprocess.SubprocessError):
            continue
    return None,{}


def run(out,now,meal,shops,live,check):
    prefix = str(now.date())+"-"+meal
    path = out/(prefix+("-exception" if check else "-review")+".json" if live else "preview-review.json")
    if live and path.exists():
        return 0
    funds = ai.meal.load(out.parent/"bid_funds"/(prefix+".json"))
    empty = set(funds.get("empty",[]))
    rows = {}
    closed = scope.closed_stores(out.parent,str(now.date())) if meal=="dinner" and not check else set()
    for key,s in shops.items():
        if scope.name(s.get("name")) in closed:
            continue
        tag,ident = key.split(":")
        folder = ai.FLEET if tag=="mt" else ai.BASE/"xiong-eleme-fleet"
        state = ai.meal.load(folder/f"state-{ident}.json")
        r = summarize(state.get("logs",[]),now,meal)
        r['quality']['openingConfirmed']=any(k.endswith('|'+now.date().isoformat()+'|'+meal) and v.get('at') and v.get('bid')==v.get('target') for k,v in state.get('openingBids',{}).items())
        if check and (not r["flags"] or now.hour*60+now.minute-r["points"][-1][0]>7):
            continue
        rows[key] = dict(r,fundsExhausted=key in empty,name=s.get("name"),lastSnapshot=[s.get(k) for k in ("spend","expected","bid")])
    if not rows and check:
        return 0
    valid = {k:v for k,v in rows.items() if v["points"] and k not in empty}
    provider,advice = analyze(valid) if valid and live else (None,{})
    advice.update({k:"当餐余额耗尽，排除调价效果评价" for k in rows if k in empty})
    doc = dict(at=now.isoformat(),meal=meal,rows=rows,provider=provider,advice=advice,usage=ai.usage_sink)
    if live and not check:
        safety=ai.meal.load(out.parent/'promo_safety'/(str(now.date())+'.json'))
        doc['recoverySeconds']=[x['end']-x['start'] for x in safety.get('history',[]) if x['platform'].endswith('午餐' if meal=='lunch' else '晚餐')]
        watch=ai.meal.load(out.parent/'ai_watch/auto_state.json')
        doc['watchRuns']=sum(1 for k in ('eleme_fleet','longxia_fleet') for t in watch.get('family_runs',{}).get(k,[]) if datetime.fromtimestamp(t).date()==now.date() and ((datetime.fromtimestamp(t).hour<15)==(meal=='lunch')))
        calls = [ai.meal.load(out/(prefix+suffix+".json")) for suffix in ("","-exception")]+[doc]
        doc["tokens"] = {k:sum(u.get(k,0) for c in calls for u in c.get("usage",[]))
                         for k in ("input_tokens","cached_input_tokens","output_tokens")}
        doc["unmetered"] = sum(bool(c) and not c.get("usage") for c in calls)
        other = ai.meal.load(out/(str(now.date())+"-lunch-review.json")) if meal=="dinner" else {}
        doc["dailyTokens"] = {k:v+other.get("tokens",{}).get(k,0) for k,v in doc["tokens"].items()}
        doc["partialDay"] = bool(doc["unmetered"] or (meal=="dinner" and (not other or other.get("unmetered"))))
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(doc,ensure_ascii=False))
    temp.replace(path)
    print(meal,"exception" if check else "review",len(valid),provider)
    return int(live and not provider and bool(valid))
