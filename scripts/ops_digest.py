"""Notification assistant. Read existing snapshots only, never call a platform."""
from __future__ import annotations

import argparse
import fcntl
import json
if __package__:
    from . import operating_scope as scope
else:
    import operating_scope as scope
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

SLOTS = {
    "09:00": "早报",
    "10:20": "午餐推广就位提醒",
    "13:15": "午报",
    "21:30": "日结",
}
BOARD = "https://139.155.148.169/operation-workbench/"
EXHAUSTED = re.compile(r"余额(?:已用尽|耗尽|为零)")
LOW_ONLY = re.compile(r"余额(?:不足|偏低|[\d.]+元，计划还需)")
LOW = re.compile(r"余额(?:已用尽|不足|偏低|耗尽|为零|[\d.]+元，计划还需)")
ACTION = re.compile(
    r"验证码|扫码登录|未登录|滑块|掉线|登录(?:失效|到期|过期|异常|问题|失败)|重新登录|安全验证|人工验证|掉登录|"
    r"库存(?:预警|不足)|缺货|订货异常|严重异常|严重下滑|大幅下降|订单骤降|营业额骤降|"
    r"(?:预算|推广设置).{0,15}(?:失败[ ]*[1-9]|失败(?![ 0])|未提交|未读回|提交异常|跳过。|未成功|未通过)|"
    r"未恢复|未完全恢复|未确认恢复|仍没恢复|无法恢复|需人工处理|需要人工处理")
CLOCK = re.compile(r"\d{4}-\d\d-\d\d[ T]|\d{1,2}:\d\d(?::\d\d)?")
HUB_DB = Path.home() / "Library/Application Support/xiong-operation/hub-private/hub.sqlite"


def _in_balance_hold_window(now: datetime | None) -> bool:
    if now is None:
        return False
    minute = now.hour * 60 + now.minute
    return 585 <= minute < 620  # 09:45–10:19 consolidated into 10:20 digest


def classify(text, now: datetime | None = None):
    """Return section, immediate message and incident identity. Unknown alerts pass through."""
    head = text.splitlines()[0]
    if head.startswith("【晚间运营｜推广设置成功】"):
        return "预算", "", ""
    if head.startswith(("【晚餐推广就位提醒】", "熊小小晚餐推广就位提醒", "【晚餐推广开场核验】")):
        return "开场", text, "晚餐推广就位"
    if head.startswith(("【推广巡检恢复】","【推广故障升级】","【淘宝闪购晚餐开场风险】")):
        return "推广", text, text
    if head.startswith("【推广巡检】"):
        hold_balance = _in_balance_hold_window(now)
        urgent = [
            s for s in text.splitlines()[1:]
            if ACTION.search(s) or (not hold_balance and (EXHAUSTED.search(s) or LOW_ONLY.search(s)))
        ]
        if not urgent:
            return "巡检", "", ""
        key = head + "|".join(re.sub(r"[\d.]+元", "元", s) for s in sorted(urgent))
        return "巡检", "\n".join([head, *urgent, "请核对相关门店的推广账户和投放状态。"]), key
    if head.startswith(("【自动值守", "【技术值守")):
        task = re.split("尚未|未恢复|未确认|。|，", head.replace("【技术值守】", "").replace("【自动值守｜", "").split("】")[0])[0]
        if re.search("已恢复|已修复|恢复正常|已完成补跑", text) and not re.search("未恢复|未完全恢复|未确认恢复|仍需人工|仍未|仍有|未解决|仍需处理", text):
            return "恢复", "", "值守" + task
        return "值守", text, "值守" + task
    if "手机端" in head and ("熊小小BOT" in head or "熊小小助手" in head):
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
    for prefix, group in (
        ("【经营调查", "调查"),
        ("【经营复盘", "复盘"),
        ("【龙虾店长 ·", "观察"),
        ("【推广午餐汇总", "午餐"),
        ("【推广晚餐汇总", "晚餐"),
        ("【美团午餐", "午餐观察"),
        ("【门店活动巡检", "活动巡检"),
        ("【Codex 额度提醒", "系统"),
    ):
        if head.startswith(prefix):
            return group, "", ""
    if ACTION.search(text) or LOW.search(text):
        return "紧急", text, CLOCK.sub("", text)[:260]
    if head.startswith(("【实时单量", "【龙虾店长｜门店读取/运行故障", "【淘宝闪购调价｜待核对")):
        return "故障", "", ""
    for prefix, group in (
        ("【上午运营分类报告", "上午"), ("• ", "上午"),
        ("【工作台发布】", "上午"), ("【登录与环境】", "上午"),
        ("【评价与评分】", "上午"), ("【经营日报】", "上午"),
        ("【客服消息】", "上午"), ("【推广余额与证据】", "上午"),
        ("【午餐推广预算】", "上午")):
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
    group, immediate, key = classify(text, now)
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


def _clean_store(name: str) -> str:
    return scope.name(name)


def _norm_platform(name: str) -> str:
    s = str(name or "").strip()
    if s in ("饿了么", "淘宝", "淘宝闪购"):
        return "淘宝闪购"
    if s == "美团":
        return "美团"
    return s


def _memory_matches_day(text: str, day: str) -> bool:
    if day in text:
        return True
    try:
        target = datetime.fromisoformat(day).date()
    except ValueError:
        return False
    y, m, d = target.year, target.month, target.day
    # Range like 12月15日至16日 / 12月15日-16日 / 12月15日–16日
    for ym, mm, d1, d2 in re.findall(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日?[至\-–~—]+(?:(?:\d{1,2})月)?(\d{1,2})日?", text):
        if (not ym or int(ym) == y) and int(mm) == m and int(d1) <= d <= int(d2):
            return True
    # List like 2026年12月15日、16日 or 12月15、16日
    for ym, mm, tail in re.findall(r"(?:(\d{4})年)?(\d{1,2})月((?:\d{1,2}日?[、,，和及]?)+)", text):
        if (not ym or int(ym) == y) and int(mm) == m:
            days = {int(x) for x in re.findall(r"\d{1,2}", tail)}
            if d in days:
                return True
    return False


def _parse_closure_memory(scope: str, text: str, day: str) -> set[tuple[str, str]]:
    if "停业" not in text:
        return set()
    if not _memory_matches_day(text, day):
        return set()
    store = _clean_store(scope)
    if not store:
        return set()
    if "仅限美团" in text or ("美团" in text and "淘宝" not in text and "饿了么" not in text):
        platforms = {"美团"}
    elif "仅限淘宝" in text or "仅限饿了么" in text or (("淘宝" in text or "饿了么" in text) and "美团" not in text):
        platforms = {"淘宝闪购"}
    else:
        platforms = {"美团", "淘宝闪购"}
    return {(store, p) for p in platforms}


def closed_platforms(root: Path, day: str, hub_db: Path | None = None) -> set[tuple[str, str]]:
    """Read known store-platform closures for `day` from local file or hub memories (read-only)."""
    result: set[tuple[str, str]] = set()
    local = read(root / "ops_digest/closures.json")
    for item in (local.get("items") or [] if isinstance(local, dict) else []):
        if item.get("day") == day or day in (item.get("days") or []):
            store = _clean_store(item.get("store", ""))
            plat = _norm_platform(item.get("platform", ""))
            if store and plat:
                result.add((store, plat))
    db_path = hub_db if hub_db is not None else HUB_DB
    if db_path and db_path.is_file():
        try:
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                rows = conn.execute(
                    "select body from versions where (id,rev) in (select id,max(rev) from versions group by id)"
                ).fetchall()
            for (body,) in rows:
                try:
                    doc = json.loads(body)
                except ValueError:
                    continue
                if doc.get("kind") == "memory" and doc.get("status") != "作废":
                    content = f"{doc.get('title', '')} {doc.get('content', '')}"
                    result |= _parse_closure_memory(doc.get("scope", ""), content, day)
        except sqlite3.Error:
            pass
    return result


def _closure_note(closed: set[tuple[str, str]]) -> str:
    if not closed:
        return ""
    labels = [f"{s}{p}" for s, p in sorted(closed)]
    return f"（已排除停业的{'、'.join(labels)}）"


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
                and all(isinstance(s.get(k), (int, float)) for k in ("total_orders", "total_income"))):
            valid.append(row)
    if not valid:
        return None
    return max(valid, key=lambda r: r["generated_at"])


def totals(row):
    day = row["generated_at"][:10]
    s = row["summary"]
    stores = {_clean_store(i) for i in row["target_stores"]}
    orders, income = s["total_orders"], s["total_income"]
    pos = row.get("pospal") or {}
    today = pos.get("today") or {}
    direct = today.get("stores") or []
    names = {_clean_store(i.get("store", "")) for i in direct}
    if (pos.get("status") == "ok" and today.get("date") == day and len(names) == len(direct) == 5
            and names == {"保利中心", "朝阳门", "金融城", "万象城", "银泰城"}
            and not names & stores and all(isinstance(i.get(k), (int, float))
            for i in direct for k in ("orders", "income"))):
        stores |= names
        orders += sum(i["orders"] for i in direct)
        income += sum(i["income"] for i in direct)
    return row["generated_at"][11:16], stores, orders, income


def margin_info(root, day, as_of):
    doc = read(root / "order_margin/days" / (day + ".json"))
    rows = doc.get("rows") or []
    if (doc.get("date") == day and doc.get("status") == "complete" and rows
            and str(doc.get("generated_at", ""))[:16] <= as_of
            and all(r.get("status") == "ok" for r in rows)):
        try:
            profit = sum(float(i["profit"]) for i in rows)
            return profit, len({i["store"] for i in rows})
        except (ValueError, KeyError, TypeError):
            pass
    return None, 0


def margin(root, day, as_of):
    profit, count = margin_info(root, day, as_of)
    if profit is not None:
        return f"订单毛利为{profit:,.2f}元，覆盖{count}家店"
    return "订单毛利  待核算"


def change(value, unit):
    if not value:
        return "持平"
    amount = f"{abs(value):,.0f}" if unit == "单" or float(value).is_integer() else f"{abs(value):,.2f}"
    return ("多" if value > 0 else "少") + amount + unit


def signed(value, unit, *, decimals=0):
    if value is None:
        return "待核对"
    if round(float(value), decimals) == 0:
        return f"0{unit}"
    sign = "+" if value > 0 else "-"
    fmt = f"{{:,.{decimals}f}}"
    return f"{sign}{fmt.format(abs(float(value)))}{unit}"


def movement(orders, income):
    return f"订单{change(orders, '单')}，营业额{change(round(income, 2), '元')}"


def _day_label(day: str) -> str:
    return f"{int(day[5:7])}月{int(day[8:10])}日"


def _parse_morning_ops(events) -> tuple[str, bool]:
    report = next((r["text"] for r in reversed(events) if "上午运营分类报告" in r.get("text", "")), "")
    if not report:
        return "上午运营分类报告尚未收到，请核对看板。", False
    time_match = re.search(r"结果更新时间：\d{4}-\d\d-\d\d\s+(\d\d:\d\d)", report)
    hhmm = time_match.group(1) if time_match else ""
    overview = next((s for s in report.splitlines() if s.startswith("总览")), "")
    stats = dict((k.strip(), int(v)) for k, v in re.findall(r"([^，：]+?)\s+(\d+)", overview))
    ok_count = stats.get("成功", 0)
    problems = [(k, v) for k, v in stats.items() if k != "成功" and v > 0]
    if not problems and ok_count > 0:
        when = f"{hhmm}完成：" if hhmm else ""
        return f"{ok_count}项全部成功（{when}登录、评价、日报、客服、余额巡检、午餐预算、看板发布）。", ("客服消息" in report and "完整" in report)
    if problems:
        summary = "、".join(f"{k}{v}项" for k, v in problems)
        bad_lines = [
            s.lstrip("• ").strip() for s in report.splitlines()
            if s.startswith("• ") and "：成功" not in s
        ]
        head = f"存在异常：{summary}（成功{ok_count}项）。"
        if bad_lines:
            head += "\n" + "\n".join(f"• {item}" for item in bad_lines[:5])
        return head, ("客服消息" in report and "完整" in report)
    return "上午运营结果待核对。", False


def _review_status_line(root: Path, *, is_morning: bool, cs_complete: bool = False) -> str:
    doc = read(root / "review_action_status/latest.json")
    prefix = "昨日" if is_morning else "今日"
    msg = str(doc.get("message") or "").strip()
    if doc.get("status") == "ok" and ("未发现待处理差评" in msg or "0" in msg):
        if is_morning and cs_complete:
            return "昨日无待处理差评，直营客服消息采集完整。"
        return f"{prefix}无待处理差评。"
    if msg:
        return msg
    return f"{prefix}评价与客诉状态待核对。"


def _parse_investigations(events) -> list[str]:
    """Extract concise investigation summaries archived under group='调查' for the morning digest."""
    items: list[str] = []
    seen: set[str] = set()
    for row in events:
        if row.get("group") != "调查":
            continue
        for raw in (row.get("text") or "").splitlines()[1:]:
            line = raw.strip()
            if not line or line.startswith(("仅作排查", "可在助手私聊")) or re.fullmatch(r"\d{4}-\d\d-\d\d\s+\d\d:\d\d", line):
                continue
            cleaned = re.sub(r"^\d{4}-\d\d-\d\d\s*对比上周同日[，,]\s*", "", line)
            cleaned = re.sub(r"^([^，,。]+?)[，,]\s*", r"\1：", cleaned, count=1)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                items.append(cleaned)
    return items


def _parse_activity_audit_notice(events) -> str:
    """Extract concise store activity alert archived under group='活动巡检' (business items only)."""
    row = next((r for r in reversed(events) if r.get("group") == "活动巡检"), None)
    if not row:
        return ""
    lines = [s.strip() for s in (row.get("text") or "").splitlines() if s.strip()]
    conclusion = next((s.replace("结论：", "").strip() for s in lines if s.startswith("结论：")), "")
    reason = next((s.replace("原因：", "").strip() for s in lines if s.startswith("原因：")), "")
    parts = [p for p in (conclusion, reason) if p]
    return "\n".join(parts) if parts else ""


def morning(doc, events, profit_tuple, root: Path | None = None, yesterday: str = "", closed: set[tuple[str, str]] | None = None):
    closed = closed or set()
    ops_text, cs_complete = _parse_morning_ops(events)
    blocks = [f"【上午运营】\n{ops_text}"]

    metrics = doc.get("metrics") or {}
    n = doc.get("count")
    orders, income = metrics.get("orders"), metrics.get("income")
    profit_val, profit_stores = profit_tuple if isinstance(profit_tuple, tuple) else (None, 0)
    y_head = f"【昨日经营｜{_day_label(yesterday)}】" if yesterday else "【昨日经营】"

    if n and orders and income and orders[2] == income[2] == 2 * n:
        lines = [
            y_head,
            f"{n}家店合计 {orders[0]:,.0f}单，营业额 {income[0]:,.0f}元",
        ]
        platforms = doc.get("platforms") or {}
        plat_text = ""
        if platforms and sum(platforms.values()) == orders[1]:
            ordered = sorted(platforms.items(), key=lambda kv: abs(kv[1]), reverse=True)
            plat_text = "（" + "，".join(f"{k} {signed(v, '单')}" for k, v in ordered) + "）"
        lines.append(f"较上周同日：{signed(orders[1], '单')} / {signed(income[1], '元')}{plat_text}")
        if profit_val is not None:
            p_metric = metrics.get("profit") or []
            p_diff = ""
            if len(p_metric) >= 2 and isinstance(p_metric[1], (int, float)):
                p_diff = f"，较上周同日 {signed(p_metric[1], '元')}"
            lines.append(f"订单毛利：{profit_val:,.0f}元（覆盖{profit_stores}店{p_diff}；非净利润）")
        elif isinstance(profit_tuple, str):
            lines.append(profit_tuple)
        else:
            lines.append("订单毛利：待核算（非净利润）")
        blocks.append("\n".join(lines))

        # Focus stores: flag genuine significant drops only; never fabricate causes.
        losses = []
        for store in doc.get("stores", []):
            name = _clean_store(store.get("store", ""))
            parts = store.get("parts", [])
            if len(parts) != 2 or store.get("diff") is None:
                continue
            if not all(isinstance(p[side].get("income"), (float, int)) for p in parts for side in ("now", "base")):
                continue
            if all(type(p["now"].get("orders")) in (int,float) and p["now"]["orders"]==0 for p in parts):
                continue
            # Exclude known closed store-platform pairs from drop calculation
            open_parts = []
            for idx, p in enumerate(parts):
                plat = _norm_platform(p.get("platform") or p.get("name") or ("美团" if idx == 0 else "淘宝闪购"))
                if (name, plat) not in closed:
                    open_parts.append((plat, p))
            if not open_parts:
                continue
            now_inc = sum(p["now"]["income"] for _, p in open_parts)
            base_inc = sum(p["base"]["income"] for _, p in open_parts)
            inc_diff = now_inc - base_inc
            ord_diff = store["diff"] if len(open_parts) == 2 else sum(
                (p["now"].get("orders", 0) - p["base"].get("orders", 0)) for _, p in open_parts
                if isinstance(p["now"].get("orders"), (int, float)) and isinstance(p["base"].get("orders"), (int, float))
            )
            if inc_diff < 0:
                losses.append((inc_diff, ord_diff, name, base_inc))
        losses.sort(key=lambda r: r[0])
        significant = [r for r in losses if r[0] <= -500 or r[1] <= -10]
        if significant:
            items = [
                f"• {name}：{signed(od, '单')} / {signed(idiff, '元')}（以工作台核查结论为准）"
                for idiff, od, name, _ in significant[:2]
            ]
            blocks.append("【重点门店】\n" + "\n".join(items))
        elif losses:
            idiff, od, name, _ = losses[0]
            ord_part = f"少{-od:.0f}单 / " if od < 0 else ""
            blocks.append(f"【重点门店】\n整体平稳，无显著异常门店（降幅最大的{name}仅{ord_part}{-idiff:,.0f}元）。")
        else:
            blocks.append("【重点门店】\n整体平稳，各店营业额均持平或高于上周同日。")
    else:
        m_line = (f"订单毛利：{profit_val:,.0f}元（覆盖{profit_stores}店；非净利润）"
                  if profit_val is not None else "订单毛利：待核算（非净利润）")
        blocks.append(f"{y_head}\n昨日同店经营数据尚不完整，暂不比较。\n{m_line}")
        blocks.append("【重点门店】\n待昨日经营数据补齐后核对。")

    investigations = _parse_investigations(events)
    if investigations:
        inv_lines = [f"【经营调查｜{len(investigations)}项】"]
        inv_lines.extend(f"• {item}" for item in investigations[:3])
        if len(investigations) > 3:
            inv_lines.append(f"• 另有 {len(investigations) - 3} 项，详情见 AI 工作台。")
        inv_lines.append("仅作排查参考，可在私聊问「调查结果」或到工作台核对。")
        blocks.append("\n".join(inv_lines))

    activity_note = _parse_activity_audit_notice(events)
    if activity_note:
        blocks.append(f"【门店活动】\n{activity_note}")

    if root is not None:
        blocks.append(f"【差评与客诉】\n{_review_status_line(root, is_morning=True, cs_complete=cs_complete)}")
    return blocks


def _lunch_budget_status(root: Path, day: str) -> tuple[str, bool]:
    """Read today's lunch budget submission receipt (read-only)."""
    doc = read(root / "promo_budget_result/latest_午餐.json")
    if not isinstance(doc, dict) or doc.get("period") != "午餐" or not str(doc.get("generated_at", "")).startswith(day):
        return "午餐推广预算状态待核对，请查看正式看板。", False
    platforms = doc.get("platforms") or {}
    parts = []
    all_ok = True
    for key, label in (("meituan", "美团"), ("eleme", "淘宝闪购")):
        info = platforms.get(key) or {}
        total = int(info.get("total") or 0)
        succ = int(info.get("success_count") or 0)
        failed = int(info.get("failed_count") or 0)
        skipped = int(info.get("skipped_count") or 0)
        if total <= 0 or failed > 0 or succ + failed != total:
            all_ok = False
            failed_names = info.get("failed_stores") or []
            tail = f"（失败：{'、'.join(failed_names[:4])}）" if failed_names else ""
            parts.append(f"{label} {succ}/{total} 失败{failed}{tail}")
        elif skipped > 0:
            all_ok = False
            parts.append(f"{label} {succ - skipped}/{total}（跳过{skipped}）")
        else:
            parts.append(f"{label} {succ}/{total}")
    if all_ok and parts:
        return f"全部成功（{'，'.join(parts)}，已提交并读回）。", True
    return f"存在异常：{'；'.join(parts)}，请立即核对。", False


def _lunch_fleet_readiness(day: str, as_of: str, fleet_base: Path | None = None) -> tuple[list[str], bool]:
    """Read local Meituan/Eleme fleet status and lunch opening receipts (read-only)."""
    try:
        if __package__:
            from . import promo_safety
        else:
            import promo_safety
    except Exception:
        return [], True
    base = fleet_base if fleet_base is not None else promo_safety.BASE
    if not any((base / d_name).is_dir() for d_name, _, _ in promo_safety.FILES.values()):
        return [], True
    now_real = datetime.now()
    if str(now_real.date()) == day and now_real.strftime("%H:%M") == as_of:
        now_dt = now_real
    else:
        try:
            now_dt = datetime.fromisoformat(f"{day}T{as_of}:59")
        except ValueError:
            now_dt = now_real
    lines = ["【调价与开场就位】"]
    all_ready = True
    for platform in ("美团", "淘宝闪购"):
        r = promo_safety.inspect(base, platform, now_dt)
        if r.get("problem"):
            all_ready = False
            lines.append(f"• {platform}：{r['problem']}（请立即核对）")
            continue
        paused_str = f"，暂停跳过 {r['paused']} 家" if r.get("paused") else ""
        detail = f"运行正常，开场已回读 {r['confirmed']}/{r['active']} 家{paused_str}"
        if r.get("resumed"):
            detail += f"；盘中已回读：{'、'.join(r['resumed'])}"
        if r.get("failed"):
            all_ready = False
            detail += f"；异常待核对：{'、'.join(r['failed'])}"
        if r.get("missing"):
            all_ready = False
            detail += f"；未确认：{'、'.join(r['missing'])}"
        lines.append(f"• {platform}：{detail}")
    return lines, all_ready


def balance_brief(root: Path, day: str, events, closed: set[tuple[str, str]], *, as_of: str = "10:20", fleet_base: Path | None = None) -> list[str]:
    doc = read(root / "bid_funds" / f"{day}-lunch.json")
    rows = doc.get("rows") if isinstance(doc, dict) else None
    short_lines: list[str] = []
    unverified_lines: list[str] = []
    stamp_hhmm = ""

    if isinstance(rows, dict) and rows:
        at_ms = doc.get("at")
        if isinstance(at_ms, (int, float)) and at_ms > 0:
            stamp_hhmm = datetime.fromtimestamp(at_ms / 1000).strftime("%H:%M")
        sortable = []
        for key, row in rows.items():
            if not isinstance(row, dict) or row.get("autoFunded"):
                continue
            platform = "美团" if str(key).startswith("mt:") else "淘宝闪购"
            store = _clean_store(row.get("name", ""))
            if not store or (store, platform) in closed:
                continue
            status = row.get("status") or ""
            need = row.get("need") or 0
            val = row.get("value")
            if need <= 0:
                continue
            if status == "已用尽":
                sortable.append((0, -need, f"• {platform}·{store}：余额已用尽 / 计划还需 {need/100:.2f}元"))
            elif status == "偏低" and isinstance(val, (int, float)):
                sortable.append((1, val - need, f"• {platform}·{store}：余额 {val/100:.2f}元 / 计划还需 {need/100:.2f}元"))
            elif status == "待核实":
                unverified_lines.append(f"• {platform}·{store}：余额待核实（计划还需 {need/100:.2f}元）")
        sortable.sort()
        short_lines = [line for _, _, line in sortable]
    else:
        # Fallback to queued 09:45–10:20 推广巡检 events when bid_funds snapshot is unavailable
        seen = set()
        for row in reversed(events):
            if row.get("group") != "巡检":
                continue
            at = str(row.get("at", ""))[11:16]
            if at and not ("09:45" <= at <= as_of):
                continue
            if not stamp_hhmm and at:
                stamp_hhmm = at
            for line in row.get("text", "").splitlines()[1:]:
                if not (EXHAUSTED.search(line) or LOW_ONLY.search(line)):
                    continue
                m = re.match(r"^(美团|淘宝闪购|淘宝|饿了么)(.+?)\s+(.+)$", line.strip())
                if not m:
                    continue
                platform = _norm_platform(m.group(1))
                store = _clean_store(m.group(2))
                if (store, platform) in closed or (store, platform) in seen:
                    continue
                seen.add((store, platform))
                detail = m.group(3).replace("，计划还需", " / 计划还需")
                short_lines.append(f"• {platform}·{store}：{detail}")

    parts: list[str] = []
    budget_text, budget_ok = _lunch_budget_status(root, day)
    fleet_lines, fleet_ok = _lunch_fleet_readiness(day, as_of, fleet_base=fleet_base)
    has_budget = (root / "promo_budget_result/latest_午餐.json").is_file()
    if has_budget:
        parts.append(f"【午餐推广设置】\n{budget_text}")
    if fleet_lines:
        parts.append("\n".join(fleet_lines))

    tail = f"数据截至 {stamp_hhmm or as_of}，已排除自动充值店及已知停业店"
    bal_ok = not short_lines and not unverified_lines and bool(rows)
    bal_block = ["【午餐推广余额】"]
    if not rows and not short_lines:
        bal_block.append("实时推广余额数据待核对，请查看看板确认各店余额。")
    elif short_lines or unverified_lines:
        if short_lines:
            bal_block.append("以下门店余额不足当天午餐计划，请午高峰前补充")
            bal_block.extend(short_lines)
        if unverified_lines:
            bal_block.append("以下门店余额读数待核实")
            bal_block.extend(unverified_lines)
        bal_block.append(f"其余门店余额充足（{tail}）。")
    else:
        bal_block.append(f"双平台推广余额充足，无需补充（{tail}）。")
    parts.append("\n".join(bal_block))

    if has_budget or fleet_lines:
        if (not has_budget or budget_ok) and fleet_ok and bal_ok:
            parts.append("结论：午餐推广设置成功，双平台调价工作已就位（10:30 准时进入盘中调价）。")
        else:
            parts.append("结论：存在待处理或未确认项，请在 10:30 午高峰前核对。")
    return parts


def _store_platform_metrics(row) -> dict[tuple[str, str], tuple[int, float]]:
    result = {}
    for store in row.get("stores", []):
        name = _clean_store(store.get("store", ""))
        platforms = store.get("platforms", {})
        if not all(type(platforms.get(p, {}).get("orders")) is int for p in ("美团", "饿了么")):
            return {}
        if sum(platforms[p]["orders"] for p in ("美团", "饿了么")) != store.get("orders"):
            return {}
        for raw_p, norm_p in (("美团", "美团"), ("饿了么", "淘宝闪购")):
            p_obj = platforms[raw_p]
            inc = p_obj.get("income")
            result[(name, norm_p)] = (p_obj["orders"], float(inc) if isinstance(inc, (int, float)) else 0.0)
    expected = {_clean_store(s) for s in row.get("target_stores", [])}
    if {s for s, _ in result} != expected:
        return {}
    return result


def store_counts(row):
    result = {}
    for store in row.get("stores", []):
        platforms = store.get("platforms", {})
        if not all(type(platforms.get(p, {}).get("orders")) is int for p in ("美团", "饿了么")):
            return {}
        counts = [platforms[p]["orders"] for p in ("美团", "饿了么")]
        if sum(counts) != store.get("orders"):
            return {}
        result[store["store"]] = counts
    if set(result) != set(row["target_stores"]) or sum(map(sum, result.values())) != row["summary"]["total_orders"]:
        return {}
    return result


def _comparable_breakdown(end, prior, start=None, prior_start=None, closed: set[tuple[str, str]] | None = None):
    closed = closed or set()
    ea, eb = _store_platform_metrics(end), _store_platform_metrics(prior)
    if not ea or ea.keys() != eb.keys():
        return None
    sa = _store_platform_metrics(start) if start else {}
    sb = _store_platform_metrics(prior_start) if prior_start else {}
    use_win = bool(start and prior_start and sa.keys() == ea.keys() and sb.keys() == eb.keys())

    plat_totals = {"美团": [0, 0.0], "淘宝闪购": [0, 0.0]}
    per_store: dict[str, dict] = {}
    for (store, plat), (o1, i1) in ea.items():
        o0, i0 = eb[(store, plat)]
        if use_win:
            o1 -= sa[(store, plat)][0]
            i1 -= sa[(store, plat)][1]
            o0 -= sb[(store, plat)][0]
            i0 -= sb[(store, plat)][1]
        do, di = o1 - o0, i1 - i0
        plat_totals[plat][0] += do
        plat_totals[plat][1] += di
        entry = per_store.setdefault(store, {"do": 0, "di": 0.0, "platforms": {}})
        if (store, plat) not in closed:
            entry["do"] += do
            entry["di"] += di
            entry["platforms"][plat] = (o0, o1, do)
    return {
        "orders": sum(v[0] for v in plat_totals.values()),
        "income": sum(v[1] for v in plat_totals.values()),
        "platforms": plat_totals,
        "stores": per_store,
    }


def _platform_delta_str(plat_totals: dict[str, list]) -> str:
    ordered = sorted(plat_totals.items(), key=lambda kv: abs(kv[1][0]), reverse=True)
    return "（" + "，".join(f"{p} {signed(v[0], '单')}" for p, v in ordered) + "）"


def _parse_promo_summary(promo: str, closed: set[tuple[str, str]]) -> dict:
    if not promo:
        return {}
    platforms = []
    store_rows = []
    paused = []
    capped: set[tuple[str, str]] = set()
    other_notes = []
    current_plat = ""
    in_notes = False

    for raw in promo.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.rstrip("：:") == "需要留意":
            in_notes = True
            continue
        m_plat = re.match(r"^(美团|淘宝闪购|饿了么)（(\d+)店）：花\s*(\d+)\s*元\s*/\s*计划\s*(\d+)\s*元", line)
        if m_plat:
            in_notes = False
            current_plat = _norm_platform(m_plat.group(1))
            platforms.append((current_plat, int(m_plat.group(2)), int(m_plat.group(3)), int(m_plat.group(4))))
            continue
        if in_notes and line.startswith("• "):
            m_note = re.match(r"^•\s*(美团|淘宝闪购|饿了么)·(.+?)：(.+)$", line)
            if m_note:
                plat = _norm_platform(m_note.group(1))
                store = _clean_store(m_note.group(2))
                reason = m_note.group(3).strip()
                if (store, plat) in closed:
                    continue
                if "已暂停" in reason:
                    paused.append((plat, store))
                elif "出价已到上限" in reason:
                    capped.add((plat, store))
                else:
                    other_notes.append(f"{plat}·{store}{reason}")
            continue
        if current_plat and line.startswith("• "):
            m_row = re.match(r"^•\s*(.+?)：(\d+)/(\d+)\s+(快|慢|持平)(\d*)", line)
            if m_row:
                store = _clean_store(m_row.group(1))
                actual, plan = int(m_row.group(2)), int(m_row.group(3))
                direction = m_row.group(4)
                gap = int(m_row.group(5)) if m_row.group(5) else 0
                if (store, current_plat) in closed:
                    continue
                store_rows.append((current_plat, store, actual, plan, direction, gap))

    return dict(platforms=platforms, rows=store_rows, paused=paused, capped=capped, other=other_notes)


def _group_by_platform(items: list[tuple[str, str]]) -> str:
    if not items:
        return ""
    order = []
    grouped: dict[str, list[str]] = {}
    for plat, text in items:
        if plat not in grouped:
            order.append(plat)
            grouped[plat] = []
        grouped[plat].append(text)
    return "；".join(f"{p}·{'、'.join(grouped[p])}" for p in order)


def _promo_balance_events(events, start_hhmm: str, end_hhmm: str, closed: set[tuple[str, str]]) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    exhausted: list[tuple[str, str, str]] = []
    low: list[tuple[str, str, str]] = []
    seen_ex, seen_low = set(), set()
    for row in events:
        if row.get("group") != "巡检":
            continue
        hhmm = str(row.get("at", ""))[11:16]
        if hhmm and not (start_hhmm <= hhmm <= end_hhmm):
            continue
        for line in row.get("text", "").splitlines()[1:]:
            m = re.match(r"^(美团|淘宝闪购|淘宝|饿了么)(.+?)\s+(.+)$", line.strip())
            if not m:
                continue
            plat = _norm_platform(m.group(1))
            store = _clean_store(m.group(2))
            detail = m.group(3).strip()
            if (store, plat) in closed:
                continue
            if EXHAUSTED.search(detail) and (plat, store) not in seen_ex:
                seen_ex.add((plat, store))
                exhausted.append((plat, store, hhmm))
            elif LOW_ONLY.search(detail) and (plat, store) not in seen_low:
                seen_low.add((plat, store))
                low.append((plat, store, f"{hhmm}{detail.replace('，计划还需', '不足计划，还需') if '计划还需' in detail else detail}"))
    return exhausted, low


def _render_promo_block(promo: str, events, closed: set[tuple[str, str]], *, is_lunch: bool, budget_text: str = "") -> str:
    title = "【午餐推广｜截至13:00】" if is_lunch else "【全天推广｜截至20:10】"
    parsed = _parse_promo_summary(promo, closed)
    if not parsed or not parsed["platforms"]:
        return f"{title}\n推广消耗数据待核对。"

    lines = [title, "整体速度" if is_lunch else "整体进度"]
    for plat, count, actual, plan in parsed["platforms"]:
        pct = round(actual * 100 / plan) if plan else 0
        speed = ""
        if is_lunch:
            speed = "，偏快" if pct >= 105 else ("，偏慢" if pct <= 85 else "，正常")
        lines.append(f"• {plat}（{count}店）：{actual:,} / {plan:,}元（{pct}%{speed}）")

    if not is_lunch:
        if budget_text:
            mt = re.search(r"美团：成功；成功\s*(\d+/\d+)", budget_text)
            tb = re.search(r"(?:饿了么|淘宝闪购)：成功；成功\s*(\d+/\d+)", budget_text)
            if "成功" in budget_text.splitlines()[0] and mt and tb:
                lines.append(f"晚餐预算设置：全部成功（美团 {mt.group(1)}，淘宝闪购 {tb.group(1)}）")
            elif "成功" in budget_text.splitlines()[0]:
                lines.append("晚餐预算设置：全部成功")
            else:
                lines.append("晚餐预算设置：存在未成功项，请核对看板")
        else:
            lines.append("晚餐预算设置：状态待核对")

    paused_set = set(parsed["paused"])
    balance_excluded = closed | {(s,p) for p,s in paused_set}
    capped_set = parsed["capped"]
    fast_min = 8
    lag_min = 15 if is_lunch else 10

    fast_rows = [
        (gap, plat, f"{store}（{actual}/{plan}，快{gap}）")
        for plat, store, actual, plan, direction, gap in parsed["rows"]
        if direction == "快" and gap >= fast_min and (plat, store) not in paused_set
    ]
    fast_rows.sort(reverse=True)
    lines.append("消耗过快：" + (_group_by_platform([(p, t) for _, p, t in fast_rows[:4]]) if fast_rows else "无"))

    lag_rows = []
    for plat, store, actual, plan, direction, gap in parsed["rows"]:
        if (plat, store) in paused_set:
            continue
        is_capped = (plat, store) in capped_set
        if is_capped or (direction == "慢" and gap >= lag_min):
            tag = "，出价到顶仍花不动" if is_capped else ""
            lag_rows.append((1 if is_capped else 0, gap, plat, f"{store}（{actual}/{plan}，慢{gap}{tag}）"))
    lag_rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    lines.append("消耗掉队：" + (_group_by_platform([(p, t) for _, _, p, t in lag_rows[:4]]) if lag_rows else "无"))

    row_map = {(plat, store): (actual, plan) for plat, store, actual, plan, _, _ in parsed["rows"]}
    if is_lunch:
        ex_list, low_list = _promo_balance_events(events, "10:21", "13:15", balance_excluded)
        bal_parts = [f"{p}·{s} {t}已用尽（需立即充值）" for p, s, t in ex_list]
        for p, s, desc in low_list:
            if (p, s) not in {(x[0], x[1]) for x in ex_list}:
                bal_parts.append(f"{p}·{s} {desc}")
        lines.append("缺余额：" + ("；".join(bal_parts[:4]) if bal_parts else "无"))

        pause_parts = []
        if parsed["paused"]:
            grouped_p = {}
            for p, s in parsed["paused"]:
                grouped_p.setdefault(p, []).append(s)
            pause_parts.append("、".join(f"{p}·{'/'.join(ss)}" for p, ss in grouped_p.items()) + " 已暂停")
        if pause_parts:
            lines.append("暂停记录（不计异常）：" + "；".join(pause_parts))
        lines.append("推广异常：" + ("；".join(parsed["other"][:2]) or "无") + _closure_note(closed))
    else:
        ex_list, _ = _promo_balance_events(events, "09:00", "21:30", balance_excluded)
        bal_pause = []
        for p, s, t in ex_list[:3]:
            period = "午间" if t < "15:00" else "晚间"
            ap = row_map.get((p, s))
            rec = "（晚间已花满）" if ap and ap[1] > 0 and ap[0] >= ap[1] else "（请核对余额）"
            bal_pause.append(f"{period}{p}·{s}曾用尽{rec}")
        if parsed["paused"]:
            grouped_p = {}
            for p, s in parsed["paused"]:
                grouped_p.setdefault(p, []).append(s)
            lines.append("暂停记录（不计异常）："+"、".join(f"{p}·{'/'.join(ss)}" for p, ss in grouped_p.items()) + " 已暂停")
        bal_pause.extend(parsed["other"][:2])
        if bal_pause:
            lines.append("余额与推广：" + "；".join(bal_pause))
        else:
            lines.append("余额与推广：全天无余额耗尽及其他异常。")

    return "\n".join(lines)


def _match_snap(a, b):
    return (a and b and a["generated_at"][11:16] == b["generated_at"][11:16]
            and set(a["target_stores"]) == set(b["target_stores"]))


def lunch_brief(root: Path, day: str, events, promo: str, closed: set[tuple[str, str]], preview_at=None) -> list[str]:
    finish = ("13:00", "13:15")
    begin = ("10:30", "10:59")
    if preview_at:
        finish = (begin[1] if preview_at < finish[0] else finish[0], min("13:15", preview_at))
    end = snapshot(root, day, *finish)
    biz_lines = ["【午餐经营】"]
    if not end:
        biz_lines.append("餐末订单和营业额待核对，暂不判断涨跌。")
    else:
        stamp, shops, count, money = totals(end)
        week = str(datetime.fromisoformat(day).date() - timedelta(days=7))
        prior = snapshot(root, week, *finish)
        start = snapshot(root, day, *begin)
        prior_start = snapshot(root, week, *begin)
        if not _match_snap(start, prior_start):
            a, b = (snapshot(root, dt, "11:00", "11:09") for dt in (day, week))
            if _match_snap(a, b) and a["generated_at"][11:16] < stamp:
                start, prior_start = a, b
        comparable = _match_snap(end, prior)
        same_window = comparable and _match_snap(start, prior_start) and set(start["target_stores"]) == set(end["target_stores"])
        n = len(end["target_stores"])
        if comparable:
            bd = _comparable_breakdown(end, prior, start if same_window else None, prior_start if same_window else None, closed)
            if bd:
                span = f"{start['generated_at'][11:16]}–{stamp}" if same_window else f"截至{stamp}累计"
                biz_lines.append(
                    f"{n}家可比店（{span}）：较上周同期 {signed(bd['orders'], '单')} / {signed(bd['income'], '元')}{_platform_delta_str(bd['platforms'])}"
                )
            else:
                diff_o = end["summary"]["total_orders"] - prior["summary"]["total_orders"]
                diff_i = end["summary"]["total_income"] - prior["summary"]["total_income"]
                if same_window:
                    diff_o -= start["summary"]["total_orders"] - prior_start["summary"]["total_orders"]
                    diff_i -= start["summary"]["total_income"] - prior_start["summary"]["total_income"]
                span = f"{start['generated_at'][11:16]}–{stamp}" if same_window else f"截至{stamp}累计"
                biz_lines.append(f"{n}家可比店（{span}）：较上周同期 {signed(diff_o, '单')} / {signed(diff_i, '元')}")
            biz_lines.append(f"{len(shops)}家店全盘累计（截至{stamp}）：{count:,}单，营业额 {money:,.0f}元")

            if bd:
                drops = []
                for st, info in bd["stores"].items():
                    plat_drops = [(p, vals) for p, vals in info["platforms"].items() if vals[2] <= -10]
                    if info["do"] <= -8:
                        worst_p, (o0, o1, _) = min(info["platforms"].items(), key=lambda kv: kv[1][2])
                        drops.append((info["do"], f"{st} {signed(info['do'], '单')}（{worst_p} {o0}→{o1}单）"))
                    elif plat_drops:
                        worst_p, (o0, o1, d_p) = min(plat_drops, key=lambda kv: kv[1][2])
                        other = [(p, vals[2]) for p, vals in info["platforms"].items() if p != worst_p and vals[2] > 0]
                        offset = f"（{other[0][0]} {signed(other[0][1], '单')}部分抵消）" if other else ""
                        drops.append((d_p, f"{st}{worst_p} {o0}→{o1}单{offset}"))
                drops.sort(key=lambda r: r[0])
                note = _closure_note(closed)
                if drops:
                    biz_lines.append("午间掉单：" + "；".join(t for _, t in drops[:2]) + f"；其余正常{note}。")
                else:
                    biz_lines.append(f"午间掉单：无明显掉单，各店整体正常{note}。")
        else:
            extra = "（上周记录时间或门店不同，暂不比较）" if prior else ""
            biz_lines.append(f"{len(shops)}家店全盘累计（截至{stamp}）：{count:,}单，营业额 {money:,.0f}元{extra}")

    promo_block = _render_promo_block(promo, events, closed, is_lunch=True)
    return ["\n".join(biz_lines), promo_block]


def _unrecovered_gaps(events) -> list[str]:
    """Return active unrecovered system/data gaps from today's event stream."""
    active: dict[str, tuple[str, str]] = {}
    last_collect_ok = ""
    for row in events:
        group = row.get("group", "")
        at = str(row.get("at", ""))[11:16]
        text = row.get("text", "")
        key = row.get("key", "")
        if group == "采集":
            last_collect_ok = at
            for k in list(active):
                if "实时单量" in k:
                    active.pop(k, None)
        elif group == "恢复" and key:
            active.pop(key, None)
        elif group in ("值守", "手机") and key:
            head = text.splitlines()[0].replace("【技术值守】", "").replace("【自动值守｜", "").replace("】", "").strip().rstrip("。")
            reason = next((s.replace("原因：", "").strip() for s in text.splitlines()[1:] if s.startswith("原因：")), "")
            impact = next((s.replace("影响：", "").strip() for s in text.splitlines()[1:] if s.startswith("影响：")), "")
            detail = "，".join(x for x in (reason.rstrip("。"), impact.rstrip("。")) if x)
            summary = f"{head}（{at} {detail}）" if detail else f"{head}（{at}）"
            active[key] = (at, summary)
        elif group == "故障" and "实时单量和营业额采集｜失败" in text:
            active["值守实时单量和营业额采集"] = (at, f"实时单量和营业额采集失败（{at}）")
    if last_collect_ok:
        for k in list(active):
            if "实时单量" in k and active[k][0] < last_collect_ok:
                active.pop(k, None)
    return [summary for _, summary in active.values()]


def daily_wrap(root: Path, day: str, slot: str, events, closed: set[tuple[str, str]], preview_at=None) -> list[str]:
    def latest(group):
        return next((r["text"] for r in reversed(events) if r["group"] == group), "")

    # 1. 全天经营
    end = snapshot(root, day, "20:00", min("20:30", preview_at) if preview_at and preview_at < "20:30" else "20:30")
    if end:
        closed = closed | {(s,p) for s in scope.closed_stores(root,day) for p in ("美团","淘宝闪购")}
    biz_lines = ["【全天经营】"]
    if not end:
        biz_lines.append("晚间20:00经营快照待核对。")
    else:
        stamp, shops, count, money = totals(end)
        biz_lines.append(f"{len(shops)}家店全盘（截至{stamp}）：{count:,}单，营业额 {money:,.0f}元")
        week = str(datetime.fromisoformat(day).date() - timedelta(days=7))
        prior = snapshot(root, week, "20:00", "20:30")
        start = snapshot(root, day, "17:00", "17:29")
        prior_start = snapshot(root, week, "17:00", "17:29")
        if _match_snap(end, prior):
            n = len(end["target_stores"])
            full_bd = _comparable_breakdown(end, prior, None, None, closed)
            same_win = _match_snap(start, prior_start) and set(start["target_stores"]) == set(end["target_stores"])
            win_bd = _comparable_breakdown(end, prior, start, prior_start, closed) if same_win else None
            if full_bd:
                biz_lines.append(f"{n}家可比店同比")
                biz_lines.append(
                    f"• 全天：{signed(full_bd['orders'], '单')} / {signed(full_bd['income'], '元')}{_platform_delta_str(full_bd['platforms'])}"
                )
                if win_bd:
                    span = f"{start['generated_at'][11:16]}–{stamp}"
                    biz_lines.append(
                        f"• 晚高峰（{span}）：{signed(win_bd['orders'], '单')} / {signed(win_bd['income'], '元')}{_platform_delta_str(win_bd['platforms'])}"
                    )
                gainers = sorted(
                    [(info["do"], st) for st, info in full_bd["stores"].items() if info["do"] >= 10],
                    reverse=True,
                )[:3]
                drops = []
                for st, info in full_bd["stores"].items():
                    if info["do"] <= -5:
                        wp, (o0, o1, _) = min(info["platforms"].items(), key=lambda kv: kv[1][2])
                        drops.append((info["do"], f"{st}({signed(info['do'], '单')}，{wp} {o0}→{o1}单)"))
                drops.sort(key=lambda r: r[0])
                note = _closure_note(closed)
                perf = []
                if gainers:
                    perf.append("增长居前 " + "、".join(f"{st}({signed(do, '单')})" for do, st in gainers))
                if drops:
                    perf.append("下滑留意 " + "、".join(t for _, t in drops[:2]))
                else:
                    perf.append("无明显下滑门店")
                biz_lines.append(f"门店表现{note}：{'；'.join(perf)}；其余平稳。")
        elif prior:
            biz_lines.append("上周同日时间或门店不同，暂不比较。")

    profit_val, profit_stores = margin_info(root, day, day + "T" + (preview_at or slot))
    if profit_val is not None:
        biz_lines.append(f"今日订单毛利：{profit_val:,.0f}元（覆盖{profit_stores}店，非净利润）")
    else:
        biz_lines.append("今日订单毛利：核算中，明早早报补齐（非净利润）")

    # 2. 全天推广
    promo_block = _render_promo_block(latest("晚餐"), events, closed, is_lunch=False, budget_text=latest("预算"))

    # 3. 待你决策与确认
    dec_lines = ["【待你决策与确认】"]
    wb_text = latest("待办")
    if wb_text:
        m_cnt = re.search(r"(\d+)\s*项等你确认，(\d+)\s*项已超时", wb_text)
        prio = next((s.strip().rstrip("。") for s in wb_text.splitlines() if s.startswith("优先核对")), "")
        if m_cnt:
            wait_n, late_n = int(m_cnt.group(1)), int(m_cnt.group(2))
            if wait_n == 0:
                dec_lines.append("经营工作台：暂无待你确认事项。")
            else:
                late_s = f"（{late_n}项已超时）" if late_n else ""
                prio_s = f"，{prio}" if prio else ""
                dec_lines.append(f"经营工作台：{wait_n}项待确认{late_s}{prio_s}。")
        elif prio:
            dec_lines.append(f"经营工作台：{prio}。")
        else:
            dec_lines.append("经营工作台：请查看看板确认当日待办。")
    else:
        dec_lines.append("经营工作台：暂无待你确认事项。")

    uaq = read(root / "user_action_queue/latest.json")
    uaq_sum = uaq.get("summary") or {}
    uaq_n = int(uaq_sum.get("action_count") or uaq_sum.get("count") or 0)
    if uaq_n > 0:
        titles = [str(i.get("title", "")).strip() for i in (uaq.get("items") or []) if i.get("title")][:3]
        detail = f"（{'、'.join(titles)}）" if titles else ""
        dec_lines.append(f"系统待办：{uaq_n}项需本人处理{detail}。")
    else:
        dec_lines.append("系统待办：暂无待本人处理项。")

    # 4. 差评与客诉
    review_block = f"【差评与客诉】\n{_review_status_line(root, is_morning=False)}"

    # 5. 数据缺口与系统
    gaps = _unrecovered_gaps(events)
    if gaps:
        gap_block = f"【数据缺口与系统】\n{len(gaps)}项未恢复：{'；'.join(gaps[:3])}；其余链路正常。"
    else:
        gap_block = "【数据缺口与系统】\n全天数据与系统链路正常，无未恢复缺口。"

    return ["\n".join(biz_lines), promo_block, "\n".join(dec_lines), review_block, gap_block, "经营看板：" + BOARD]


def focus(now, prior, start=None, prior_start=None):
    """Kept for backward compatibility with direct unit tests."""
    current, base = store_counts(now), store_counts(prior)
    if not current or current.keys() != base.keys():
        return ""
    name = min(current, key=lambda k: sum(current[k]) - sum(base[k]))
    gap = sum(base[name]) - sum(current[name])
    if gap <= 0:
        return ""
    text = f"重点看{name}。今天两平台累计比上周同期少{gap}单"
    platform = max(range(2), key=lambda i: base[name][i] - current[name][i])
    label = ("美团", "淘宝闪购")[platform]
    text += f"，其中{label}从{base[name][platform]}单降到{current[name][platform]}单。"
    if start and prior_start:
        a, b = store_counts(start), store_counts(prior_start)
        if name in a and name in b:
            now_count = sum(current[name]) - sum(a[name])
            last_count = sum(base[name]) - sum(b[name])
            if min(now_count, last_count) >= 0:
                text += f"两平台晚餐合计{now_count}单，上周同期{last_count}单。"
    if current[name][platform] == 0:
        text += f"\n先确认{name}{label}是否正常接单。"
    return text


def render(root, day, slot, events, *, preview_at=None, hub_db=None, fleet_base=None):
    yesterday = str(datetime.fromisoformat(day).date() - timedelta(days=1))
    day_str = _day_label(day)
    if slot == "10:20":
        title = f"熊小小{SLOTS[slot]}｜{day_str} 10:20"
    else:
        title = f"熊小小{SLOTS[slot]}｜{day_str}"
    if preview_at:
        title += " · 新版预览"
        if preview_at < slot:
            title += f"\n截至 {preview_at}，非最终数据"
    blocks = [title]

    def latest(group):
        return next((r["text"] for r in reversed(events) if r["group"] == group), "")

    if slot == "09:00":
        doc = read(root / "business_recap" / (yesterday + "-daily.json"))
        closed = closed_platforms(root, yesterday, hub_db=hub_db)
        blocks.extend(morning(
            doc if doc.get("day") == yesterday else {},
            events,
            margin_info(root, yesterday, day + "T" + slot),
            root=root,
            yesterday=yesterday,
            closed=closed,
        ))
    elif slot == "10:20":
        closed = closed_platforms(root, day, hub_db=hub_db)
        blocks.extend(balance_brief(root, day, events, closed, as_of=preview_at or slot, fleet_base=fleet_base))
    elif slot == "13:15":
        closed = closed_platforms(root, day, hub_db=hub_db)
        blocks.extend(lunch_brief(root, day, events, latest("午餐"), closed, preview_at=preview_at))
    else:
        closed = closed_platforms(root, day, hub_db=hub_db)
        blocks.extend(daily_wrap(root, day, slot, events, closed, preview_at=preview_at))

    return "\n\n".join(blocks)


def run(root, now, slot, send=None, *, preview_promo=None, hub_db=None):
    day = str(now.date())
    folder = root / "ops_digest"
    events = list(records(folder / (day + ".jsonl")))
    # Include pre-install reports on the rollout day, without sending old alerts.
    cutoff = events[0]["at"] if events else now.isoformat()
    legacy = []
    for r in records(root / "ops_notify" / (day + ".jsonl")):
        if r.get("delivered") and r.get("text") and r["at"] < cutoff:
            grp, _, k = classify(r["text"])
            legacy.append(dict(group=grp, text=r["text"], at=r["at"], key=k))
    try:
        available = [r for r in legacy + events if r["at"] <= now.isoformat()]
        if send is None and preview_promo and slot in ("13:15", "21:30"):
            available.append(dict(group="午餐" if slot == "13:15" else "晚餐", text=preview_promo))
        text = render(root, day, slot, available,
                      preview_at=now.strftime("%H:%M") if send is None else None,
                      hub_db=hub_db)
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
                and (root / "ops_digest/enabled").exists()):
            run(root, now, slot, ops_notify.send_cleaned)
    else:
        for slot in ([args.preview] if args.preview else SLOTS):
            now = datetime.now()
            stamp = datetime.fromisoformat((args.day or str(now.date())) + "T" + slot + ":59")
            print(run(root, min(now, stamp) if stamp.date() == now.date() else stamp, slot))
