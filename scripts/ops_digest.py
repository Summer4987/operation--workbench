"""Notification assistant. Read existing snapshots only, never call a platform."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

SLOTS = {"09:45": "早报", "13:15": "午报", "20:30": "晚报", "22:00": "日结"}
BOARD = "https://139.155.148.169/operation-workbench/"
LOW = re.compile(r"余额(?:已用尽|不足|偏低|耗尽|为零|[\d.]+元，计划还需)")
ACTION = re.compile(
    r"验证码|扫码登录|未登录|滑块|掉线|登录(?:失效|到期|过期|异常|问题|失败)|重新登录|安全验证|人工验证|掉登录|"
    r"库存(?:预警|不足)|缺货|订货异常|严重异常|严重下滑|大幅下降|订单骤降|营业额骤降|"
    r"(?:预算|推广设置).{0,15}(?:失败[ ]*[1-9]|失败(?![ 0])|未提交|未读回|提交异常|跳过。|未成功|未通过)|"
    r"未恢复|未完全恢复|未确认恢复|仍没恢复|无法恢复|需人工处理|需要人工处理")
CLOCK = re.compile(r"\d{4}-\d\d-\d\d[ T]|\d{1,2}:\d\d(?::\d\d)?")


def classify(text):
    """Return section, immediate message and incident identity. Unknown alerts pass through."""
    head = text.splitlines()[0]
    if head.startswith("【推广巡检】"):
        urgent = [s for s in text.splitlines()[1:] if LOW.search(s) or ACTION.search(s)]
        if not urgent:
            return "巡检", "", ""
        key = head + "|".join(re.sub(r"[\d.]+元", "元", s) for s in sorted(urgent))
        return "巡检", "\n".join([head, *urgent, "请核对相关门店的推广账户和投放状态。"]), key
    if head.startswith(("【自动值守", "【技术值守")):
        task = re.split("尚未|未恢复|未确认|。|，", head.replace("【技术值守】", "").replace("【自动值守｜", "").split("】")[0])[0]
        if re.search("已恢复|已修复|恢复正常|已完成补跑", text) and not re.search("未恢复|未完全恢复|未确认恢复|仍需人工|仍未|仍有|未解决|仍需处理", text):
            return "恢复", "", "值守" + task
        return "值守", text, "值守" + task
    if "手机端" in head and "熊小小助手" in head:
        if re.search("仍没恢复|未恢复|仍未|仍不正常|无法|没有(?:正常)?恢复", text):
            return "手机", text, "手机离线"
        if re.search("已恢复|已正常收消息", head):
            return "恢复", "", "手机离线"
    if head.startswith("【Mac mini 内存守护】"):
        return "系统", text, "内存红灯" if "红灯" in text else "内存黄灯"
    if head.startswith("【实时数据采集成功】"):
        return "采集", "", ""
    if "请到老板工作台核对调查结论和待办" in text:
        return "待办", "", ""
    if head.startswith(("【内核每周", "【内核每日")):
        return "周报", "", ""
    if head.startswith("【上午运营分类报告") and (ACTION.search(text) or LOW.search(text)):
        action = [s for s in text.splitlines() if ACTION.search(s) or LOW.search(s)]
        alert = "【上午运营需处理】\n" + "\n".join(action)
        return "上午", alert, CLOCK.sub("", alert)
    if ACTION.search(text) or LOW.search(text):
        return "紧急", text, CLOCK.sub("", text)[:260]
    if head.startswith(("【实时单量", "【龙虾店长｜门店读取/运行故障", "【淘宝闪购调价｜待核对")):
        return "故障", "", ""
    for prefix, group in (
        ("【上午运营分类报告", "上午"), ("• ", "上午"),
        ("【晚间运营｜推广设置成功", "预算"), ("【经营复盘", "复盘"),
        ("【经营调查", "调查"), ("【龙虾店长 ·", "观察"),
        ("【推广午餐汇总", "午餐"), ("【推广晚餐汇总", "晚餐"),
        ("【美团午餐", "午餐观察"),
        ("【Codex 额度提醒", "系统")):
        if head.startswith(prefix):
            return group, "", ""
    if "毛利分析任务完成" in head:
        return "毛利", "", ""
    if re.search("采集成功|任务完成|已自动恢复|已恢复正常|同步成功|｜成功】", head):
        return "完成", "", ""
    return "其他", text, CLOCK.sub("", text)


def records(path):
    try:
        with path.open() as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield row
                except ValueError:
                    continue
    except FileNotFoundError:
        return


@contextmanager
def locked(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / "lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def enqueue(folder, text, now):
    group, immediate, key = classify(text)
    path = folder / f"{now:%F}.jsonl"
    with locked(folder):
        prior = list(records(path))
        if key == "内存黄灯" and not any(r.get("key") == key for r in prior):
            immediate = ""
        if immediate:
            for row in reversed(prior):
                if row.get("key") != key:
                    continue
                if row["group"] == "恢复":
                    break
                if row["forward"]:
                    immediate = ""
                    break
        row = dict(at=now.isoformat(timespec="seconds"), group=group, text=text,
                   key=key, forward=bool(immediate))
        with path.open("a") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    return immediate


def read(path):
    try:
        return json.loads(path.read_text())
    except (ValueError, OSError):
        return {}


def snapshot(root, day, start, end):
    valid = []
    for row in records(root / "realtime_order_income" / (day + ".jsonl")):
        stamp = row.get("generated_at", "")
        s = row.get("summary") or {}
        targets = row.get("target_stores") or []
        if (stamp[:10] == day and start <= stamp[11:16] <= end and row.get("status") == "ok"
                and targets and s.get("store_count") == len(targets)
                and s.get("platform_store_count") == 2 * len(targets)
                and all(s.get(k) == 0 for k in ("missing_count", "income_missing_count", "account_out_count"))
                and all(isinstance(s.get(k), (int, float)) for k in ("total_orders","total_income"))):
            valid.append(row)
    if not valid:
        return None
    return max(valid, key=lambda r: r["generated_at"])


def totals(row):
    day = row["generated_at"][:10]
    s = row["summary"]
    stores = {i.removesuffix("店") for i in row["target_stores"]}
    orders, income = s["total_orders"], s["total_income"]
    pos = row.get("pospal") or {}
    today = pos.get("today") or {}
    direct = today.get("stores") or []
    names = {i.get("store", "").removesuffix("店") for i in direct}
    if (pos.get("status") == "ok" and today.get("date") == day and len(names) == len(direct) == 5
            and names == {"保利中心","朝阳门","金融城","万象城","银泰城"}
            and not names & stores and all(isinstance(i.get(k), (int, float))
            for i in direct for k in ("orders", "income"))):
        stores |= names
        orders += sum(i["orders"] for i in direct)
        income += sum(i["income"] for i in direct)
    return row["generated_at"][11:16], stores, orders, income


def margin(root, day, as_of):
    doc = read(root / "order_margin/days" / (day + ".json"))
    rows = doc.get("rows") or []
    if (doc.get("date") == day and doc.get("status") == "complete" and rows
            and str(doc.get("generated_at", ""))[:16] <= as_of
            and all(r.get("status") == "ok" for r in rows)):
        try:
            profit = sum(float(i["profit"]) for i in rows)
            return f"订单毛利为{profit:,.2f}元，覆盖{len(set(i['store'] for i in rows))}家店"
        except (ValueError, KeyError, TypeError):
            pass
    return "订单毛利  待核算"


def change(value, unit):
    if not value:
        return "持平"
    amount = f"{abs(value):,.0f}" if unit=="单" or float(value).is_integer() else f"{abs(value):,.2f}"
    return ("多" if value>0 else "少")+amount+unit


def movement(orders, income):
    return f"订单{change(orders,'单')}，营业额{change(round(income,2),'元')}"


def morning(doc, events, profit):
    blocks = []
    metrics = doc.get("metrics") or {}
    n = doc.get("count")
    orders, income = metrics.get("orders"), metrics.get("income")
    if n and orders and income and orders[2]==income[2]==2*n:
        lead = f"昨天{n}家店合计{orders[0]:,.0f}单，营业额{income[0]:,.2f}元。\n比上周同日{movement(orders[1],income[1])}。"
        platforms = doc.get("platforms") or {}
        if platforms and sum(platforms.values())==orders[1]:
            lead += "其中"+"，".join(f"{k}{change(v,'单')}" for k,v in platforms.items())+"。"
        blocks.extend([lead, profit])
        losses = []
        for store in doc.get("stores",[]):
            parts = store.get("parts",[])
            if len(parts)!=2 or store.get("diff") is None:
                continue
            if not all(isinstance(p[side].get("income"),(float,int)) for p in parts for side in ("now","base")):
                continue
            amounts = [sum(p[side]["income"] for p in parts) for side in ("now","base")]
            if amounts[0]<amounts[1]:
                losses.append((amounts[0]-amounts[1],store["store"],store,amounts))
        if losses:
            gap,name,store,amounts = min(losses,key=lambda r:r[0])
            text = f"今天先看{name}。营业额比上周同日少{-gap:,.2f}元，是减少最多的一家。"
            current = store.get("orders")
            if current and current>0 and current>store["diff"]:
                before, after = amounts[1]/(current-store["diff"]), amounts[0]/current
                if round(before,2)>round(after,2):
                    text += f"单均收入从{before:.2f}元降到{after:.2f}元，先核对折扣和订单明细。"
                else:
                    text += f"订单{change(store['diff'],'单')}，先看哪个平台掉单。"
            blocks.append(text)
    else:
        blocks.extend(["昨天的同店经营数据还不完整，暂不比较。",profit])
    reports = [s for r in events if "上午运营分类报告" in r["text"]
               for s in r["text"].splitlines() if s.startswith("总览")]
    if reports:
        stats = re.findall(r"([^，：]+?)\s+(\d+)",reports[-1])
        problems = [f"{key}{num}项" for key,num in stats if int(num) and key!="成功"]
        if problems:
            blocks.insert(0,"上午运营"+"、".join(problems)+"，请先核对未完成项目。")
    else:
        blocks.append("上午运营结果待核对。")
    return blocks


def store_counts(row):
    result = {}
    for store in row.get("stores",[]):
        platforms = store.get("platforms",{})
        if not all(type(platforms.get(p,{}).get("orders")) is int for p in ("美团","饿了么")):
            return {}
        counts = [platforms[p]["orders"] for p in ("美团","饿了么")]
        if sum(counts)!=store.get("orders"):
            return {}
        result[store["store"]] = counts
    if set(result)!=set(row["target_stores"]) or sum(map(sum,result.values()))!=row["summary"]["total_orders"]:
        return {}
    return result


def focus(now, prior, start=None, prior_start=None):
    current, base = store_counts(now), store_counts(prior)
    if not current or current.keys()!=base.keys():
        return ""
    name = min(current,key=lambda k:sum(current[k])-sum(base[k]))
    gap = sum(base[name])-sum(current[name])
    if gap<=0:
        return ""
    text = f"重点看{name}。今天两平台累计比上周同期少{gap}单"
    platform = max(range(2),key=lambda i:base[name][i]-current[name][i])
    label = ("美团","淘宝闪购")[platform]
    text += f"，其中{label}从{base[name][platform]}单降到{current[name][platform]}单。"
    if start and prior_start:
        a,b = store_counts(start),store_counts(prior_start)
        if name in a and name in b:
            now_count = sum(current[name])-sum(a[name])
            last_count = sum(base[name])-sum(b[name])
            if min(now_count,last_count)>=0:
                text += f"两平台晚餐合计{now_count}单，上周同期{last_count}单。"
    if current[name][platform]==0:
        text += f"\n先确认{name}{label}是否正常接单。"
    return text


def promotion(promo):
    plans = []
    for platform,count,actual,plan in re.findall(r"^(美团|淘宝闪购|饿了么)（(\d+)店）：花 (\d+) 元 / 计划 (\d+) 元",promo,re.M):
        if int(plan)>0:
            plans.append((int(plan)-int(actual),platform,int(actual),int(plan)))
    if not plans:
        return "推广消耗待核对。"
    gap,platform,actual,plan = max(plans,key=lambda r:abs(r[0]))
    if not gap:
        return "推广花费与计划持平。"
    text = f"{platform}推广累计花了{actual:,}元，比计划{change(-gap,'元')}。"
    paused = re.findall(r"^• "+platform+r"·(.+?)：推广已暂停",promo,re.M)
    if paused and gap>0:
        text += "、".join(s.removesuffix("店") for s in paused[:3])+"的推广已暂停。"
    return text


def meal_brief(root, day, slot, promo, preview_at):
    lunch = slot=="13:15"
    finish = ("13:00" if lunch else "20:00", slot)
    begin = ("10:30","10:59") if lunch else ("17:00","17:29")
    if preview_at:
        finish = (begin[1] if preview_at<finish[0] else finish[0],min(slot,preview_at))
    end = snapshot(root,day,*finish)
    if not end:
        return ["餐末订单和营业额待核对，暂不判断涨跌。",promotion(promo)]
    stamp,shops,count,money = totals(end)
    total = f"截至{stamp}，{len(shops)}家店今天共{count:,}单，营业额{money:,.2f}元。"
    week = str(datetime.fromisoformat(day).date()-timedelta(days=7))
    prior = snapshot(root,week,*finish)
    start = snapshot(root,day,*begin)
    prior_start = snapshot(root,week,*begin)
    def match(a,b):
        return (a and b and a["generated_at"][11:16]==b["generated_at"][11:16]
                and set(a["target_stores"])==set(b["target_stores"]))
    if lunch and not match(start,prior_start):
        # A delayed 10:30 run cannot stand in for the same window last week.
        a,b = (snapshot(root,dt,"11:00","11:09") for dt in (day,week))
        if match(a,b) and a["generated_at"][11:16]<stamp:
            start,prior_start = a,b
    blocks = []
    comparable = match(end,prior)
    same_window = comparable and match(start,prior_start) and set(start["target_stores"])==set(end["target_stores"])
    if comparable:
        n = len(end["target_stores"])
        diff = [end["summary"][k]-prior["summary"][k] for k in ("total_orders","total_income")]
        if same_window:
            for i,k in enumerate(("total_orders","total_income")):
                diff[i] -= start["summary"][k]-prior_start["summary"][k]
            period = "午餐" if lunch else "晚餐"
            blocks.append(f"{period} {start['generated_at'][11:16]}–{stamp}，{n}家可比店较上周同期{movement(*diff)}。")
        else:
            blocks.append(f"截至{stamp}，{n}家可比店今天累计比上周同期{movement(*diff)}。")
        detail = focus(end,prior,start if same_window and not lunch else None,prior_start)
        if detail:
            blocks.append(detail)
    if start and not comparable and start["generated_at"] < end["generated_at"]:
        t,scope,orders,income = totals(start)
        if shops==scope:
            total += f"其中{t}以来新增{count-orders:,}单，营业额增加{money-income:,.2f}元。"
    if not comparable and prior:
        total += "上周记录的时间或门店不同，暂不比较。"
    blocks.extend([total,promotion(promo)])
    return blocks


def investigations(events):
    items = []
    for row in events:
        if row["group"] != "调查":
            continue
        for line in row["text"].splitlines():
            match = re.match(r"(\d{4}-\d\d-\d\d) 对比上周同日，(.+?)，订单 (\d+) → (\d+) 单，收入变化 ([+-]?[\d.]+) 元。", line)
            if match:
                date, name, before, after, money = match.groups()
                items.append((date, name, int(after)-int(before), float(money)))
    return sorted(items, key=lambda x:x[3])


def render(root, day, slot, events, *, preview_at=None):
    yesterday = str(datetime.fromisoformat(day).date() - timedelta(days=1))
    title = f"熊小小{SLOTS[slot]}｜{day[5:7]}月{day[8:]}日"
    if preview_at:
        title += " · 新版预览"
        if preview_at < slot:
            title += f"\n截至 {preview_at}，非最终数据"
    blocks = [title]

    def latest(group):
        return next((r["text"] for r in reversed(events) if r["group"] == group), "")

    if slot == "09:45":
        doc = read(root / "business_recap" / (yesterday + "-daily.json"))
        blocks.extend(morning(doc if doc.get("day")==yesterday else {},events,margin(root,yesterday,day+"T"+slot)))
    elif slot in ("13:15","20:30"):
        blocks.extend(meal_brief(root,day,slot,latest("午餐" if slot=="13:15" else "晚餐"),preview_at))
    else:
        profit = margin(root,day,day+"T"+(preview_at or slot))
        items = investigations(events)
        if "待核算" in profit:
            blocks.append("今天的订单毛利待核算，明早再看完整结果。")
        else:
            blocks.append("今天的"+profit+"。")
        if items and items[0][3]<0:
            date,name,delta,money = items[0]
            blocks.append(f"明天先查{name}。{int(date[5:7])}月{int(date[8:])}日比上周同日订单{change(delta,'单')}，收入少{-money:,.2f}元。")
            if delta>=0:
                blocks.append("先对比两天的单均实收，再查低价套餐占比和商家承担的优惠。")
            else:
                blocks.append("先核对两天的接单记录和进店下单率。")
        else:
            todo = next((s for s in latest("待办").splitlines() if s.startswith("优先核对")), "")
            if todo:
                blocks.append(todo[:140])
        if latest("周报"):
            blocks.append(latest("周报")[:130])
    if slot=="22:00":
        blocks.append("查看经营看板\n"+BOARD)
    return "\n\n".join(blocks)


def run(root, now, slot, send=None, *, preview_promo=None):
    day = str(now.date())
    folder = root / "ops_digest"
    events = list(records(folder / (day + ".jsonl")))
    # Include pre-install reports on the rollout day, without sending old alerts.
    cutoff = events[0]["at"] if events else now.isoformat()
    legacy = [dict(group=classify(r["text"])[0], text=r["text"], at=r["at"])
              for r in records(root / "ops_notify" / (day + ".jsonl"))
              if r.get("delivered") and r.get("text") and r["at"] < cutoff]
    try:
        available = [r for r in legacy + events if r["at"] <= now.isoformat()]
        if send is None and preview_promo and slot in ("13:15", "20:30"):
            available.append(dict(group="午餐" if slot=="13:15" else "晚餐", text=preview_promo))
        text = render(root, day, slot, available,
                      preview_at=now.strftime("%H:%M") if send is None else None)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        if send is None:
            raise
        text = f"【熊小小{SLOTS[slot]}】{day} {slot}\n本轮报表字段不完整，请核对看板。\n" + BOARD
    if send is None:
        return text
    marker = folder / (day + "-" + slot.replace(":", "") + ".status")
    with locked(folder):
        if marker.exists():
            return
        marker.write_text("回执待核实")
    ok, result = send(text)
    marker.write_text(result if ok and "等待回执" in result else ("已送达" if ok else "未确认送达"))
    if not ok:
        raise RuntimeError("汇总发送未确认，请查通知记录，禁止盲目重发")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--preview", choices=SLOTS)
    parser.add_argument("--day")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / "outputs"
    if args.scheduled:
        import ops_notify
        now = datetime.now()
        slot = now.strftime("%H:%M")
        if (not args.day and not args.preview and slot in SLOTS
                and (root/"ops_digest/enabled").exists()):
            run(root, now, slot, ops_notify.send_cleaned)
    else:
        for slot in ([args.preview] if args.preview else SLOTS):
            now = datetime.now()
            stamp = datetime.fromisoformat((args.day or str(now.date()))+"T"+slot+":59")
            print(run(root, min(now,stamp) if stamp.date()==now.date() else stamp, slot))
