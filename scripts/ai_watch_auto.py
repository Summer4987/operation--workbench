#!/usr/bin/env python3
"""自动值守调度：定时任务失败后自动唤醒 Mac mini 上的 Codex 排查处理，不需要老板在工作助手里喊。

由 launchd `com.summer.operation.ai-watch-auto` 每 2 分钟运行一次。规则见 docs/AI_WATCH_AUTO.md。
发现失败的两个来源：
  1. 任务账本 outputs/task_runs/latest.json 里刚失败的任务；
  2. launchd 定时任务最近一次退出码非 0（覆盖不写账本的任务，如 ROI、毛利、时段汇总）。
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
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("OPERATION_ROOT") or Path(__file__).resolve().parents[1])
RUNS_PATH = ROOT / "outputs" / "task_runs" / "latest.json"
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
    "order_margin": {"name": "订单毛利统计", "task_ids": set(),
                     "labels": {"com.summer.operation.order-margin"}, "collect": False},
    "period_summary": {"name": "推广时段汇总", "task_ids": set(),
                       "labels": {"com.summer.operation.promo-period-summary"}, "collect": False},
    "login_expiry": {"name": "美团登录到期检查", "task_ids": set(),
                     "labels": {"com.summer.operation.meituan-login-expiry"}, "collect": False},
}
TASK_FAMILY = {tid: fam for fam, row in FAMILIES.items() for tid in row["task_ids"]}
LABEL_FAMILY = {label: fam for fam, row in FAMILIES.items() for label in row["labels"]}

# 需要人亲自处理的情况：通知器已经提醒老板，Codex 介入也解决不了，不浪费一次值守。
HUMAN_WORDS = ("验证码", "滑块", "安全验证", "重新登录", "掉线", "未登录", "扫码", "_____tmd_____", "x5secdata", "punish")

ACTIVE_START, ACTIVE_END = "07:30", "22:30"
MIN_AGE_SECONDS = 120          # 给任务自身的内部重试留时间
MAX_AGE_SECONDS = 45 * 60      # 太久之前的失败不再追
FAMILY_COOLDOWN_SECONDS = 30 * 60
FAMILY_DAILY_MAX = 3
DAILY_MAX = int(os.environ.get("AI_WATCH_AUTO_MAX_RUNS") or 8)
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
    elif row["collect"]:
        lines.append("这是采集类任务：排除现场问题后，可按值守说明里的入口补跑 1 次并确认结果。")
    else:
        lines.append("这不是可自动补跑的任务：只排查原因、排除浏览器等现场问题，不重新提交；"
                     "写清楚影响范围，以及老板要不要补跑、怎么补跑。")
    return "\n".join(lines)


def run_watch(family: str, request: str) -> int:
    env = dict(os.environ, OPERATION_ROOT=str(ROOT), AI_WATCH_MODE="auto",
               AI_WATCH_REQUEST=request, AI_WATCH_TITLE=FAMILIES[family]["name"])
    return subprocess.run(["/bin/zsh", str(ROOT / "scripts" / "ai_watch_request.zsh")], env=env).returncode


def log(message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / "watch.log").open("a", encoding="utf-8") as fh:
        fh.write(f"[{now_local():%F %T}] 自动值守：{message}\n")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    current = now_local()
    today = current.strftime("%F")
    state = read_json(STATE_PATH, {})
    if state.get("day") != today:
        state = {"day": today, "handled": state.get("handled", {}), "family_runs": {}, "runs": 0}
    cutoff = time.time() - 2 * 86400  # 去重记录只保留两天
    handled: dict[str, str] = {k: v for k, v in (state.get("handled") or {}).items()
                               if float(str(v).split("|")[0] or 0) > cutoff}
    state["handled"] = handled

    runs = read_json(RUNS_PATH, {"tasks": {}})
    candidates = [c for c in ledger_candidates(runs, current) + launchd_candidates(launchctl_rows())
                  if c["key"] not in handled]
    result: dict[str, Any] = {"at": f"{current:%F %T}", "candidates": candidates, "action": "none"}

    def mark(items: list[dict[str, Any]], why: str) -> None:
        for item in items:
            handled[item["key"]] = f"{time.time():.0f}|{why}"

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
            log("需要人工处理（通知器已提醒），不唤醒 Codex：" + "；".join(c["key"] for c in human))
        by_family: dict[str, list[dict[str, Any]]] = {}
        for c in candidates:
            if not c["human"]:
                by_family.setdefault(c["family"], []).append(c)
        family_runs = state.setdefault("family_runs", {})
        for family, items in sorted(by_family.items()):
            history = family_runs.get(family, [])
            if len(history) >= FAMILY_DAILY_MAX or state.get("runs", 0) >= DAILY_MAX:
                mark(items, "daily-limit")
                log(f"{FAMILIES[family]['name']}今天的自动值守次数已用完，只保留通知。")
                continue
            if history and time.time() - history[-1] < FAMILY_COOLDOWN_SECONDS:
                continue  # 刚处理过同一类问题，冷却后再看
            if lock_busy():
                result["action"] = "busy"
                break  # 下一轮再试，不标记
            request = build_request(family, items)
            result.update(action="run", family=family, request=request)
            if args.dry_run:
                break
            log(f"唤醒 Codex 处理：{FAMILIES[family]['name']}")
            rc = run_watch(family, request)
            if rc == BUSY_EXIT:
                result["action"] = "busy"
                break
            mark(items, f"watched-rc{rc}")
            history.append(time.time())
            family_runs[family] = history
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
