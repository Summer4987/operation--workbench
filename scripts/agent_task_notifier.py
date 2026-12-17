#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import re
import subprocess
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any

from atomic_io import atomic_write_text

import agent_task_monitor
import hermes_schedule_status
import ops_notify
import morning_result_report


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNS_PATH = ROOT / "outputs" / "task_runs" / "latest.json"
DEFAULT_STATE_PATH = ROOT / "outputs" / "agent_task_notifications" / "state.json"
DEFAULT_LOG_PATH = ROOT / "outputs" / "agent_task_notifications" / "latest.log"
DEFAULT_PROMO_BALANCE_STATUS_PATH = ROOT / "outputs" / "promo_balance_status" / "latest.json"
DEFAULT_MORNING_STATUS_PATH = ROOT / "outputs" / "morning_collection_status" / "latest.json"
DEFAULT_TARGET = "weixin"
MAX_BATCH_MESSAGE_CHARS = 3600
MIN_COOLDOWN_SECONDS = 180
ILINK_RATE_LIMIT_MIN_BACKOFF_SECONDS = 1800
ILINK_RATE_LIMIT_MAX_BACKOFF_SECONDS = 21600
COOLDOWN_RE = re.compile(r"cooldown active for\s+([0-9]+(?:\.[0-9]+)?)s", re.IGNORECASE)
TERMINAL_STATUSES = {"success", "failed", "skipped", "warning", "missing"}
STATUS_LABELS = {
    "success": "成功",
    "failed": "失败",
    "skipped": "跳过",
    "warning": "注意",
    "missing": "未记录",
}
STATUS_INTROS = {
    "success": "已经完成",
    "failed": "出问题了",
    "skipped": "这次跳过了",
    "warning": "需要看一下",
    "missing": "还没看到运行记录",
}
DIRECT_TASK_ROWS = {
    "ops.inventory_warning_daily": {
        "id": "ops.inventory_warning_daily",
        "name": "每日库存预警",
        "risk": "low",
        "rerun": {
            "suggested": True,
            "auto_allowed": False,
            "reason": "先核对库存预警接口结果和当天发送记录，避免重复推送。",
        },
    },
    "ops.morning_collection": {
        "id": "ops.morning_collection",
        "name": "上午运营一键采集",
        "risk": "high",
        "rerun": {
            "suggested": True,
            "auto_allowed": False,
            "reason": "上午主流程会碰预算、登录态和发布，只报告不自动补跑。",
        },
    },
    "ops.realtime_order_income": {
        "id": "ops.realtime_order_income",
        "name": "实时单量和营业额采集",
        "risk": "low",
        "rerun": {
            "suggested": True,
            "auto_allowed": True,
            "command": ["/bin/zsh", "scripts/run_realtime_order_income.zsh"],
        },
    },
    "growth.promo_budget": {
        "id": "growth.promo_budget",
        "name": "推广预算任务",
        "risk": "high",
        "rerun": {
            "suggested": True,
            "auto_allowed": False,
            "reason": "会真实提交推广预算，只报告不自动补跑。",
        },
    },
    "growth.promo_balance.low_balance": {
        "id": "growth.promo_balance.low_balance",
        "name": "推广余额低余额预警",
        "risk": "medium",
        "rerun": {
            "suggested": False,
            "auto_allowed": False,
            "reason": "余额充值需要人工处理，Agent 只负责提醒。",
        },
    },
}


def read_json(path: Path, fallback: Any) -> Any:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if payload is not None else fallback
    except Exception:
        return fallback


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def task_signature(task: dict[str, Any]) -> str:
    notification_slot = str(task.get("notification_slot") or "")
    if notification_slot:
        return f"notification_slot|{notification_slot}"
    return "|".join(
        [
            str(task.get("status") or ""),
            str(task.get("finished_at") or task.get("updated_at") or ""),
            str(task.get("message") or ""),
            str(task.get("step") or ""),
        ]
    )


def synthetic_task_from_policy_row(row: dict[str, Any]) -> dict[str, Any] | None:
    status = str(row.get("status") or "")
    if status not in {"attention", "missing", "failed"}:
        return None
    mapped_status = "failed" if status == "failed" else "warning" if status == "attention" else "missing"
    return {
        "status": mapped_status,
        "message": row.get("failure_reason") or row.get("reason") or row.get("status_text") or "",
        "step": row.get("last_run_step") or "",
        "log_path": row.get("evidence") or "",
        "failure_type": row.get("failure_type") or "",
        "updated_at": row.get("last_run_at") or "",
        "finished_at": row.get("last_run_at") or "",
    }


def load_policy_rows() -> dict[str, dict[str, Any]]:
    args = argparse.Namespace(
        config=str(agent_task_monitor.DEFAULT_CONFIG_PATH),
        health=str(agent_task_monitor.DEFAULT_HEALTH_PATH),
        runs=str(agent_task_monitor.DEFAULT_RUNS_PATH),
    )
    payload = agent_task_monitor.build_payload(args)
    rows = {row["id"]: row for row in payload.get("tasks") or []}
    for task_id, row in DIRECT_TASK_ROWS.items():
        rows.setdefault(task_id, row)
    return rows


def load_schedule_issue_tasks() -> dict[str, dict[str, Any]]:
    payload = hermes_schedule_status.collect_status(period="all")
    generated_at = str(payload.get("generated_at") or "")
    generated_day = generated_at[:10]
    issue_tasks: dict[str, dict[str, Any]] = {}
    for row in payload.get("tasks") or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "")
        label = str(row.get("label") or "")
        if not label or label == "com.summer.operation.cainiao-logistics":
            continue
        if status not in {"failed", "missing", "warning"}:
            continue
        task_id = f"schedule.{label}"
        issue_tasks[task_id] = {
            "status": status,
            "message": row.get("reason") or "",
            "step": row.get("name") or label,
            "log_path": row.get("evidence") or "",
            "failure_type": "launchd_schedule",
            "updated_at": row.get("last_at") or generated_day,
            "finished_at": row.get("last_at") or generated_day,
            "extra": {
                "launchd_label": label,
                "schedule": row.get("schedule") or "",
                "status_code": row.get("status_code") or "",
                "latest_due_at": row.get("latest_due_at") or "",
            },
        }
    return issue_tasks


def parse_local_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def task_is_current_for_schedule(task: dict[str, Any], schedule_task: dict[str, Any]) -> bool:
    task_at = parse_local_time(task.get("finished_at") or task.get("updated_at"))
    extra = schedule_task.get("extra") if isinstance(schedule_task.get("extra"), dict) else {}
    due_at = parse_local_time(extra.get("latest_due_at"))
    schedule_at = due_at or parse_local_time(schedule_task.get("finished_at") or schedule_task.get("updated_at"))
    target_date = schedule_at.date() if schedule_at is not None else datetime.now().date()
    if task_at is None or task_at.date() != target_date:
        return False
    if due_at is not None and task_at < due_at:
        return False
    return True


def format_money(value: Any) -> str:
    try:
        return f"{float(value):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value or "未知")


def low_balance_notice_text(items: list[dict[str, Any]], source_generated_at: str) -> str:
    lines = [
        f"余额巡检发现 {len(items)} 个低余额门店。",
        f"采集时间：{source_generated_at or '未知'}。",
        "低余额清单：",
    ]
    for index, item in enumerate(items, start=1):
        platform = str(item.get("platform") or "")
        store_name = str(item.get("store_name") or item.get("store") or "")
        branch = re.search(r"[（(]([^()（）]+)[)）]\s*$", store_name)
        if branch and ("熊小小" in store_name or "pokebear" in store_name.lower()):
            store_name = branch.group(1)
        balance = format_money(item.get("balance"))
        threshold = format_money(item.get("threshold"))
        lines.append(f"{index}. {platform}｜{store_name}｜{balance} 元（阈值 {threshold} 元）")
    lines.extend(["", "处理建议：请先为以上门店充值，再执行预算或出价自动化。"])
    return "\n".join(lines)


def load_promo_balance_alert_tasks(path: Path = DEFAULT_PROMO_BALANCE_STATUS_PATH) -> dict[str, dict[str, Any]]:
    # Balance anomalies belong on the dashboard, including explicit legacy hooks.
    return {}


def send_weixin(message: str, target: str, hermes_bin: str) -> tuple[bool, str]:
    if hasattr(ops_notify, "notify_with_result"):
        delivered, output = ops_notify.notify_with_result(message)
        if delivered:
            return True, f"ops_notify: {output}"
        ops_output = f"ops_notify failed: {output}"
    elif ops_notify.notify(message):
        return True, "ops_notify"
    else:
        ops_output = "ops_notify failed"
    if not ops_notify.legacy_fallback_enabled(ops_notify.load_config()):
        return False, ops_output
    result = subprocess.run(
        [hermes_bin, "send", "--to", target, message],
        cwd=str(ROOT),
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=45,
    )
    output = (result.stdout or "").strip()
    joined_output = " | ".join(part for part in [ops_output, output] if part)
    return result.returncode == 0, joined_output


def cooldown_delay_seconds(output: str, *, minimum: int = MIN_COOLDOWN_SECONDS) -> int:
    match = COOLDOWN_RE.search(str(output or ""))
    if not match:
        return 0
    return max(minimum, int(float(match.group(1))) + 10)


def is_ilink_rate_limited(output: str) -> bool:
    body = str(output or "").lower()
    return "ilink" in body and "rate limited" in body


def delivery_backoff_seconds(output: str, consecutive_failures: int) -> int:
    if is_ilink_rate_limited(output):
        failures = max(1, consecutive_failures)
        return min(
            ILINK_RATE_LIMIT_MAX_BACKOFF_SECONDS,
            ILINK_RATE_LIMIT_MIN_BACKOFF_SECONDS * (2 ** (failures - 1)),
        )
    return cooldown_delay_seconds(output)


def build_batch_message(messages: list[str]) -> str:
    if any(str(message).startswith(('【上午运营分类报告', '【晚间运营', '【实时数据采集')) for message in messages):
        return '\n\n'.join(str(message).strip() for message in messages if str(message).strip())
    clean_messages = [compact_message(message) for message in messages if compact_message(message)]
    if not clean_messages:
        return ""
    if len(clean_messages) == 1:
        return clean_messages[0]
    header = f"我整理了 {len(clean_messages)} 条 Mac mini 自动化更新："
    body = "；".join(clean_messages)
    text = f"{header} {body}"
    if len(text) <= MAX_BATCH_MESSAGE_CHARS:
        return text
    truncated: list[str] = []
    remaining = MAX_BATCH_MESSAGE_CHARS - len(header) - 20
    for message in clean_messages:
        if remaining <= 0:
            break
        chunk = message[: max(0, remaining)]
        truncated.append(chunk.rstrip())
        remaining -= len(chunk) + 8
    return f"{header} " + "；".join(truncated).rstrip() + "。内容过长，已截断。"


def compact_message(message: str) -> str:
    return " ".join(str(message or "").split())


def split_delivery_message(message: str, limit: int = 1800) -> list[str]:
    """Keep every category and newline, splitting on UTF-8 byte boundaries."""
    chunks = []
    current = ''
    for line in message.splitlines(keepends=True):
        if current and len((current+line).encode('utf-8')) > limit:
            chunks.append(current)
            current = ''
        for char in line:
            if len((current+char).encode('utf-8')) > limit:
                chunks.append(current)
                current = ''
            current += char
    if current:
        chunks.append(current)
    return chunks


def morning_collection_notification_context(
    task: dict[str, Any],
    path: Path | None = None,
) -> tuple[list[str], list[str]]:
    path = path or DEFAULT_MORNING_STATUS_PATH
    payload = read_json(path, {})
    task_day = str(task.get("finished_at") or task.get("updated_at") or "")[:10]
    status_day = str(payload.get("finished_at") or payload.get("updated_at") or payload.get("generated_at") or "")[:10]
    if task_day and status_day and task_day != status_day:
        return [], []
    failed = [
        str(item.get("name") or "").strip()
        for item in payload.get("failed_steps") or []
        if isinstance(item, dict) and str(item.get("name") or "").strip() not in {"汇总", "launchd 包装器"}
    ]
    budget_success = [
        str(item.get("name") or "").strip()
        for item in payload.get("successful_steps") or []
        if isinstance(item, dict)
        and "预算真实提交" in str(item.get("name") or "")
        and str(item.get("name") or "").strip()
    ]
    return list(dict.fromkeys(failed)), list(dict.fromkeys(budget_success))


AUTO_WATCH_TASK_IDS = {"ops.realtime_order_income", "growth.promo_budget", "ops.inventory_warning_daily"}
AUTO_WATCH_HUMAN_WORDS = ("验证码", "滑块", "安全验证", "重新登录", "掉线", "未登录", "扫码")


def auto_watch_covers(task_id: str, task: dict[str, Any]) -> bool:
    """失败会被 scripts/ai_watch_auto.py 自动接手时，通知里如实说明（需要人工的登录/验证类除外）。"""
    if task_id not in AUTO_WATCH_TASK_IDS or (ROOT / "config" / "ai_watch_auto.disabled").exists():
        return False
    if task_id == "growth.promo_budget" and "晚餐" not in str(task.get("step") or ""):
        return False
    text = str(task.get("message") or "")
    return task.get("failure_type") != "auth_block" and not any(word in text for word in AUTO_WATCH_HUMAN_WORDS)


def build_message(task_id: str, task: dict[str, Any], row: dict[str, Any], *, runs=None) -> str:
    if task_id == "growth.promo_balance.low_balance":
        return ""  # Dashboard only; never prepare a delivery body.
    if task_id == 'ops.morning_collection':
        payload = morning_result_report.build_payload(task, runs if runs is not None else read_json(DEFAULT_RUNS_PATH, {}), ROOT)
        return morning_result_report.format_report(payload)
    if task_id == 'growth.promo_budget':
        message = str(task.get('message') or '').split('附属步骤失败：')[0].strip()
        result = '成功' if task.get('status') == 'success' else '失败，需处理'
        return f"【晚间运营｜推广设置{result}】\n{message or '尚未取得双平台提交并读回成功的确认，请检查正式看板。'}"
    if task_id == 'ops.realtime_order_income' and task.get('status') == 'success':
        return (f"【实时数据采集成功】\n采集批次：{realtime_slot(task, runs or {})}\n"
                f"完成时间：{task.get('finished_at') or task.get('updated_at') or ''}\n"
                "本轮实时单量和营业额采集、完整性校验及看板发布成功。")
    status = str(task.get("status") or "")
    status_label = STATUS_LABELS.get(status, status or "未知")
    name = row.get("name") or task_id
    updated_at = task.get("finished_at") or task.get("updated_at") or ""
    step = task.get("step") or ""
    message = task.get("message") or ""
    log_path = task.get("log_path") or ""
    failure_type = task.get("failure_type") or ""
    rerun = row.get("rerun") or {}

    if status == "success":
        conclusion = "通过，功能已完成。"
    elif status == "failed":
        conclusion = "未通过，需要处理。"
    elif status == "missing" or failure_type == "launchd_schedule":
        conclusion = "结果未确认，缺少有效完成记录。"
    elif status == "warning":
        conclusion = "存在异常，需要处理。"
    elif status == "skipped":
        conclusion = "已跳过，需要确认是否符合预期。"
    else:
        conclusion = "状态已更新。"

    # 老板视角：结论 → 原因 → 下一步 → 时间；不放命令、日志路径、错误分类等技术细节。
    lines = [f"【{name}｜{status_label}】", f"结论：{name}{conclusion}"]
    if message and status != "success":
        lines.append(f"原因：{' '.join(str(message).split())[:160]}")
    if task_id == "ops.morning_collection" and status == "failed":
        failed_steps, budget_success = morning_collection_notification_context(task)
        if failed_steps:
            lines.append(f"失败项：{'、'.join(failed_steps)}。")
        if budget_success:
            lines.append(f"推广预算：{'、'.join(budget_success)}，不受本次异常影响。")
    if status == "failed":
        if auto_watch_covers(task_id, task):
            lines.append("下一步：自动值守会先排查处理并补跑，结果另行通知；需要你处理时会单独说明。")
        elif rerun.get("suggested") and rerun.get("auto_allowed"):
            lines.append("下一步：系统会自动补跑，补跑结果另行通知。")
        elif rerun.get("suggested"):
            lines.append("下一步：" + (rerun.get("reason") or "该任务不自动补跑，需要人工确认后处理。"))
        else:
            lines.append("下一步：值守会先排查原因，需要你处理时会单独通知。")
    elif status in {"warning", "missing"}:
        lines.append("下一步：先核对看板结果，确认是否需要补跑。")
    elif status == "skipped":
        lines.append("下一步：如果这不是预期跳过，需要查原因。")
    if updated_at:
        lines.append(f"时间：{updated_at}")
    return "\n".join(compact_message(line) for line in lines if compact_message(line))


def morning_notification(task, runs, now):
    """Report unresolved outcomes from 10:00; deduplicate by business outcome."""
    payload = morning_result_report.build_payload(task, runs, ROOT)
    current = datetime.fromtimestamp(now, ZoneInfo('Asia/Shanghai'))
    if (payload['date'] == current.date().isoformat() and current.strftime('%H%M') < '1000'
            and payload['status'] != 'success'):
        return None
    issues = [(row['name'], row['status']) for category in payload['categories']
              for row in category['items'] if row['status'] not in {'success', 'skipped'}]
    signature = 'morning-final|' + json.dumps([payload['date'], payload['status'], issues], ensure_ascii=False)
    return payload, signature


def realtime_slot(task, runs):
    finished = parse_local_time(task.get('finished_at') or task.get('updated_at'))
    starts = [parse_local_time(e.get('created_at')) for e in runs.get('events', [])
              if e.get('task_id') == 'ops.realtime_order_income'
              and e.get('message') == '实时单量收入采集开始。'
              and e.get('status') == 'running']
    starts = [dt for dt in starts if dt and finished and 0 <= (finished-dt).total_seconds() < 1800]
    at = max(starts) if starts else finished
    return at.replace(minute=(at.minute//30)*30, second=0).strftime('%Y-%m-%d %H:%M') if at else ''


def notification_allowed(task_id, task):
    if 'promo_balance' in task_id or 'inventory' in task_id or 'cainiao' in task_id:
        return False
    if task_id in {'ops.morning_collection', 'ops.realtime_order_income'}:
        return True
    if task_id == 'growth.promo_budget':
        return '晚餐' in str(task.get('step') or '') and ('汇总' in str(task.get('step') or '') or '结束' in str(task.get('step') or ''))
    if task_id in {'schedule.com.summer.operation.morning', 'schedule.com.summer.operation.evening',
                   'schedule.com.summer.operation.realtime-order-income'}:
        return task.get('status') != 'success'
    # Unexpected authentication incidents still need prompt human attention.
    text = str(task.get('message') or '')
    return task.get('status') in {'failed', 'warning'} and (
        task.get('failure_type') == 'auth_block' or any(word in text for word in ('验证码', '掉线', '未登录', '重新登录', '安全验证')))


def notify(args: argparse.Namespace) -> dict[str, Any]:
    runs_path = Path(args.runs).expanduser()
    state_path = Path(args.state).expanduser()
    runs = read_json(runs_path, {"tasks": {}})
    tasks = runs.get("tasks") if isinstance(runs.get("tasks"), dict) else {}
    previous_state = read_json(state_path, {"sent": {}})
    sent = previous_state.get("sent") if isinstance(previous_state.get("sent"), dict) else {}
    cooldown_until = float(previous_state.get("cooldown_until") or 0)
    consecutive_failures = int(previous_state.get("consecutive_failures") or 0)
    batch_progress = previous_state.get('batch_progress') or {}
    now = time.time()
    policy_rows = load_policy_rows()
    promo_balance_period = str(getattr(args, "promo_balance_period", "") or "")
    balance_refresh = bool(getattr(args, "promo_balance_refresh", False))
    if promo_balance_period or balance_refresh:
        task_candidates = load_promo_balance_alert_tasks()
        notification_slot = f"{time.strftime('%Y-%m-%d')}|{promo_balance_period}"
        for task in task_candidates.values():
            if balance_refresh:
                payload = read_json(DEFAULT_PROMO_BALANCE_STATUS_PATH, {})
                members = sorted((str(i.get('platform')), str(i.get('store_name'))) for i in payload.get('low_balance_items', []))
                missing = sorted((str(i.get('platform')), str(i.get('store_name'))) for i in payload.get('balance_collection_issues', []))
                signature = hashlib.sha256(json.dumps([members, missing], ensure_ascii=False).encode()).hexdigest()[:20]
                notification_slot = f"{time.strftime('%Y-%m-%d')}|余额巡检|{signature}"
            task["notification_slot"] = notification_slot
    else:
        task_candidates = dict(tasks)
        for task_id, task in load_schedule_issue_tasks().items():
            label = ((task.get("extra") or {}).get("launchd_label") or "") if isinstance(task, dict) else ""
            mapped_task_id = hermes_schedule_status.LABEL_TASK_IDS.get(str(label), "")
            if mapped_task_id and task_is_current_for_schedule(tasks.get(mapped_task_id) or {}, task):
                continue
            task_candidates[task_id] = task
    notifications = []
    pending_signatures: dict[str, str] = {}
    now_sent = dict(sent)

    selected_ids = set(getattr(args, "task_id", None) or [])
    for task_id, task in sorted(task_candidates.items()):
        if task_id in {"ops.cainiao_logistics", "schedule.com.summer.operation.cainiao-logistics"}:
            continue  # Permanently retired, including old failure reminders.
        if selected_ids and task_id not in selected_ids:
            continue
        if not isinstance(task, dict):
            continue
        if task_id not in policy_rows and not args.include_unconfigured and not task_id.startswith("schedule.") and not notification_allowed(task_id, task):
            continue
        if not notification_allowed(task_id, task):
            continue
        status = str(task.get("status") or "")
        if status not in TERMINAL_STATUSES:
            continue
        if status == "success" and task_id in {
            "ops.cainiao_logistics", "schedule.com.summer.operation.cainiao-logistics",
            "ops.inventory_warning_daily", "schedule.com.summer.operation.inventory-warning-daily",
        }:
            continue
        if task_id == 'ops.morning_collection':
            if not morning_result_report.is_final(task):
                continue
            events = morning_result_report.session_events(task, runs)
            if any(e.get('step') == '初始化' and e.get('extra', {}).get('mode') == 'preview' for e in events):
                continue
        if task_id == 'growth.promo_budget' and '午餐' in str(task.get('step') or ''):
            continue  # Included in the final morning result, with read-back evidence.
        realtime_signature = None
        if task_id == 'ops.realtime_order_income' and status == 'success':
            at = parse_local_time(task.get('finished_at') or task.get('updated_at'))
            current = datetime.fromtimestamp(now, ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
            if not at or not 0 <= (current-at).total_seconds() <= 2100:
                continue  # Do not replay historical successes when enabling this rule.
            realtime_signature = 'realtime-success|' + realtime_slot(task, runs)
        morning = None
        if task_id == 'ops.morning_collection':
            morning = morning_notification(task, runs, now)
            if morning is None:
                continue
            # Once today's morning collection has already been reported as full success,
            # do not re-emit a downgraded report later (e.g. after 10:30 realtime deploy refreshes balance files)
            # unless the morning collection task itself actually failed on a later rerun.
            morning_ok_sig = 'morning-final|' + json.dumps([morning[0]['date'], 'success', []], ensure_ascii=False)
            if sent.get(task_id) == morning_ok_sig and status == 'success':
                continue
        signature = morning[1] if morning else realtime_signature or task_signature(task)
        if args.seed:
            now_sent[task_id] = signature
            continue
        if sent.get(task_id) == signature:
            continue
        row = policy_rows.get(task_id, {"id": task_id, "name": task.get("step") or task_id, "rerun": {}})
        message = morning_result_report.format_report(morning[0]) if morning else build_message(task_id, task, row, runs=runs)
        notifications.append(
            {
                "task_id": task_id,
                "status": ("success" if morning[0]["status"] == "success" else "failed") if morning else status,
                "message": message,
                "delivered": bool(args.dry_run),
                "delivery_output": "dry-run" if args.dry_run else "pending-batch-send",
            }
        )
        pending_signatures[task_id] = signature

    skipped_by_cooldown = bool(not args.seed and not args.dry_run and notifications and cooldown_until > now)
    delivery_output = ""
    if skipped_by_cooldown:
        delivery_output = f"cooldown active until {int(cooldown_until)}"
        for item in notifications:
            item["delivered"] = False
            item["delivery_output"] = delivery_output
    elif notifications and not args.dry_run:
        structured_ids = {'ops.morning_collection', 'ops.realtime_order_income', 'growth.promo_budget'}
        separate = any(item["task_id"] in structured_ids for item in notifications) and len(notifications) > 1
        if separate:
            chunks = []
            for item in notifications:
                chunks.extend(split_delivery_message(str(item["message"]).strip()))
            digest = hashlib.sha256("\n\n".join(chunks).encode('utf-8')).hexdigest()
        else:
            batch_message = build_batch_message([str(item["message"]) for item in notifications])
            chunks = split_delivery_message(batch_message)
            digest = hashlib.sha256(batch_message.encode('utf-8')).hexdigest()
        sent_chunks = int(batch_progress.get('sent_chunks', 0)) if batch_progress.get('digest') == digest else 0
        batch_progress = dict(digest=digest, sent_chunks=sent_chunks)
        delivered, delivery_output = False, 'empty-message'
        for index in range(sent_chunks, len(chunks)):
            delivered, delivery_output = send_weixin(chunks[index], args.target, args.hermes_bin)
            if not delivered:
                break
            batch_progress['sent_chunks'] = index+1
        delivered = bool(chunks) and batch_progress['sent_chunks'] == len(chunks)
        for item in notifications:
            item["delivered"] = delivered
            item["delivery_output"] = delivery_output
        if delivered:
            batch_progress = {}
            now_sent.update(pending_signatures)
            cooldown_until = 0
            consecutive_failures = 0
        else:
            consecutive_failures += 1
            delay = delivery_backoff_seconds(delivery_output, consecutive_failures)
            if delay:
                cooldown_until = time.time() + delay
    elif args.dry_run:
        now_sent.update(pending_signatures)

    payload = {
        "runs_path": str(runs_path),
        "state_path": str(state_path),
        "seed": bool(args.seed),
        "dry_run": bool(args.dry_run),
        "target": args.target,
        "notification_count": len(notifications),
        "notifications": notifications,
        "skipped_by_cooldown": skipped_by_cooldown,
        "cooldown_until": cooldown_until,
        "consecutive_failures": consecutive_failures,
        "last_delivery_output": delivery_output,
        "sent": now_sent,
        "batch_progress": batch_progress,
    }
    if not args.no_write:
        if (promo_balance_period or balance_refresh) and notifications and not args.dry_run:
            receipt_period = promo_balance_period or f"余额巡检-{time.strftime('%H%M%S')}"
            receipt_path = state_path.parent / "receipts" / f"{time.strftime('%Y-%m-%d')}-{receipt_period}.json"
            write_json(receipt_path, {
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "period": promo_balance_period or "余额巡检",
                "source_generated_at": next(iter(task_candidates.values()), {}).get("finished_at", ""),
                "dry_run": bool(args.dry_run),
                "notifications": notifications,
            })
        write_json(
            state_path,
            {
                "sent": now_sent,
                "cooldown_until": cooldown_until,
                "consecutive_failures": consecutive_failures,
                "batch_progress": batch_progress,
                "last_delivery_output": delivery_output,
            },
        )
        log_path = Path(args.log).expanduser()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(log_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="按任务完成状态发送运营 Agent 自动化结果通知，默认使用企微 Webhook")
    parser.add_argument("--task-id", action="append", help="仅发送指定任务，可重复传入")
    parser.add_argument("--runs", default=str(DEFAULT_RUNS_PATH), help="任务运行状态 JSON")
    parser.add_argument("--state", default=str(DEFAULT_STATE_PATH), help="去重状态文件")
    parser.add_argument("--log", default=str(DEFAULT_LOG_PATH), help="最近一次通知器运行日志")
    parser.add_argument("--target", default=DEFAULT_TARGET, help="Hermes send 目标，默认 weixin home channel")
    parser.add_argument("--hermes-bin", default=str(Path.home() / ".local" / "bin" / "hermes"), help="Hermes CLI 路径")
    parser.add_argument("--seed", action="store_true", help="只记录当前状态，不发送历史通知")
    parser.add_argument("--dry-run", action="store_true", help="只打印将发送的通知，不实际发送")
    parser.add_argument("--no-write", action="store_true", help="不写 state/log 文件")
    parser.add_argument("--include-unconfigured", action="store_true", help="允许未进入通知配置的任务主动推送")
    parser.add_argument("--promo-balance-refresh", action="store_true", help="兼容旧入口：余额异常仅展示看板，不发送企微")
    parser.add_argument(
        "--promo-balance-period",
        choices=("上午", "下午"),
        default="",
        help="兼容旧入口：不再发送余额企微通知。",
    )
    args = parser.parse_args()

    # The scheduler and task-finalization hooks share deduplication state.
    lock_path = Path(args.state).expanduser().with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("通知器正在运行，待发送结果由当前进程或下次定时检查处理。")
            return 0
        payload = notify(args)
    if args.seed:
        print(f"已记录当前任务状态，未发送历史通知：{len(payload['sent'])} 个任务。")
    else:
        print(f"本次新增通知：{payload['notification_count']} 条。")
        for item in payload["notifications"]:
            print(f"- {item['task_id']} {item['status']} delivered={item['delivered']}")
            print(f"  发送回执：{item['delivery_output']}")
    if (args.promo_balance_period or args.promo_balance_refresh) and not args.dry_run and any(
        not item["delivered"] for item in payload["notifications"]
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
