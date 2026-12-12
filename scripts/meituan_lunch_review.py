"""Read-only Meituan lunch checks and matched-day review. All amounts here are yuan."""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timedelta
from pathlib import Path


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def records(path):
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


def name(s):
    return s.rstrip("店")


def readbacks(root, day):
    data = {}
    path = root / "outputs/meituan_budget_automation"
    for file in sorted(path.glob(f"*午餐*{day.replace('-', '')}*.json")):
        if "partial" in file.name:
            continue
        doc = load(file)
        if doc.get("mode") != "commit" or doc.get("preflight"):
            continue
        for row in doc.get("results", []):
            key = row.get("keyword", "")
            store = {"第3档口": "中关村", "川湘府": "清河", "雅宝": "朝阳门"}.get(key, name(key))
            if row.get("ok") and row.get("afterBudget") is not None:
                data[store] = float(row["afterBudget"])
    return data


def check(root, fleet, now):
    day = now.date().isoformat()
    am = readbacks(root, day)
    status = load(fleet / "fleet-public-status.json")
    result = {}
    if not -5 <= now.timestamp() - status.get("generatedAt", 0) / 1000 <= 120:
        return {"龙虾店长": "巡检状态过期，无法确认预算"}
    if not status.get("stores"):
        return {"龙虾店长": "未读到门店列表"}
    for item in status.get("stores", []):
        if item.get("paused"):
            continue
        store = name(item["name"])
        if not re.fullmatch(r"[a-zA-Z0-9-]+", item["id"]):
            continue
        state = load(fleet / f"state-{item['id']}.json")
        obs = state.get("platformBudgetObservation") or {}
        if not obs or obs.get("day") != day or obs.get("meal") != "lunch" or not all(isinstance(obs.get(k), int) for k in ("expected","actual")):
            if store in am and now.hour >= 11:
                result[store] = "午餐平台预算尚未读回"
            continue
        expected, actual = obs["expected"]/100, obs["actual"]/100
        before = am.get(store)
        issues = []
        if before is None:
            issues.append("缺上午回读")
        elif before != expected or expected != actual:
            issues.append(f"上午{before:g}、计划{expected:g}、平台{actual:g}元")
        if before is None and expected != actual:
            issues.append(f"计划{expected:g}、平台{actual:g}元")
        keys = state.get("openingBids") or {}
        row = next((v for k,v in keys.items() if k.endswith(f"|{day}|lunch")), None)
        if not row or not row.get("at") or row.get("bid") != row.get("target",50):
            issues.append("开场价与本店目标未核对一致")
        elif datetime.fromtimestamp(row["at"]/1000).strftime("%H:%M") >= "10:30":
            issues.append("开场价确认偏晚")
        if issues:
            result[store] = "、".join(issues)
    return result


def midday(root, day):
    times = {}
    for row in records(root / f"outputs/realtime_order_income/{day}.jsonl"):
        stamp = row.get("generated_at", "")
        if row.get("status") != "ok" or stamp[:10] != day or not re.match(r"1[23]:0[0-4]", stamp[11:16]):
            continue
        for shop in row.get("stores", []):
            n = shop["platforms"].get("美团", {}).get("orders")
            if isinstance(n, int):
                times.setdefault(name(shop["store"]), {}).setdefault(stamp[11:13], n)
    return {j:v["13"]-v["12"] for j,v in times.items() if len(v)==2 and v["13"]>=v["12"]}


def history(root, period):
    # Daily ad spend and margin remain separate from lunch spend and hour snapshots.
    rows = {}
    for file in (root / "business-report-dashboard/data").glob("*unified_daily.csv"):
        with file.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row["platform"] == "美团" and row["date"] in period:
                    n = row.get("new_customer_orders")
                    rows[row["date"], name(row["store"])] = {
                        "orders":int(float(row["orders"])), "new":int(float(n)) if n else None}
    for source, field in (("promo_roi","items"), ("order_margin","rows")):
        for d in load(root / f"outputs/{source}/history.json").get("days", []):
            if d["date"] not in period:
                continue
            for r in d.get(field, []):
                key = d["date"],name(r["store"])
                if key not in rows or r.get("platform","美团") != "美团" or r.get("status") not in ("ok","no_spend"):
                    continue
                if field == "items" and r.get("spend") is not None:
                    rows[key].update(spend=float(r["spend"]), visits=r.get("promo_visits"))
                if field == "rows" and r.get("profit") is not None:
                    rows[key]["gross"] = float(r["profit"])
    for r in rows.values():
        if r.get("visits"):
            r["visit_cost"] = round(r["spend"]/r["visits"], 3)
        if "gross" in r and "spend" in r:
            r["after_ads"] = round(r["gross"]-r["spend"], 2)
    return rows


def review(root, fleet, now):
    day = now.date().isoformat()
    dates = [(now.date()-timedelta(days=i)) for i in range(1,38)]
    dates = [d.isoformat() for d in dates if (d.weekday()<5)==(now.weekday()<5)][:10]
    data = history(root, dates)
    mid = {d:midday(root,d) for d in [day,*dates]}
    pauses = {}
    for suffix in (".1",""):
        for e in records(fleet / ("fleet-events.jsonl"+suffix)):
            if "午餐预算" in e.get("message","") and "暂停" in e["message"] and "回读确认" in e["message"]:
                dt = datetime.fromtimestamp(e["at"]/1000)
                if dt.date()==now.date() and dt.hour < 14:
                    pauses.setdefault(name(e["name"]),dt.strftime("%H:%M"))
    budget = readbacks(root,day)
    status = load(fleet / "fleet-public-status.json")
    stores = {name(i["name"]):i for i in status.get("stores",[]) if i.get("day")==day}
    report = {}
    for j in sorted(set(budget)|set(stores)|set(mid[day])):
        if any(i.get("paused") and name(i["name"]) == j for i in status.get("stores",[])):
            continue
        item = stores.get(j,{})
        spend = item.get("spend")
        at = datetime.fromtimestamp((item.get("snapshotAt") or 0)/1000)
        spend = spend/100 if spend is not None and at.date()==now.date() and 10<=at.hour<14 else None
        prev = [dict(date=d,noon=mid[d].get(j),**data.get((d,j),{})) for d in dates]
        samples = [v["noon"] for v in prev if v["noon"] is not None]
        cap = budget.get(j)
        report[j] = dict(budget=cap,spent=spend,usage=round(spend/cap,4) if cap and spend is not None else None,
                         pause=pauses.get(j),noon=mid[day].get(j),prior=prev,
                         noon_mean=round(sum(samples)/len(samples),2) if len(samples)>=7 else None)
    return report


def digest(report):
    def fmt(x):
        return "缺" if x is None else f"{x:g}"
    def money(x):
        return "缺数据" if x is None else f"{x:.2f}元"
    lines = ["【美团午餐复盘】12至13点单量 / 近10个同类日均值"]
    for j,r in report.items():
        if r["noon"] is not None:
            lines.append(f'{j} {fmt(r["noon"])} / {fmt(r["noon_mean"])}')
    missing = [j for j,r in report.items() if r["noon"] is None]
    if missing:
        lines.append("分时缺数："+"、".join(missing))
    early = [f'{j}{r["pause"]}' for j,r in report.items() if r["pause"] and r["pause"]<"12:30"]
    if early:
        lines.append("提前暂停："+"、".join(early))
    if report:
        date = next(iter(report.values()))["prior"][0]["date"]
        lines.append(f"{date} 全天｜推广进店成本、新客、扣推广后毛利")
    for j in ("中关村","清河","双井","万象城","朝阳门"):
        if j in report:
            v=report[j]["prior"][0]
            new = "缺数据" if v.get("new") is None else f'{v["new"]}人次'
            lines.append(f'{j} {money(v.get("visit_cost"))}、{new}、{money(v.get("after_ads"))}')
    return "\n".join(lines)
