"""Balance evidence for the two fleets. No budget, bid or switch writes."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get("OPERATION_ROOT", Path(__file__).resolve().parents[1]))
BASE = Path.home() / "Library/Application Support"
EL = BASE / "xiong-eleme-fleet"
MT = BASE / "xiong-dianjin-fleet-test"
OUT = ROOT / "outputs/bid_funds"
CACHE = EL / "balances.json"


def load(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False))
    temp.chmod(0o600)
    temp.replace(path)


def collect(ids):
    sys.path.insert(0, str(ROOT / "store-inspection"))
    import cdp_eleme_balance as balance
    from eleme_browser_lock import browser_lock
    url = balance.cdp.debug_url(balance.cdp.load_config())
    if url != "http://127.0.0.1:9222":
        raise ValueError("总部浏览器配置异常")
    with browser_lock("9222", "推广余额核对", wait_seconds=8):
        subprocess.run([sys.executable, str(ROOT / "scripts/eleme_nationwide_guard.py"),
                        "--debug-url", url, "--caller", "推广余额核对"], check=True, timeout=95)
        at = int(time.time()*1000)
        payload, _ = balance.collect_balance_payload(25)
        rows = balance.parse_shop_rows(payload or {})
        shops = {r["store_id"]:dict(value=round(r["balance"]*100), at=at)
                 for r in rows if r.get("balance_field") == "adBalance.totalWithoutCard"}
        if len(ids)!=16 or set(shops)!=ids or len(rows)!=len(shops):
            raise ValueError("门店或余额字段不完整")
        return dict(at=at, shops=shops)


# Match the bound plan, never the shared headquarters account alone.
AUTO_FUNDED = {
    "45170840|5650880|cpc-manual",    # 朝阳门 B2
    "59447797|26047144|cpc-manual",   # 银泰城
    "229262133|27259618|cpc-manual",  # 万象城
    "250627104|29363511|cpc-manual",  # 金融城
    "267168671|32022526|cpc-manual",  # 保利中心
}


def auto_funded(tag, state):
    binding = state.get("config", {}).get("fleet", {}).get("binding") or {}
    return tag == "mt" and binding.get("key") in AUTO_FUNDED


def store_name(name):
    return "丽泽店" if name == "丽泽门店" else name


def budget_map(doc, now):
    mark = doc["longxia"]["calendar"]["chinaHolidays"].get(str(now.date()))
    weekend = not re.search("班|调休工作", mark) if mark else now.weekday()>=5
    return {(p, store_name(x["name"])):v["weekend" if weekend else "weekday"]
            for x in doc["budgetSettings"]["entries"] for p,v in x["platforms"].items()}


def check(value, at, now, need):
    if type(value)!=int or type(at)!=int or not 0<=now-at<=1200000:
        return "待核实"
    if value<=0:
        return "已用尽"
    if need is not None and value<need:
        return "偏低"
    return ""


def opening_ok(state, day, meal):
    return any(k.endswith(f"|{day}|{meal}") and v.get("bid") is not None and v.get("bid")==v.get("target")
               for k,v in state.get("openingBids",{}).items())


def flat(state, now, start):
    rows = [r for r in state.get("logs",[]) if r.get("type")=="decision" and
            not r.get("opening") and r.get("simulation") is False and
            max(now-22*60000,start)<=r["at"]<=now and type(r.get("actual"))==int and type(r.get("expected"))==int]
    rows.sort(key=lambda r:r["at"])
    return (len(rows)>=3 and rows[-1]["at"]-rows[-3]["at"]>=330000 and
            rows[-1]["expected"]>rows[-3]["expected"] and rows[-1]["expected"]>rows[-1]["actual"]
            and len({r["actual"] for r in rows[-3:]})==1)


def hours_check(tag, state, snap, day, lunch):
    start, end = (630,750) if lunch else (1020,1200)
    if tag=="el":
        delivery = state.get("delivery") or {}
        hours = delivery.get("hours") if delivery.get("day")==day else None
        partial = False
    else:
        text = (snap.get("deliveryHours") or "") if snap.get("day")==day else ""
        delivery = state.get("delivery") or {}
        if not text and delivery.get("day")==day:
            text = delivery.get("text") or ""
        hours = [(int(a)*60+int(b),int(c)*60+int(d))
                 for a,b,c,d in re.findall(r"(\d{1,2}):(\d\d)\s*[-–—至~]\s*(\d{1,2}):(\d\d)",text)] or None
        partial = "等" in text or "…" in text
    if hours is None:
        return None
    spans = [(max(a,start),min(b,end)) for a,b in hours if a<end and b>start]
    if partial and not spans:
        return None
    if sum(b-a for a,b in spans)>=end-start:
        return ""
    shown = "、".join(f"{a//60:02}:{a%60:02}–{b//60:02}:{b%60:02}" for a,b in spans)
    if partial:
        return "仅显示"+shown+"等，需核实完整投放时段"
    return "调价窗口内可投 "+(shown or "无重叠时段")


def balance_alert(tag, status, stale, minute, last_batch):
    if status != "待核实":
        return bool(status)
    if stale < 3:
        return False
    if tag != "mt":
        return True
    # Let the serial pre-meal sweep finish. During opening, old readings
    # naturally age out before the first in-service pass.
    end, start = (600, 630) if minute < 900 else (985, 1020)
    if minute < start:
        return end <= minute < end + 5 and last_batch is None
    return last_batch is None or minute - last_batch >= 15


def main(live=False, probe=False):
    now = datetime.now()
    minute = now.hour*60+now.minute
    lunch = minute<900
    day, meal = str(now.date()), "lunch" if lunch else "dinner"
    if live and not (589<=minute<=750 or 969<=minute<=1200):
        return
    ms = int(now.timestamp()*1000)
    start = ms-((minute-(630 if lunch else 1020))*60+now.second)*1000
    path = OUT/f"{day}-{meal}.json"
    old = load(path)
    cache = load(CACHE)
    budgets = budget_map(load(ROOT/"config/promo_budget_overrides.json"),now)
    stores = []
    ids = set(load(EL/"mode.json")["shops"])
    covered = set()
    for tag,folder,file,field in [("mt",MT,"fleet-public-status.json","id"),("el",EL,"eleme-fleet-status.json","shopId")]:
        for s in load(folder/file).get("stores",[]):
            i = str(s[field])
            if not i.isalnum() or (tag=="mt" and (s.get("paused") or s.get("status")=="inspection_paused")) or (tag=="el" and i not in ids):
                continue
            st = load(folder/f"state-{i}.json")
            if tag=="el":
                covered.add(i)
                if i=="1341993161" and (s.get("paused") or (st.get("lastSnapshot") or {}).get("status")=="paused"):
                    continue
            stores.append((tag,i,s,st,flat(st,ms,start)))
    age = ms-cache.get("at",0)
    urgent = any(tag=="el" and (idle or cache.get("shops",{}).get(i,{}).get("value")==0)
                 for tag,i,s,st,idle in stores)
    error = False
    if probe or (live and (age<0 or age>=(5 if urgent else 14)*60000) and ms>=old.get("retry",0)):
        try:
            cache = collect(ids)
            if live:
                save(CACHE, cache)
            ms = int(time.time()*1000)
        except TimeoutError:
            error = True
        except Exception:
            if probe:
                raise
            error = True
            # Do not hammer a failed nationwide/identity check or a restricted page.
            old["retry"] = ms+30*60000
    rows, alerts = {}, {}
    last_batch = old.get("mtUnverifiedMinute")
    empty = set(old.get("empty",[]))
    for tag,i,s,st,idle in stores:
        key = tag+":"+i
        platform = "美团" if tag=="mt" else "饿了么"
        name = store_name(s["name"])
        label = ("美团" if tag=="mt" else "淘宝")+name
        budget = budgets[platform,name]["lunchBudget" if lunch else "dailyBudget"]
        snap = (st.get("fleetSnapshot") if tag=="mt" else st.get("lastSnapshot")) or {}
        spend = snap.get("spend") if snap.get("day")==day else None
        need = max(0,budget-spend) if type(spend)==int else (budget if lunch else None)
        funds = (st.get("fleetBalance") or {}) if tag=="mt" else cache.get("shops",{}).get(i,{})
        value, at = funds.get("value"), funds.get("at")
        automatic = auto_funded(tag,st)
        status = "" if automatic else check(value,at,ms,need)
        if automatic:
            empty.discard(key)
        if status=="已用尽" and need!=0:
            empty.add(key)
        ready = opening_ok(st,day,meal)
        rows[key] = dict(name=name,autoFunded=automatic,value=value,at=at,need=need,status=status,opening=ready,flat=idle,
                         promotion=snap.get("status"),spend=spend)
        prior = old.get("rows",{}).get(key,{})
        stale = prior.get("stale",0)+1 if status=="待核实" and 0<ms-old.get("at",0)<=6*60000 else int(status=="待核实")
        hours = hours_check(tag,st,snap,day,lunch)
        rows[key].update(stale=stale,hours=hours)
        if hours and need!=0 and snap.get("status")=="running":
            alerts[key+"时段"] = label+" "+hours
        change = st.get("externalChange") or {}
        if start<=change.get("at",0)<=ms:
            for field,title in (("bid","出价"),("budget","预算")):
                if field in change:
                    before,after = change[field]
                    alerts[key+field+str(change["at"])] = label+f" {title}变化 {before/100:.2f}→{after/100:.2f}元，来源待核实"
        if need!=0 and balance_alert(tag,status,stale,minute,last_batch):
            detail = f"余额{value/100:.2f}元，计划还需{need/100:.2f}元" if status=="偏低" else "余额"+status
            if status=="待核实":
                reason = "记录超过20分钟" if type(at)==int and ms-at>1200000 else "缺少有效读数"
                detail = f"余额待核实（{reason}，未确认缺钱）"
            alerts[key+status] = label+" "+detail
        if not ready and need!=0 and status!="已用尽" and (620<=minute<=634 or (1008 if tag=="el" else 1035)<=minute<=1039):
            alerts[key+"开场"] = label+" 开场价待确认"
        if idle and status!="已用尽" and need and (snap.get("status")!="running" or stale>=3):
            alerts[key+"停花"] = label+" 消耗未增长，请核对投放状态"+("" if automatic else "与余额")
    if error:
        alerts["淘宝余额读取"] = "淘宝闪购本轮余额采集未完成，请查看上次读数时间"
    if covered!=ids or not ids:
        alerts["淘宝门店范围"] = f"淘宝闪购本轮门店清单匹配 {len(covered)}/{len(ids)} 家，暂无法核对全部门店"
    if not any(t=="mt" for t,*_ in stores):
        alerts["美团门店范围"] = "美团本轮未取得可巡检门店，请核对门店清单"
    sent = set(old.get("sent",[]))
    new = alerts.keys()-sent
    if live and new:
        body = "【推广巡检】"+("午餐" if lunch else "晚餐")+"需留意\n"+"\n".join(alerts[k] for k in sorted(new))
        body += "\n请核对余额、投放时段及开场状态，余额用尽时停止调价。\n"+now.strftime("%H:%M")
        if subprocess.run([sys.executable,str(ROOT/"scripts/ops_notify.py"),body],timeout=55).returncode==0:
            sent.update(new)
            if any(k.startswith("mt:") and k.endswith("待核实") for k in new):
                last_batch = minute
    doc = dict(at=ms,mtUnverifiedMinute=last_batch,retry=old.get("retry",0),rows=rows,empty=sorted(empty),sent=sorted(sent))
    if live:
        save(path,doc)
    print("门店",len(rows),"余额记录",len(cache.get("shops",{})),"提醒项",len(new),"读取失败",error)


if __name__=="__main__":
    main(sys.argv[1:]==["--scheduled"],sys.argv[1:]==["--probe"])
