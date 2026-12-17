#!/usr/bin/env python3
"""Mac mini 上 Codex 额度提醒：快用完、已用完时发到“通知助手”群，免得值守悄悄停了没人知道。

额度数据来自 Codex 自己写的会话记录（~/.codex/sessions/**/rollout-*.jsonl 里的 rate_limits），
AI 值守（ai_watch_request.zsh / morning_ai_watch.zsh）和熊小小BOT的 Codex 问答用的是同一个账号，所以一处就能看全。

用法：
  codex_quota.py check              定时检查（launchd 每 30 分钟），到 80% / 90% / 用完各提醒一次
  codex_quota.py check --log FILE   一次 Codex 运行结束后检查它的日志，撞上额度上限立即提醒
  codex_quota.py gate               启动 Codex 前调用：已确认用完时退出码 3（调用方跳过并说明），否则 0
定时检查由 launchd `com.summer.operation.codex-quota` 运行（scripts/install_codex_quota_launchd.zsh 安装）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("OPERATION_ROOT") or Path(__file__).resolve().parents[1])
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
STATE_PATH = ROOT / "outputs" / "ai_watch" / "codex_quota_state.json"
# 其它会调用 Codex 的地方：它们撞上额度时，日志里会出现下面的提示。
EXTRA_LOG_GLOBS = (
    (Path.home() / "Library" / "Logs" / "xiong-operation" / "ai-watch", "*.log"),
    (Path.home() / "qiwei-enterprise" / "Robot-Enterprise-v1.3.0" / "working" / "wechat-knowledge-bridge"
     / "control" / "codex-exec", "*"),
)
LIMIT_PATTERN = re.compile(r"hit your usage limit|usage_limit_reached|rate_limit_reached_type\"\s*:\s*\"", re.I)
LEVELS = ((100, "exhausted"), (90, "critical"), (80, "warning"))
LEVEL_RANK = {"ok": 0, "warning": 1, "critical": 2, "exhausted": 3}
SESSION_MAX_AGE = 8 * 86400
RECENT_LOG_SECONDS = 2 * 3600
GATE_EXIT = 3


def window_name(minutes: Any) -> str:
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return "额度"
    if minutes >= 7 * 24 * 60 - 60:
        return "每周额度"
    if minutes >= 24 * 60:
        return f"{round(minutes / 1440)} 天额度"
    return f"{round(minutes / 60)} 小时额度"


def fmt_time(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%m月%d日 %H:%M")
    except (TypeError, ValueError, OSError):
        return "未知时间"


def latest_rate_limits(home: Path = CODEX_HOME, now: float | None = None) -> tuple[dict | None, float]:
    """返回最近一次会话里记录的 rate_limits 及其记录时间。"""
    now = now or time.time()
    files = []
    for folder in (home / "sessions", home / "archived_sessions"):
        if folder.is_dir():
            files += [p for p in folder.rglob("rollout-*.jsonl") if now - p.stat().st_mtime < SESSION_MAX_AGE]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files[:20]:
        found = None
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"rate_limits"' not in line:
                        continue
                    try:
                        payload = json.loads(line).get("payload") or {}
                    except json.JSONDecodeError:
                        continue
                    if isinstance(payload.get("rate_limits"), dict):
                        found = payload["rate_limits"]
        except OSError:
            continue
        if found:
            return found, path.stat().st_mtime
    return None, 0.0


def windows(limits: dict | None, now: float) -> list[dict]:
    """把 primary / secondary 整理成 [{name, used, resets_at}]；已过重置时间的窗口视为清零。"""
    rows = []
    for key in ("primary", "secondary"):
        win = (limits or {}).get(key)
        if not isinstance(win, dict) or win.get("used_percent") is None:
            continue
        resets_at = float(win.get("resets_at") or 0)
        used = float(win["used_percent"])
        if resets_at and resets_at <= now:
            used = 0.0
        rows.append({"key": key, "name": window_name(win.get("window_minutes")), "used": used, "resets_at": resets_at})
    return rows


def level_of(used: float) -> str:
    for threshold, level in LEVELS:
        if used >= threshold:
            return level
    return "ok"


def log_hit_limit(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            return bool(LIMIT_PATTERN.search(fh.read()[-200_000:]))
    except OSError:
        return False


def recent_codex_logs(now: float) -> list[Path]:
    hits = []
    for folder, pattern in EXTRA_LOG_GLOBS:
        if not folder.is_dir():
            continue
        for path in folder.glob(pattern):
            try:
                if path.is_file() and now - path.stat().st_mtime < RECENT_LOG_SECONDS:
                    hits.append(path)
            except OSError:
                continue
    return hits


def read_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)


def notify(text: str) -> bool:
    py = ROOT / "business-report-dashboard" / ".venv" / "bin" / "python"
    py_bin = str(py) if py.exists() else sys.executable
    try:
        return subprocess.run([py_bin, str(ROOT / "scripts" / "ops_notify.py"), text], cwd=ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60).returncode == 0
    except Exception:
        return False


def message(level: str, name: str, used: float, resets_at: float, now: float) -> str:
    when = fmt_time(resets_at) if resets_at else "额度重置后"
    if level == "exhausted":
        head = "【Codex 额度已用完】"
        conclusion = "Mac mini 上的 Codex 额度用完了：AI 值守（自动值守、上午值守、“值守：…”）和熊小小BOT的 Codex 问答都会停，定时任务失败后没人自动接手。"
        reason = f"{name}已用 {used:.0f}%。" if used else "Codex 运行时返回“额度已用完”。"
        nxt = f"约 {when} 自动恢复；在那之前定时任务失败要人工处理。等不及可以在 ChatGPT 网页的设置→用量里购买额度或升级套餐。"
    else:
        head = "【Codex 额度快用完】" if level == "critical" else "【Codex 额度提醒】"
        conclusion = f"Mac mini 上的 Codex {name}已用 {used:.0f}%，用完后 AI 值守和熊小小BOT的 Codex 问答会停。"
        reason = "值守排障和助手问答都在消耗同一个账号的额度。"
        nxt = f"{when} 重置。这段时间少让值守做非必要的事；如果重置前可能用完，可提前在 ChatGPT 网页的设置→用量里买额度。"
    return "\n".join([head, f"结论：{conclusion}", f"原因：{reason}", f"下一步：{nxt}",
                      f"时间：{datetime.fromtimestamp(now):%Y-%m-%d %H:%M}"])


def check(log: Path | None = None, now: float | None = None, send=notify) -> dict:
    now = now or time.time()
    state = read_state()
    sent = state.setdefault("sent", {})
    limits, seen_at = latest_rate_limits(now=now)
    rows = windows(limits, now)
    result: dict[str, Any] = {"windows": rows, "seen_at": seen_at, "notified": []}

    # 1) 按额度百分比：每个窗口每个级别只提醒一次（窗口重置后重新计）。
    for row in rows:
        level = level_of(row["used"])
        key = f"{row['key']}|{row['resets_at']:.0f}"
        if LEVEL_RANK[level] > LEVEL_RANK.get(sent.get(key, "ok"), 0):
            if send(message(level, row["name"], row["used"], row["resets_at"], now)):
                sent[key] = level
                result["notified"].append(level)
            if level == "exhausted":
                state["exhausted_until"] = row["resets_at"]

    # 2) 按运行日志：Codex 直接报“额度已用完”（百分比还没来得及记下来时也能发现）。
    candidates = [log] if log else recent_codex_logs(now)
    seen_logs: dict[str, float] = {k: v for k, v in (state.get("seen_logs") or {}).items() if v > now - 86400}
    hits = []
    for path in candidates:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if seen_logs.get(str(path)) == mtime or not log_hit_limit(path):
            continue  # 同一份日志只算一次
        seen_logs[str(path)] = mtime
        hits.append(path)
    state["seen_logs"] = seen_logs
    if hits:
        reset = max((r["resets_at"] for r in rows if r["resets_at"] > now), default=0.0)
        if float(state.get("exhausted_until") or 0) <= now:
            already = any(v == "exhausted" for k, v in sent.items() if reset and k.endswith(f"|{reset:.0f}"))
            if not already and send(message("exhausted", "额度", 0, reset, now)):
                result["notified"].append("exhausted-log")
                if reset:
                    sent[f"log|{reset:.0f}"] = "exhausted"
        state["exhausted_until"] = reset or now + 3600  # 不知道重置时间时，1 小时后再试
        result["limit_logs"] = [str(p) for p in hits]

    # 只保留最近的去重记录
    state["sent"] = {k: v for k, v in sent.items() if float(k.split("|")[-1] or 0) > now - 14 * 86400}
    state["checked_at"] = now
    write_state(state)
    result["exhausted_until"] = state.get("exhausted_until")
    return result


def gate(now: float | None = None) -> int:
    now = now or time.time()
    until = float(read_state().get("exhausted_until") or 0)
    if until > now:
        print(f"Codex 额度已用完，约 {fmt_time(until)} 恢复")
        return GATE_EXIT
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Codex 额度提醒")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--log", type=Path)
    sub.add_parser("gate")
    args = parser.parse_args()
    if args.cmd == "gate":
        return gate()
    print(json.dumps(check(args.log), ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
