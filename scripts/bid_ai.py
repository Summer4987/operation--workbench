"""Emit short-lived control limits only. No credentials, platform or budget writes."""
import csv
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from statistics import mean

if __package__:
    from . import longxia_advisor as ai, opening_ai
else:
    import longxia_advisor as ai, opening_ai

OUT = ai.ROOT / "outputs/bid_ai"
OPENINGS = {588:"lunch",978:"dinner"}
SLOTS = [*range(628, 750, 3), *range(1018, 1200, 3)]


def short(name):
    return name.replace("丽泽门店", "丽泽").rstrip("店")


def collect(now):
    today = now.date().isoformat()
    dates = [(now.date()-timedelta(days=n)).isoformat() for n in (1,8,15,22,29,36)]
    history = {}
    for file in (ai.ROOT/"business-report-dashboard/data").glob("*unified_daily.csv"):
        with file.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row["date"] not in dates or row["platform"] != "美团":
                    continue
                history[row["platform"],short(row["store"]),row["date"]] = [
                    float(row[k]) if row.get(k) else None for k in
                    ("orders","impressions","visit_conversion","order_conversion","new_customer_orders")]
    mt = ai.meal.load(ai.FLEET/"fleet-public-status.json")
    el = ai.meal.load(ai.BASE/"xiong-eleme-fleet/eleme-fleet-status.json")
    allow = ai.meal.load(ai.BASE/"xiong-eleme-fleet/mode.json")
    prior = ai.meal.load(OUT/"current.json")
    last = prior.get("samples",{}) if prior.get("day")==today and prior.get("meal")==("lunch" if now.hour<15 else "dinner") else {}
    result = {}
    for tag,platform,doc,field in [('mt','美团',mt,'id'),('el','饿了么',el,'shopId')]:
        for s in doc.get("stores",[]):
            if s.get("paused") or s.get("status") == "inspection_paused":
                continue
            if tag == "el" and str(s[field]) not in allow.get("shops",[]):
                continue
            name = short(s["name"])
            yesterday, avg = None, None
            if tag == "mt":
                values = [history.get((platform,name,d),[None]*5) for d in dates]
                avg = []
                for column in zip(*values[1:]):
                    known = [x for x in column if x is not None]
                    avg.append(round(mean(known),4) if len(known)>=3 else None)
                yesterday = values[0]
            timestamp = (s.get("dataUpdatedAt",s.get("snapshotAt")) if tag=="mt" else doc.get("generatedAt")) or 0
            live = None
            if (doc.get("day")==today and -5<=now.timestamp()-timestamp/1000<=300
                    and not doc.get('error') and not s.get("pending")
                    and all(type(s.get(k)) is int for k in ("spend","expected","bid"))):
                live = [s[k] for k in ("spend","expected","bid")]
            key = tag+":"+str(s[field])
            if key in result:
                raise ValueError("duplicate")
            # Compare distinct platform observations, never count a repeated snapshot twice.
            sample = None
            change = None
            if live is not None:
                sample = [timestamp,*live,s.get("platformBudget")]
                old = last.get(key)
                if old and old[4]==sample[4] and 60000<=timestamp-old[0]<=1200000 and live[0]>=old[1]:
                    change = [round((timestamp-old[0])/60000,1),live[0]-old[1],live[1]-old[2],live[2]-old[3]]
                live = [*live,sample[4]-live[0] if type(sample[4]) is int else None]
            result[key] = [tag,live,yesterday,avg,change,sample]
    return result


def parse(raw,keys):
    rows = json.loads(raw)
    if not isinstance(rows,dict) or set(rows)!=set(map(str,range(len(keys)))):
        raise ValueError()
    out = {}
    for i,key in enumerate(keys):
        r = rows[str(i)]
        if (not isinstance(r,list) or len(r)!=4 or any(type(x) is not int for x in r)
                or r[0] not in (0,10,20) or r[1] not in (10,20) or not 0<=r[2]<=6 or r[3] not in (3,5,10)):
            raise ValueError()
        out[key] = r
    return out


def allow_lunch_catchup(entry, row):
    # This is a ceiling for the runner's independent live decision, never an order.
    tag, current, _, _, change, _ = entry
    if tag != "mt" or row[2] != 5 or row[0] != 0:
        return
    if current is not None:
        spend, target, bid, remaining = current
        gap = target - spend
        if gap < 100 or bid >= 110 or remaining is None or remaining <= 0:
            return
        if change:
            minutes, spent, planned, _ = change
            if planned < 0 or (spent - planned) * 10 >= gap * minutes:
                return
    # Missing AI observations defer to the engine's gap and pace checks.
    row[0] = 10
    row[3] = 5


def build(now,data,live):
    lunch = now.hour<15
    doc = dict(schema=1,mode="live" if live else "preview",at=int(now.timestamp()*1000),
               day=now.date().isoformat(),meal="lunch" if lunch else "dinner",rows={},errors={},provider=None)
    if not data:
        return doc
    doc["samples"] = {k:v[-1] for k,v in data.items() if v[-1]}
    inputs = [[tag,current,None,None,change] if tag=="el" else [tag,current,yesterday,avg,change]
              for tag,current,yesterday,avg,change,_ in data.values()]
    prompt = ("禁止工具。按每个编号独立选择下一轮的条件调价策略。严格只输出JSON对象，"
              "每个编号一个数组[落后时允许加几分,超前时降几分,依据编号,加价后观察分钟]，如{\"0\":[10,20,0,5]}。"
              "加价选0/10/20，降价选10/20。依据0按计划，1转化弱，2成本高，3承接好，4曝光弱，5样本不足，6消耗快。"
              "观察分钟只选3/5/10。以下经营指标和转化判断仅适用于mt。mt开场落后且增量缓慢、有转化支撑才选3；已加价见效、速度快或证据不足选5或10。"
              "mt虽落后但消耗增量已快于目标增量时先算追平时间，10分钟可追上则选加0；避免先压低后猛追。"
              "优先均匀跟随各自模板累计目标，防止提前烧完。超前明显选降20，mt落后但转化差可暂缓加价，"
              "禁止因缺失数据判断销量为零。数据为[平台,当前[消耗分,目标分,出价分,平台剩余分],昨日,之前五周同期均值,相对上次[间隔分钟,新增消耗分,新增目标分,出价变化分]]，"
              "el只按分时消耗达成调价，不考虑任何经营指标。el加价字段填10占位，执行端按实时差距分10、20、30三档，依据只选0；开场增量慢选3，否则选5。能否追平由执行端实时判断。"
              "经营列为单量、曝光、进店率、下单率、新客订单。mt美团，el饿了么。"
              + ("mt午餐加价只选0或10，给午高峰留预算。" if lunch else "晚餐同样控速。")
              + now.strftime("%H:%M")+json.dumps(dict(enumerate(inputs)),allow_nan=False))
    for provider in ("Codex","Antigravity"):
        try:
            rows = parse(ai.invoke(provider,prompt,timeout=75),data)
            for key,row in rows.items():
                if data[key][0] == "el":
                    # Live gap, pace, freshness and cooldown checks stay in the runner.
                    # Never let a model veto a needed raise on this platform.
                    row[0] = 30  # ceiling in cents, not a requested step
                    row[2] = 0
                    row[3] = min(row[3],5)
                if row[3]==3 and (not data[key][4] or not 630<=now.hour*60+now.minute<675):
                    row[3]=5
                if lunch and data[key][0] == "mt":
                    row[0] = min(row[0],10)
                    if 628 <= now.hour*60+now.minute < 750:
                        allow_lunch_catchup(data[key], row)
            doc.update(provider=provider,rows=rows)
            break
        except (RuntimeError,ValueError,OSError,subprocess.SubprocessError) as exc:
            doc["errors"][provider] = type(exc).__name__
    return doc


def main():
    now = datetime.now()
    live = sys.argv[1:]==["--scheduled"]
    opening = next((m for t,m in OPENINGS.items() if 0<=now.hour*60+now.minute-t<5),None) if live else None
    if sys.argv[1:] in (["--opening-lunch"],["--opening-dinner"]):
        opening = sys.argv[1].split("-")[-1]
    if live and not opening and not any(0<=now.hour*60+now.minute-t<2 for t in SLOTS):
        return
    os.umask(0o077)
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/("lock" if live else "test-lock")).open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_NB|fcntl.LOCK_EX)
        if opening:
            path = OUT/(("opening-" if live else "preview-opening-")+opening+".json")
            if live and ai.meal.load(path).get("day")==now.date().isoformat():
                return
            inputs = opening_ai.prepare(now,opening,collect(now))
            doc = opening_ai.plan(now,opening,inputs,live)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(doc))
            temp.replace(path)
            if live:
                (OUT/(doc["day"]+"-"+opening+".json")).write_text(json.dumps(dict(doc,inputs=inputs)))
            print(opening,doc["provider"],len(doc["rows"]),doc["errors"])
            return
        try:
            data = collect(now)
            doc = build(now,data,live)
        except Exception:
            data = {}
            doc = build(now,{},live)
            doc["errors"]["input"] = "invalid"
        path = OUT/("current.json" if live else "preview.json")
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(doc))
        temp.replace(path)
        if live:
            with (OUT/(doc["day"]+".jsonl")).open("a") as log:
                log.write(json.dumps(dict(doc,inputs=data))+"\n")
        print(now.isoformat(),doc["provider"],doc["errors"],{tag:sum(k.startswith(tag+":") for k in doc["rows"]) for tag in ("mt","el")})
        return 0 if doc["provider"] else 1


if __name__=="__main__":
    sys.exit(main())
