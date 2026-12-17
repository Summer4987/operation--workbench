#!/usr/bin/env python3
"""自动值守调度：定时任务失败后自动唤醒 Mac mini 上的 Codex 排查处理，不需要老板在熊小小BOT里喊。

由 launchd `com.summer.operation.ai-watch-auto` 每 2 分钟运行一次。规则见 docs/AI_WATCH_AUTO.md。
发现失败的来源：
  1. 任务账本 outputs/task_runs/latest.json 里刚失败的任务；
  2. launchd 定时任务最近一次退出码非 0（覆盖不写账本的任务，如 ROI、毛利、时段汇总）。
  3. 双平台调价状态、淘宝闪购餐前预检及数据时效。
真正唤醒 Codex 的是 scripts/ai_watch_request.zsh（AI_WATCH_MODE=auto），与企微值守、上午值守共用一把锁。
上午运营由 morning_ai_watch.zsh 负责，这里不重复处理。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import operating_scope as scope
finally:
    sys.path.pop(0)

ROOT = Path(os.environ.get("OPERATION_ROOT") or Path(__file__).resolve().parents[1])
RUNS_PATH = ROOT / "outputs" / "task_runs" / "latest.json"
FLEET_STATUS_PATH = Path.home() / "Library" / "Application Support" / "xiong-dianjin-fleet-test" / "fleet-public-status.json"
STATE_PATH = ROOT / "outputs" / "ai_watch" / "auto_state.json"
LOCK_DIR = ROOT / "outputs" / "ai_watch" / "lock"
DISABLED_FLAG = ROOT / "config" / "ai_watch_auto.disabled"
LOG_DIR = Path.home() / "Library" / "Logs" / "xiong-operation" / "ai-watch"

# 每个“任务族”只在一处定义：名称、账本任务、launchd 标签，以及是否属于可补跑的采集类。
FAMILIES: dict[str, dict[str, Any]] = {
    "realtime": {"name": "实时单量和营业额采集", "task_ids": {"ops.realtime_order_income"},
                 "labels": {"com.summer.operation.realtime-order-income"}, "collect": True},
    "evening": {"name": "晚间推广预算", "task_ids": {"growth.promo_budget"},
                "labels": {"com.summer.operation.evening"}, "collect": False, "budget": True},
    "inventory": {"name": "每日库存预警", "task_ids": {"ops.inventory_warning_daily"},
                  "labels": {"com.summer.operation.inventory-warning-daily"}, "collect": False},
    "roi": {"name": "美团推广 ROI 采集", "task_ids": set(),
            "labels": {"com.summer.operation.meituan-roi-review"}, "collect": False},
    "eleme_roi": {"name":"淘宝闪购推广回报采集","task_ids":set(),"labels":{"com.summer.operation.eleme-roi-review"},"collect":False},
    "order_margin": {"name": "订单毛利统计", "task_ids": set(),
                     "labels": {"com.summer.operation.order-margin"}, "collect": True},
    "period_summary": {"name": "推广时段汇总", "task_ids": set(),
                       "labels": {"com.summer.operation.promo-period-summary"}, "collect": False},
    "login_expiry": {"name": "美团登录到期检查", "task_ids": set(),
                     "labels": {"com.summer.operation.meituan-login-expiry"}, "collect": False},
    "activity_audit": {"name": "门店活动巡检", "task_ids": set(),
                       "labels": {"com.summer.operation.activity-audit"}, "collect": True},
    "eleme_fleet": {"name": "淘宝闪购调价", "task_ids": set(), "labels": set(), "collect": False},
    "longxia_fleet": {"name": "龙虾店长美团调价", "task_ids": set(),
                      "labels": set(), "collect": False, "fleet": True},
}
TASK_FAMILY = {tid: fam for fam, row in FAMILIES.items() for tid in row["task_ids"]}
LABEL_FAMILY = {label: fam for fam, row in FAMILIES.items() for label in row["labels"]}

# 需要人亲自处理的情况：通知器已经提醒老板，Codex 介入也解决不了，不浪费一次值守。
HUMAN_WORDS = ("验证码", "滑块", "安全验证", "登录过期", "登录失效", "登录到期", "重新登录", "掉线", "未登录", "扫码", "_____tmd_____", "x5secdata", "punish")

ACTIVE_START, ACTIVE_END = "07:30", "22:30"
MIN_AGE_SECONDS = 120          # 给任务自身的内部重试留时间
MAX_AGE_SECONDS = 45 * 60      # 太久之前的失败不再追
AUTH_NOTICE_SECONDS = 30 * 60
TASK_COOLDOWN_SECONDS = 30 * 60
FAULT_COOLDOWN_SECONDS = 5 * 60
FAMILY_DAILY_MAX = 30
DAILY_MAX = int(os.environ.get("AI_WATCH_AUTO_MAX_RUNS") or 60)
BUSY_EXIT = 75                 # ai_watch_request.zsh：锁被占用，下一轮再试


def now_local() -> datetime:
    return datetime.now()


def read_json(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def needs_human(text: str, failure_type: str = "") -> bool:
    return failure_type == "auth_block" or any(word in text for word in HUMAN_WORDS)


def oneline(text: Any, limit: int = 400) -> str:
    return " ".join(str(text or "").split())[:limit]


def ledger_candidates(runs: dict[str, Any], current: datetime) -> list[dict[str, Any]]:
    tasks = runs.get("tasks") if isinstance(runs.get("tasks"), dict) else {}
    found = []
    for task_id, task in tasks.items():
        family = TASK_FAMILY.get(task_id)
        if not family or not isinstance(task, dict) or task.get("status") != "failed":
            continue
        if task_id == "growth.promo_budget" and "晚餐" not in str(task.get("step") or ""):
            continue  # 午餐预算属于上午运营，由上午值守负责
        at = parse_time(task.get("finished_at") or task.get("updated_at"))
        if not at:
            continue
        age = (current - at).total_seconds()
        if not MIN_AGE_SECONDS <= age <= MAX_AGE_SECONDS:
            continue
        message = oneline(task.get("message"))
        found.append({
            "family": family, "source": "ledger", "key": f"ledger|{task_id}|{at:%F %T}",
            "detail": f"任务账本：{task_id} 在 {at:%H:%M} 失败；步骤：{oneline(task.get('step'), 80)}；"
                      f"失败分类：{task.get('failure_type') or '未分类'}；说明：{message}",
            "human": needs_human(message, str(task.get("failure_type") or "")),
        })
    return found


def launchctl_rows() -> dict[str, tuple[str, str]]:
    try:
        out = subprocess.run(["/bin/launchctl", "list"], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return {}
    rows = {}
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 3:
            rows[parts[2]] = (parts[0], parts[1])
    return rows


def launchd_runs(label: str) -> str:
    try:
        out = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return ""
    match = re.search(r"^\s*runs = (\d+)", out, re.M)
    return match.group(1) if match else ""


def launchd_candidates(rows: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    found = []
    for label, family in LABEL_FAMILY.items():
        pid, status = rows.get(label, ("-", "0"))
        if pid != "-" or status in {"0", ""}:
            continue  # 正在运行或上次成功
        runs = launchd_runs(label)
        found.append({
            "family": family, "source": "launchd", "key": f"launchd|{label}|{runs}|{status}",
            "detail": f"定时任务 {label} 最近一次运行以退出码 {status} 结束（第 {runs or '?'} 次运行）。",
            "human": False,
        })
    return found


ELEME_DIR = FLEET_STATUS_PATH.parent.parent / "xiong-eleme-fleet"
ELEME_JOB = "com.xiongxiaoxiao.eleme-fleet"


def eleme_candidates(current, rows):
    """Read the actual fleet result, including errors reported with exit status zero."""
    day = current.strftime("%F")
    minute = current.hour * 60 + current.minute
    if not (600 <= minute < 750 or 980 <= minute < 1200):
        return []
    mode = read_json(ELEME_DIR / "mode.json", {})
    if not isinstance(mode, dict) or mode.get("mode") not in ("daily", "live", "pilot"):
        return []
    if mode["mode"] == "daily" and (not mode.get("shops") or str(mode.get("startDay")) > day):
        return []
    if mode["mode"] == "pilot" and not mode.get("pilotShops"):
        return []
    preflight = 980 <= minute < 990
    start = 980 if preflight else 990 if minute >= 990 else 600
    phase = {600: "午餐", 980: "晚餐预检", 990: "晚餐"}[start]
    pid, status = rows.get(ELEME_JOB, ("-", ""))
    doc = read_json(ELEME_DIR / ("dinner-check.json" if preflight else "eleme-fleet-status.json"), {})
    if not isinstance(doc, dict):
        doc = {}
    stamp = doc.get("generatedAt")
    now = current.timestamp()
    since = current.replace(hour=start//60, minute=start%60, second=0, microsecond=0).timestamp()
    valid = doc.get("day") == day and type(stamp) is int and since*1000 <= stamp <= (now+5)*1000
    code = doc.get("code") if valid else None
    error = str(doc.get("error") or "") if valid else ""
    # The original notifier owns credentials and restriction alerts. No AI browser work.
    if code in ("AUTH", "RATE_LIMIT", "MANUAL_VERIFICATION") or needs_human(error) or re.search(r"\b429\b|平台限制|风控|安全验证", error):
        return []
    try:
        if int((ELEME_DIR / "restriction-until").read_text()) > now*1000:
            return []
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        return []
    def fault(kind, detail):
        return [dict(family="eleme_fleet", source="fleet", human=False,
                     key=f"eleme|{day}|{phase}|{kind}|{stamp if valid else 'missing'}",
                     detail=f"淘宝闪购{phase}：{detail}。")]
    if pid != "-":
        # A stuck browser must not suppress the independent monitor indefinitely.
        last = stamp/1000 if valid else since
        return fault("stale", "任务运行过久，未得到新读数") if now-last > 540 else []
    if not valid:
        return fault("stale", "未收到本餐调价任务结果") if now-since >= 180 else []
    if error:
        return fault("read", "门店范围未核实为全国" if code=="CONTEXT" or "全国" in error else "点金读数失败")
    if status not in ("", "0"):
        return fault("exit", "任务异常退出")
    if preflight:
        return [] if doc.get("count")==16 else fault("count", "预检未覆盖全国十六家")
    if now - stamp/1000 > 420:
        return fault("stale", "超过七分钟没有新读数")
    stores = doc.get("stores")
    if not isinstance(stores, list) or len(stores)!=16 or any(not isinstance(x,dict) for x in stores):
        return fault("count", "全国门店清单不完整")
    ids = {str(x.get("shopId") or "") for x in stores}
    if len(ids)!=16 or "" in ids or (mode["mode"]=="daily" and not set(map(str,mode["shops"])) <= ids):
        return fault("count", "全国门店清单不匹配")
    active = [x for x in stores if not scope.paused("el",x)]
    issues = []
    for store in active:
        kind = store.get("state")
        if kind == "reconcile" or (kind == "error" and not store.get("cancelled")
                                  and "已取消本轮（调价目标）" not in str(store.get("message", ""))):
            issue = fault("verify", "存在运行错误或出价待核对，禁止重复保存")[0]
        elif minute >= 1010 and store.get("openingPending"):
            kind = "opening"
            issue = fault("opening", "晚餐开场降价尚未确认，可能沿用午餐高价")[0]
        else:
            continue
        sid = str(store["shopId"])
        issue["key"] += f"|{sid}|{kind}"
        issue["cooldown"] = f"eleme|{sid}|{kind}"
        issue["detail"] = oneline(store.get("name") or sid, 40) + " " + issue["detail"]
        issues.append(issue)
    return issues


def fleet_candidates(current: datetime, observations=None) -> list[dict[str, Any]]:
    """An in-flight save still carries the PREVIOUS resultAt. Time the pending episode itself."""
    doc = read_json(FLEET_STATUS_PATH, {})
    if not isinstance(doc, dict) or doc.get("schema") != 1 or doc.get("day") != current.strftime("%F"):
        return []
    generated = doc.get("generatedAt")
    now_ts = current.timestamp()
    if type(generated) is not int or not -60 <= now_ts - generated / 1000.0 <= 15 * 60:
        return []
    found = []
    seen = observations if observations is not None else {}
    closed = scope.closed_stores(ROOT / "outputs", current.strftime("%F")) if current.hour >= 20 else set()
    for store in doc.get("stores") or []:
        if not isinstance(store, dict):
            continue
        sid = str(store.get("id") or "")
        if not sid or scope.paused("mt",store) or (closed and scope.name(store.get("name")) in closed):
            seen.pop(sid, None)
            continue
        is_pending = store.get("status") == "pending" or (type(store.get("pending")) is int and store.get("pending") > 0)
        is_error = store.get("status") == "error" and "已取消本轮（调价目标）" not in str(store.get("message",""))
        if not is_pending:
            seen.pop(sid, None)
        if not is_pending and not is_error:
            continue
        result_at = store.get("resultAt")
        name = oneline(store.get("name") or sid, 40)
        msg = oneline(store.get("message") or ("保存结果待核对" if is_pending else "门店运行故障"), 200)
        human = needs_human(msg)
        bid = store.get("bid")
        bid_text = f"{bid / 100:.2f} 元" if type(bid) is int and bid >= 0 else "未知"
        kind_tag = "pending" if is_pending else "error"
        cooldown = f"fleet|{sid}|{kind_tag}"
        if is_pending:
            # An intervening successful save can be missed between two dispatcher ticks.
            attempt = None
            if sid.isalnum():
                data = read_json(FLEET_STATUS_PATH.with_name(f"state-{sid}.json"), {})
                ledgers = data.get("ledgers") if isinstance(data, dict) else None
                if isinstance(ledgers, dict):
                    attempt = max((v["pending"]["at"] for v in ledgers.values()
                                   if isinstance(v, dict) and isinstance(v.get("pending"), dict)
                                   and type(v["pending"].get("at")) is int), default=None)
            episode = seen.get(sid)
            if not episode or (attempt and attempt != episode.get("attempt")) or now_ts - episode.get("last", 0) > 900:
                episode = seen[sid] = {"first": now_ts, "attempt": attempt}
            episode["last"] = now_ts
            age = now_ts - episode["first"]
            saving = doc.get("busy") and doc.get("current") == sid
            if not human and (age < MIN_AGE_SECONDS or (saving and age < 300)):
                continue
            key = f"{cooldown}|{doc['day']}|{int(episode['first'] * 1000)}"
        else:
            if type(result_at) is not int or not MIN_AGE_SECONDS <= now_ts - result_at/1000 <= MAX_AGE_SECONDS:
                continue
            key = f"{cooldown}|{result_at}"
        found.append({
            "family": "longxia_fleet", "source": "fleet", "key": key, "cooldown": cooldown,
            "detail": f"美团龙虾店长：{name} 状态为{'待核对（pending）' if is_pending else '运行异常（error）'}，"
                      f"最近读数出价 {bid_text}；说明：{msg}",
            "human": human,
        })
    return found


def activity_audit_candidates(current: datetime) -> tuple[list[dict[str, Any]], bool]:
    """Inspect today's activity audit snapshot; route collection failures to auto-watch instead of paging owner."""
    minute = current.hour * 60 + current.minute
    in_peak = (10 * 60 <= minute < 13 * 60 + 15) or (16 * 60 + 15 <= minute < 20 * 60 + 15)
    doc = read_json(ROOT / "outputs" / "activity_audit" / "latest.json", {})
    if not isinstance(doc, dict):
        return [], False
    today = current.strftime("%F")
    captured_raw = str(doc.get("captured_at") or "")
    captured = parse_time(captured_raw)
    if not captured or captured.strftime("%F") != today:
        return [], False
    status = str(doc.get("status") or "")
    errors = [oneline(e, 180) for e in (doc.get("errors") or []) if oneline(e, 180)]
    if status == "complete" and not errors:
        return [], True
    if in_peak:
        return [], False
    age = (current - captured).total_seconds()
    if not MIN_AGE_SECONDS <= age <= MAX_AGE_SECONDS:
        return [], False
    err_text = "；".join(errors) if errors else f"巡检状态为 {status or '异常'}"
    has_eleme = any(("淘宝" in e or "饿了么" in e) for e in errors)
    has_meituan = any("美团" in e for e in errors)
    flag_hint = "--eleme-only" if (has_eleme and not has_meituan) else ("--meituan-only" if (has_meituan and not has_eleme) else "全量")
    return [{
        "family": "activity_audit",
        "source": "activity_audit",
        "key": f"activity_audit|{today}|{captured:%F %T}",
        "detail": f"门店活动巡检在 {captured:%H:%M} 采集未完整（状态：{status or 'unknown'}，建议补采：{flag_hint}）；异常：{err_text}",
        "human": needs_human(err_text),
    }], False


def in_active_window(current: datetime) -> bool:
    return ACTIVE_START <= current.strftime("%H:%M") < ACTIVE_END


def lock_busy() -> bool:
    try:
        pid = int((LOCK_DIR / "pid").read_text().strip())
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def build_request(family: str, items: list[dict[str, Any]]) -> str:
    row = FAMILIES[family]
    lines = [f"系统自动发现“{row['name']}”失败，请排查并在权限内恢复。"]
    lines += [f"- {item['detail']}" for item in items]
    if row.get("budget"):
        lines.append("这是推广预算：排除原因后直接用预算补跑入口补跑失败门店（脚本自带时间窗口和次数限制），"
                     "不用等老板确认；汇报补了哪些店、结果如何。")
    elif family == "eleme_fleet":
        lines.append("先查专用浏览器最新调价记录及十六店覆盖。仅在门店范围异常且无平台限制时，"
                     "按说明持锁校准专用浏览器，核实下一轮回读。不得直接改价、改预算、重跑调价或重复提交。")
    elif row.get("fleet"):
        lines.append("这是美团龙虾店长盘中调价异常：只读排查门店运行状态、回读日志与平台当前实际出价/页面响应，"
                     "不直接修改平台出价或重复提交；写清楚真实原因、平台是否已生效，以及老板需要确认的最小一步。")
    elif family == "activity_audit":
        lines.append("这是门店活动只读巡检采集异常：先核对 outputs/activity_audit/latest.json 是否已恢复为 complete 且无 errors；"
                     "若未恢复且当前非午/晚推广高峰（10:00–13:15、16:15–20:15），排除浏览器页面关闭/弹窗或切回淘宝全国范围后，"
                     "按失败平台补跑 1 次只读巡检（仅淘宝闪购失败加 --eleme-only，仅美团失败加 --meituan-only，都会保留已成功的另一平台数据；"
                     "双平台均失败则不加参数全量跑），并核实最新结果变为 complete 且 errors 为空。严禁修改任何线上门店活动。")
    elif row["collect"]:
        lines.append("这是采集类任务：排除现场问题后，可按值守说明里的入口补跑 1 次并确认结果。")
    else:
        lines.append("这不是可自动补跑的任务：只排查原因、排除浏览器等现场问题，不重新提交；"
                     "写清楚影响范围，以及老板要不要补跑、怎么补跑。")
    return "\n".join(lines)


def run_watch(family: str, request: str) -> tuple[int, str]:
    env = dict(os.environ, OPERATION_ROOT=str(ROOT), AI_WATCH_MODE="auto",
               AI_WATCH_REQUEST=request, AI_WATCH_TITLE=FAMILIES[family]["name"])
    result = subprocess.run(["/bin/zsh", str(Path(__file__).with_name("ai_watch_request.zsh"))],
                            env=env, stdout=subprocess.PIPE, text=True, errors="replace")
    clue = re.search(r"^故障线索：(错列|范围|结构|网络|超时|程序|数据)$", result.stdout, re.M)
    return result.returncode, clue.group(1) if clue else ""


def escalate(state, family, items, rows, rc, clue=""):
    # The ledger and the model can contain private data. Persist only fixed labels.
    detail = " ".join(i["detail"] for i in items).lower()
    for label, words in (("错列", ("错列", "跨行误读")), ("范围", ("全国范围", "门店范围")),
                         ("数据", ("拒绝覆盖", "完整性校验失败")), ("网络", ("连接失败", "网络异常")),
                         ("超时", ("超时", "timeout"))):
        if (not clue or label=="错列") and any(w in detail for w in words):
            clue = label
    category = clue if clue in ("范围", "网络", "超时") else "执行"
    stage = {76:"主模型不可用", 77:"超时", "limit":"次数已用完"}.get(rc,"现场未核实恢复")
    platforms = [name for name in ("美团","淘宝闪购") if name in detail.replace("饿了么","淘宝闪购")]
    offline = os.environ.get("WATCH_PRODUCTION") == "1" and "com.summer.operation.hub-worker" not in rows
    event = dict(ref=str(time.time_ns()), category=category, day=state["day"], name=FAMILIES[family]["name"],
                 stage=stage, clue=clue, direct=offline, platform=platforms[0] if len(platforms)==1 else "")
    pending = state.setdefault("fallback", [])
    if offline and any(old.get("direct") and all(old.get(k)==event[k] for k in ("name","day","platform","clue")) for old in pending):
        return
    pending.append(event)
    write_json(STATE_PATH, state)
    if offline:
        contact(family, stage=stage)


def log(message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / "watch.log").open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_local():%F %T}] 自动值守：{message}\n")


def retry_margin(state, current, rows, dry):
    """One local recomputation per night. Never retry an unknown submission."""
    label = "com.summer.operation.order-margin"
    day = current.strftime("%F")
    pending = state.get("margin_retry")
    if not pending and not ("21:32" <= current.strftime("%H:%M") <= "22:10"):
        return None
    if label not in rows or dry:
        return None
    pid, status = rows[label]
    if pending:
        if pending.get("done"):
            return None
        elapsed = time.time() - pending["start"]
        if pid != "-" or elapsed < 90:
            return "checking"
        path = ROOT / "outputs/order_margin/days" / (day + ".json")
        doc = read_json(path, {})
        stamp = parse_time(doc.get("generated_at"))
        ok = (status == "0" and doc.get("status") == "complete" and doc.get("date") == day
              and stamp and stamp.timestamp() >= int(pending["start"]) and doc.get("rows")
              and all(r.get("status") == "ok" for r in doc["rows"]))
        pending.update(done=True, verified=bool(ok))
        return "verified" if ok else "escalate"
    if pid != "-" or status in ("0", "") or lock_busy() or LOCK_DIR.exists():
        return None
    # Reserve before kickstart. Do not kill an existing job or issue a second restart.
    state["margin_retry"] = dict(start=time.time(), done=False)
    write_json(STATE_PATH, state)
    try:
        rc = subprocess.run(["/bin/launchctl", "kickstart", f"gui/{os.getuid()}/{label}"],
                            timeout=15, capture_output=True).returncode
    except (OSError, subprocess.TimeoutExpired):
        rc = -1
    log(f"订单毛利本机重算请求返回 {rc}，下轮核对日期、状态及明细。")
    return "checking"


def auth_notice_exists(current, family):
    path = ROOT / "outputs/ops_notify" / (current.strftime("%F") + ".jsonl")
    if not path.exists():
        return False
    try:
        for line in reversed(path.read_text().splitlines()):
            row = json.loads(line)
            at = parse_time(row.get("at"))
            text = str(row.get("text", ""))
            if (at and 0 <= (current-at).total_seconds() <= MAX_AGE_SECONDS
                    and row.get("channel") == "webhook" and needs_human(text)
                    and (FAMILIES[family]["name"] in text or "安全验证需处理" in text)):
                return True
    except (OSError, ValueError, AttributeError):
        return True  # unknown receipt
    return False


def notify_missing_round(state, candidates, current):
    # A missing process cannot send the fleet's first-failure alert. Reserve before sending.
    import sys
    for item in candidates:
        if item["family"]!="eleme_fleet" or item["human"]:
            continue
        phase = item["key"].split("|")[2]
        if "16:50" <= current.strftime("%H:%M") < "17:00" and "|opening|" not in item["key"]:
            phase = "晚餐开场前仍未核实"
        elif "|stale|" not in item["key"]:
            continue
        seen = state.setdefault("missing_fleet_alert", [])
        if phase in seen:
            continue
        seen.append(phase)
        write_json(STATE_PATH,state)
        text = (f"【淘宝闪购调价｜{phase}数据中断】{item['detail']}可能仍沿用上餐出价。"
                f"请立即核对点金后台实际价格。时间：{current:%F %T}")
        try:
            subprocess.run([sys.executable, str(ROOT / "scripts/ops_notify.py")], input=text,
                           text=True, timeout=35, capture_output=True)
        except (OSError, subprocess.TimeoutExpired):
            log("调价中断提醒回执待核实，不自动重发。")


def contact(family, auth=False, stage=""):
    import sys
    action = "请在平台官方入口完成登录或验证，勿在群里发送验证码。"
    text = f"【技术值守】{FAMILIES[family]['name']}需要协助。\n{action}\n{now_local():%F %T}"
    if not auth:
        text = (f"【技术值守】{FAMILIES[family]['name']}未确认恢复，已记录待建单。\n"
                f"原因：{stage}，技术任务服务未运行。\n影响：本轮结果未经确认，请勿据此重复操作。\n"
                f"下一步：请联系维护人员恢复任务服务，恢复后自动建单。\n时间：{now_local():%F %T}")
    try:
        subprocess.run([sys.executable, str(ROOT / "scripts/ops_notify.py")], input=text,
                       text=True, timeout=35, capture_output=True, env=dict(os.environ, OPS_NOTIFY_CHANNEL="webhook"))
    except (OSError, subprocess.TimeoutExpired):
        log("提醒回执待核实，不自动重发。")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    current = now_local()
    today = current.strftime("%F")
    state = read_json(STATE_PATH, {})
    if state.get("day") != today:
        state = {"day": today, "handled": state.get("handled", {}), "family_runs": {}, "runs": 0,
                 "fallback": [f for f in state.get("fallback", []) if f.get("day") == state.get("day")]}
    cutoff = time.time() - 2 * 86400  # 去重记录只保留两天
    handled: dict[str, str] = {k: v for k, v in (state.get("handled") or {}).items()
                               if float(str(v).split("|")[0] or 0) > cutoff}
    state["handled"] = handled

    runs = read_json(RUNS_PATH, {"tasks": {}})
    rows = launchctl_rows()
    ledger = ledger_candidates(runs, current)
    launches = launchd_candidates(rows)
    audit, audit_recovered = activity_audit_candidates(current)
    if audit or audit_recovered:
        launches = [c for c in launches if c["family"] != "activity_audit"]
    pending = state.setdefault("fleet_pending", {})
    fleet = eleme_candidates(current, rows) + fleet_candidates(current, pending)
    # A launchd exit can precede the ledger age threshold. Never route an auth failure to AI.
    for task_id, task in (runs.get("tasks") or {}).items():
        if not isinstance(task, dict) or task.get("status") != "failed":
            continue
        if needs_human(str(task.get("message", "")), task.get("failure_type", "")):
            for candidate in launches:
                if TASK_FAMILY.get(task_id) == candidate["family"]:
                    candidate["human"] = True
    candidates = [c for c in ledger + launches + audit + fleet
                  if c["key"] not in handled]
    result: dict[str, Any] = {"at": f"{current:%F %T}", "candidates": candidates, "action": "none"}

    def mark(items: list[dict[str, Any]], why: str) -> None:
        for item in items:
            handled[item["key"]] = f"{time.time():.0f}|{why}"

    enabled = not DISABLED_FLAG.exists() and os.environ.get("AI_WATCH_AUTO_ENABLED", "1") == "1"
    if not args.seed and enabled and in_active_window(current):
        stats=state.setdefault("recovery_stats",{})
        if os.environ.get("WATCH_PRODUCTION")=="1":
            guards=[p for p in ("meituan","eleme") if read_json(ROOT/"outputs/platform_auth_guard"/(p+".json"),{}).get("status")=="blocked"]
            for c in candidates:
                if guards and (c["family"] != "eleme_fleet" or "eleme" in guards) and c["family"] not in ("period_summary","order_margin","login_expiry"):
                    c["human"]=True
        # Let in-process and scheduled retries finish before spending an AI call.
        if os.environ.get("WATCH_PRODUCTION") == "1":
            observed = state.setdefault("observed", {})
            ready = []
            for c in candidates:
                family = c["family"]
                running = any(rows.get(label, ("-", ""))[0] != "-" for label in FAMILIES[family]["labels"])
                if c["human"] or (not running and (c["source"] in ("ledger", "fleet", "activity_audit") or
                        time.time()-observed.setdefault(c["key"], time.time()) >= 110)):
                    ready.append(c)
            candidates = ready
            if not args.dry_run:
                if "eleme" not in guards:
                    notify_missing_round(state, fleet, current)
            result["candidates"] = ready
        margin = [c for c in candidates if c["family"] == "order_margin"]
        if margin or state.get("margin_retry", {}).get("done") is False:
            stage = retry_margin(state, current, rows, args.dry_run)
            if stage in ("verified","escalate"):
                stats[stage]=stats.get(stage,0)+1
            if stage in ("checking", "verified"):
                result["action"] = stage
                mark(margin, stage)
                candidates = [c for c in candidates if c not in margin]
            elif stage == "escalate" and not margin:
                candidates.append(dict(family="order_margin", source="local", key="margin-check|"+today,
                                       detail="重算未得到当天完整结果", human=False))
        retry = state.get("margin_retry", {})
        if retry.get("done") and not retry.get("verified") and not retry.get("escalated") and not any(c["family"]=="order_margin" for c in candidates):
            candidates.append(dict(family="order_margin", source="local", key="margin-check|"+today,
                                   detail="重算未得到当天完整结果", human=False))
    if args.seed:
        mark(candidates, "seed")
        result["action"] = "seeded"
    elif not candidates:
        pass
    elif DISABLED_FLAG.exists() or os.environ.get("AI_WATCH_AUTO_ENABLED", "1") != "1":
        mark(candidates, "disabled")
        result["action"] = "disabled"
    elif not in_active_window(current):
        mark(candidates, "outside-window")
        result["action"] = "outside-window"
    else:
        human = [c for c in candidates if c["human"]]
        if human:
            mark(human, "needs-human")
            if not args.dry_run and os.environ.get("WATCH_PRODUCTION") == "1":
                for family in {item["family"] for item in human}:
                    sent = state.setdefault("auth_contact", {})
                    if time.time()-sent.get(family,0) >= AUTH_NOTICE_SECONDS and not auth_notice_exists(current,family):
                        sent[family] = time.time()
                        write_json(STATE_PATH, state)
                        contact(family, auth=True)
            log("需要人工处理（通知器已提醒），不唤醒 Codex：" + "；".join(c["key"] for c in human))
        by_family: dict[str, list[dict[str, Any]]] = {}
        for c in candidates:
            if not c["human"]:
                by_family.setdefault(c["family"], []).append(c)
        family_runs = state.setdefault("family_runs", {})
        cooldowns = state.setdefault("fault_runs", {})
        for family, items in sorted(by_family.items(), key=lambda pair: (pair[0]!="eleme_fleet",pair[0])):
            history = family_runs.get(family, [])
            # Filter each store before batching, including before a limit escalation.
            now = time.time()
            items = [c for c in items if (
                now - cooldowns.get(c["cooldown"], 0) >= FAULT_COOLDOWN_SECONDS
                if "cooldown" in c else not history or now - history[-1] >= TASK_COOLDOWN_SECONDS
            )]
            if family == "longxia_fleet" and items:
                live = {c["key"]: c for c in fleet_candidates(now_local(), pending) if not c["human"]}
                items = [live[c["key"]] for c in items if c["key"] in live]
            if not items:
                continue
            if len(history) >= FAMILY_DAILY_MAX or state.get("runs", 0) >= DAILY_MAX:
                mark(items, "daily-limit")
                if not args.dry_run and os.environ.get("WATCH_PRODUCTION")=="1" and family not in state.setdefault("limit_notice",[]):
                    state["limit_notice"].append(family)
                    escalate(state, family, items, rows, "limit")
                log(f"{FAMILIES[family]['name']}今天的自动值守次数已用完。")
                continue
            if lock_busy():
                result["action"] = "busy"
                break  # 下一轮再试，不标记
            if family == "order_margin" and state.get("margin_retry"):
                request = "订单毛利已尝试本机重算，日期、明细或退出状态未通过。只排查与核实，不得再次补跑。"
            else:
                request = build_request(family, items)
            if family=="realtime" and read_json(ROOT/"outputs/realtime_order_income/last_failed.json",{}).get("retryable") is False:
                request="本次实时采集标记不可重试。只读核实最新日期、目标门店及平台状态，不得补跑或提交。"
            result.update(action="run", family=family, request=request)
            if args.dry_run:
                break
            log(f"唤醒 Codex 处理：{FAMILIES[family]['name']}")
            rc, clue = run_watch(family, request)
            if rc == BUSY_EXIT:
                result["action"] = "busy"
                break
            if family == "order_margin" and state.get("margin_retry"):
                state["margin_retry"]["escalated"] = True
            mark(items, f"watched-rc{rc}")
            if rc==79:
                write_json(STATE_PATH,state)
                if not auth_notice_exists(current,family):
                    contact(family,auth=True)
            elif rc != 0:
                stats["fallback"]=stats.get("fallback",0)+1
                escalate(state, family, items, rows, rc, clue)
            else:
                stats["reported"]=stats.get("reported",0)+1
            history.append(time.time())
            family_runs[family] = history
            for item in items:
                if "cooldown" in item:
                    cooldowns[item["cooldown"]] = history[-1]
            state["runs"] = state.get("runs", 0) + 1
            result["returncode"] = rc
            break  # 每轮只处理一件，其余下一轮
    if not args.dry_run:
        write_json(STATE_PATH, state)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="定时任务失败后自动唤醒 Codex 值守")
    parser.add_argument("--dry-run", action="store_true", help="只显示会处理什么，不唤醒 Codex、不写状态")
    parser.add_argument("--seed", action="store_true", help="把当前已存在的失败记为已处理（首次安装时用）")
    args = parser.parse_args()
    print(json.dumps(dispatch(args), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
