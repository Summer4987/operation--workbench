#!/usr/bin/env python3
"""Mac mini 内存守护：每分钟检查一次内存，每天 08:00、14:00、21:45 检查闲置页面。黄灯连续 10 分钟清理，再持续 15 分钟提醒。

背景：2026-12-01 06:00 左右 Mac mini 因内存耗尽（16GB 用尽、压缩区段 100%、44 个交换文件）
整机卡死约 3 小时，09:22 被内核看门狗强制重启。最大占用是动态壁纸的视频解码服务
（VTDecoderXPCService 4.4GB）、龙虾店长、多个 Chrome。

处理顺序（危险状态持续 3 分钟后才升级，每步之间至少隔 3 分钟）：
  0. 随时：视频解码服务超过 1.5GB 直接结束（系统按需重启它）。
  1. 结束视频解码/照片分析等后台服务，并清理 Chrome 重复标签页（保护正在运行的采集页和验证页）。
  2. 仅在推广时段外（20:00–07:40）且龙虾店长总占用超过 2GB 时重启它；推广时段内绝不重启，直接提醒人工。
  3. 仍未缓解：通知需要人工处理。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get("OPERATION_ROOT") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(Path(__file__).resolve().parent))

STATE_PATH = ROOT / "outputs" / "memory_guard" / "state.json"
LOG_DIR = Path.home() / "Library" / "Logs" / "xiong-operation" / "memory-guard"
LONGXIA_APP = Path.home() / "Applications" / "龙虾店长16店测试.app"
LONGXIA_NAME = "龙虾店长16店测试"

VT_LIMIT_MB = 1536
VT_ESCALATION_MB = 300
LONGXIA_LIMIT_MB = 2048
DANGER_MINUTES = 3
STEP_GAP_SECONDS = 180
NOTIFY_COOLDOWN_SECONDS = 1800
RECOVERY_MINUTES = 5
BACKGROUND_SERVICES = ("VTDecoderXPCService", "mediaanalysisd", "photoanalysisd")


def sh(args: list[str], timeout: int = 20) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def sysctl(name: str) -> str:
    return sh(["/usr/sbin/sysctl", "-n", name]).strip()


def read_metrics() -> dict:
    level = int(sysctl("kern.memorystatus_vm_pressure_level") or 1)
    free_pct = int(sysctl("kern.memorystatus_level") or 100)
    swap = sysctl("vm.swapusage")
    m = re.search(r"used = ([\d.]+)M", swap)
    swap_used = float(m.group(1)) if m else 0.0
    try:
        swapfiles = len([p for p in os.listdir("/System/Volumes/VM") if p.startswith("swapfile")])
    except OSError:
        swapfiles = -1
    return {"level": level, "free_pct": free_pct, "swap_used_mb": round(swap_used), "swapfiles": swapfiles}


def read_processes() -> list[dict]:
    me = os.getuid()
    rows = []
    for line in sh(["/bin/ps", "-axo", "pid=,uid=,rss=,comm="]).splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 4:
            continue
        pid, uid, rss, comm = parts
        rows.append({"pid": int(pid), "uid": int(uid), "mine": int(uid) == me,
                     "mb": int(rss) // 1024, "name": comm.rsplit("/", 1)[-1], "path": comm})
    return rows


def classify(metrics: dict) -> str:
    if metrics["level"] >= 4 or metrics["free_pct"] <= 12 or metrics["swap_used_mb"] >= 8192:
        return "danger"
    if metrics["level"] >= 2 or metrics["free_pct"] <= 25 or metrics["swap_used_mb"] >= 4096:
        return "warn"
    return "ok"


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def log(line: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with (LOG_DIR / f"{datetime.now():%Y-%m-%d}.log").open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {line}\n")


def notify(text: str, dry_run: bool) -> bool:
    if dry_run:
        print("[通知预览]\n" + text)
        return True
    try:
        import ops_notify
        ops_notify.CONFIG_PATH = ROOT / "config" / "ops_notify.json"
        ops_notify.SEND_LOG_DIR = ROOT / "outputs" / "ops_notify"
        ok, out = ops_notify.notify_with_result(text)
        log(f"通知{'已送达' if ok else '失败'}：{out[:120]}")
        return ok
    except Exception as error:  # 通知失败不影响守护动作
        log(f"通知异常：{type(error).__name__}")
        return False


def message(conclusion: str, reason: str, next_step: str) -> str:
    return f"【Mac mini 内存守护】\n结论：{conclusion}\n原因：{reason}\n下一步：{next_step}\n时间：{datetime.now():%m-%d %H:%M}"


def terminate(pid: int, dry_run: bool) -> bool:
    if dry_run:
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    for _ in range(20):
        time.sleep(0.5)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return True


def longxia_total(procs: list[dict]) -> tuple[int, list[dict]]:
    members = [p for p in procs if p["mine"] and LONGXIA_NAME in p["path"]]
    return sum(p["mb"] for p in members), members


def in_fleet_window(now: datetime) -> bool:
    minutes = now.hour * 60 + now.minute
    return 460 <= minutes < 1200


def restart_longxia(dry_run: bool) -> str:
    if dry_run:
        return "预览：将重启龙虾店长"
    sh(["/usr/bin/osascript", "-e", f'tell application "{LONGXIA_NAME}" to quit'], timeout=30)
    for _ in range(30):
        time.sleep(1)
        _, members = longxia_total(read_processes())
        if not members:
            break
    _, members = longxia_total(read_processes())
    for p in members:
        terminate(p["pid"], dry_run)
    time.sleep(3)
    # fleet 任务只在 07:40–20:00 每分钟拉起；其余时间由这里拉起，保持原来常驻状态。
    if not in_fleet_window(datetime.now()):
        sh(["/usr/bin/open", "-g", str(LONGXIA_APP)])
        return "已重启龙虾店长"
    return "已关闭龙虾店长，1 分钟内由定时任务自动拉起"


def safe_scan(dry_run: bool) -> dict:
    args = [sys.executable, str(Path(__file__).with_name("memory_tabs.py"))]
    if not dry_run:
        args.append("--apply")
    try:
        return json.loads(sh(args, timeout=45))
    except ValueError:
        return {"count": 0, "deferred": ["检查未完成"]}


def cleanup_chrome(dry_run: bool) -> str:
    result = safe_scan(dry_run)
    return f"清理闲置页面 {result['count']} 个" + ("，部分检查暂缓" if result["deferred"] else "")


def preventive(state, now, status, metrics, procs, dry_run):
    if status != "warn" or not 0 <= now - state.get("last_run", now) <= 120:
        for key in ("warn_since", "warn_scan", "warn_sent", "warn_attempt"):
            state.pop(key, None)
    if status == "danger":
        return ""
    local = datetime.fromtimestamp(now)
    minute = local.hour * 60 + local.minute
    slot = next((f"{local:%F}-{s}" for s in (480, 840, 1305) if 0 <= minute - s < 15), None)
    scheduled = slot and slot != state.get("clean_slot")
    warning = status == "warn" and now - state.setdefault("warn_since", now) >= 600
    note = ""
    if scheduled or (warning and "warn_scan" not in state):
        result = safe_scan(dry_run)
        note = f"{'定时' if scheduled else '黄灯'}检查，清理 {result['count']} 页"
        if result["deferred"]:
            note += f" 暂缓 {result['deferred']}"
        else:
            if scheduled:
                state["clean_slot"] = slot
            if warning:
                state["warn_scan"] = now
    if warning and not state.get("warn_sent"):
        # 若任务一直占用浏览器，也不能无限期静默。
        start = state.get("warn_scan", state["warn_since"] + 600)
        if now - start >= 900 and now - state.get("warn_attempt", 0) >= 300:
            state["warn_attempt"] = now
            reason = "安全清理检查后仍持续黄灯" if "warn_scan" in state else "部分页面检查暂缓，内存压力持续偏高"
            sent = notify(message("内存压力持续偏高，请查看",
                                  f"{reason}，交换内存 {metrics['swap_used_mb']}MB，占用最多：{top_text(procs)}",
                                  "请查看闲置程序，守护将继续监测"), dry_run)
            state["warn_sent"] = sent
    return note


def top_text(procs: list[dict], n: int = 5) -> str:
    merged: dict[str, int] = {}
    for p in procs:
        key = LONGXIA_NAME if LONGXIA_NAME in p["path"] else ("Chrome" if "Google Chrome" in p["path"] else p["name"])
        merged[key] = merged.get(key, 0) + p["mb"]
    top = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:n]
    return "、".join(f"{k} {v / 1024:.1f}GB" for k, v in top)


def run(dry_run: bool) -> int:
    now = time.time()
    state = load_state()
    metrics = read_metrics()
    procs = read_processes()
    status = classify(metrics)
    lx_mb, _ = longxia_total(procs)
    actions: list[str] = []

    # 0. 视频解码服务异常膨胀：随时处理。
    for p in procs:
        if p["name"] == "VTDecoderXPCService" and p["mine"] and p["mb"] >= VT_LIMIT_MB:
            if terminate(p["pid"], dry_run):
                actions.append(f"结束视频解码服务（{p['mb'] / 1024:.1f}GB）")

    if status == "danger":
        state["danger_since"] = state.get("danger_since") or now
        state.pop("ok_since", None)
    elif status == "ok":
        state["ok_since"] = state.get("ok_since") or now
        state.pop("danger_since", None)
    else:
        state.pop("ok_since", None)
        state.pop("danger_since", None)

    danger_long = state.get("danger_since") and now - state["danger_since"] >= DANGER_MINUTES * 60
    if danger_long and now - state.get("last_step_at", 0) >= STEP_GAP_SECONDS:
        step = int(state.get("step", 0)) + 1
        if step == 1:
            for p in procs:
                if p["mine"] and p["name"] in BACKGROUND_SERVICES and (p["name"] != "VTDecoderXPCService" or p["mb"] >= VT_ESCALATION_MB):
                    if terminate(p["pid"], dry_run):
                        actions.append(f"结束后台服务 {p['name']}")
            actions.append(cleanup_chrome(dry_run))
        elif step == 2:
            # 07:40–20:00 是推广时段，龙虾店长正在调价/巡检，绝不自动重启，直接转人工提醒。
            if lx_mb >= LONGXIA_LIMIT_MB and not in_fleet_window(datetime.now()):
                actions.append(restart_longxia(dry_run) + f"（原占用 {lx_mb / 1024:.1f}GB）")
            else:
                step = 3
        if step >= 3 and not state.get("manual_notified"):
            notify(message("内存持续紧张，自动处理后仍未缓解，需要人工查看",
                           f"空闲 {metrics['free_pct']}%，交换 {metrics['swap_used_mb'] / 1024:.1f}GB；占用最多：{top_text(procs)}",
                           "请远程看一下 Mac mini，必要时关闭不用的程序或重启；继续卡死会被系统强制重启"), dry_run)
            state["manual_notified"] = True
            state["notified_at"] = now
        state["step"] = step
        state["last_step_at"] = now

    note = preventive(state, now, status, metrics, procs, dry_run)
    if actions:
        if now - state.get("notified_at", 0) >= NOTIFY_COOLDOWN_SECONDS or status == "danger":
            notify(message("已自动释放内存：" + "；".join(actions),
                           f"空闲 {metrics['free_pct']}%，交换 {metrics['swap_used_mb'] / 1024:.1f}GB；占用最多：{top_text(procs)}",
                           "继续每分钟监控；仍不缓解会再升级处理并提醒"), dry_run)
            state["notified_at"] = now
        state["alerted"] = True

    if state.get("ok_since") and now - state["ok_since"] >= RECOVERY_MINUTES * 60:
        if state.get("alerted") and state.get("step", 0) > 0:
            notify(message("Mac mini 内存已恢复正常", f"空闲 {metrics['free_pct']}%", "无需处理"), dry_run)
        for key in ("step", "last_step_at", "manual_notified", "alerted"):
            state.pop(key, None)

    state.update(last_run=now, last_status=status, last_metrics=metrics)
    if not dry_run:
        log(f"{status} 空闲{metrics['free_pct']}% 压力{metrics['level']} 交换{metrics['swap_used_mb']}MB/{metrics['swapfiles']}个 "
            f"龙虾{lx_mb}MB | {top_text(procs)}" + (f" | 动作：{'；'.join(actions)}" if actions else "") + (f" | {note}" if note else ""))
        save_state(state)
    else:
        print(json.dumps({"status": status, "metrics": metrics, "actions": actions, "preventive": note, "state": state}, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Mac mini 内存守护")
    parser.add_argument("--dry-run", action="store_true", help="只检查和预览，不结束进程、不发通知")
    args = parser.parse_args()
    return run(args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
