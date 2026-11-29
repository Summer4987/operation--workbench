#!/usr/bin/env python3
"""淘宝闪购浏览器任务锁：同一个 Chrome（按调试端口区分）同一时间只让一个任务操作。

与美团的账号排队相同的思路。锁是一个目录 outputs/eleme_browser_lock/<端口>.lock，
里面的 owner.json 记录持有者；持有进程已退出或超过 20 分钟视为失效。
Node 端（dianjin-mac 仓库 scripts/eleme-fleet.mjs）使用同一格式。
已持有锁的任务调用子任务时设置 ELEME_BROWSER_LOCK_HELD=<端口,...>，子任务不再重复加锁。

命令行：eleme_browser_lock.py --port 9223 --owner 订单毛利 --wait 300 -- <命令...>
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("OPERATION_ROOT") or Path(__file__).resolve().parents[1])
LOCK_ROOT = ROOT / "outputs" / "eleme_browser_lock"
STALE_SECONDS = 20 * 60


def port_of(debug_url: str) -> str:
    return debug_url.rstrip("/").rsplit(":", 1)[-1]


def held_ports() -> set[str]:
    return {p.strip() for p in os.environ.get("ELEME_BROWSER_LOCK_HELD", "").split(",") if p.strip()}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _stale(lock_dir: Path) -> bool:
    try:
        owner = json.loads((lock_dir / "owner.json").read_text(encoding="utf-8"))
    except Exception:
        # 刚创建、还没写入 owner：给 10 秒宽限
        try:
            return time.time() - lock_dir.stat().st_mtime > 10
        except FileNotFoundError:
            return False
    return not _alive(int(owner.get("pid") or 0)) or time.time() - float(owner.get("at") or 0) > STALE_SECONDS


def current_owner(port: str) -> dict:
    try:
        return json.loads((LOCK_ROOT / f"{port}.lock" / "owner.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


@contextlib.contextmanager
def browser_lock(port: str, owner: str, wait_seconds: float = 300):
    """拿到锁才进入；等不到抛 TimeoutError。已在 ELEME_BROWSER_LOCK_HELD 里的端口直接放行。"""
    port = str(port)
    if port in held_ports():
        yield
        return
    LOCK_ROOT.mkdir(parents=True, exist_ok=True)
    lock_dir = LOCK_ROOT / f"{port}.lock"
    deadline = time.time() + wait_seconds
    while True:
        try:
            lock_dir.mkdir()
            break
        except FileExistsError:
            if _stale(lock_dir):
                shutil.rmtree(lock_dir, ignore_errors=True)
                continue
            if time.time() >= deadline:
                raise TimeoutError(f"淘宝闪购浏览器 {port} 正被“{current_owner(port).get('owner', '其他任务')}”占用")
            time.sleep(2)
    (lock_dir / "owner.json").write_text(
        json.dumps({"pid": os.getpid(), "owner": owner, "at": time.time()}, ensure_ascii=False), encoding="utf-8")
    previous = os.environ.get("ELEME_BROWSER_LOCK_HELD", "")
    os.environ["ELEME_BROWSER_LOCK_HELD"] = ",".join(sorted(held_ports() | {port}))
    try:
        yield
    finally:
        os.environ["ELEME_BROWSER_LOCK_HELD"] = previous
        try:
            if json.loads((lock_dir / "owner.json").read_text(encoding="utf-8")).get("pid") == os.getpid():
                shutil.rmtree(lock_dir, ignore_errors=True)
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="持有淘宝闪购浏览器锁运行一个命令")
    parser.add_argument("--port", required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--wait", type=float, default=300)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("缺少要运行的命令")
    try:
        with browser_lock(args.port, args.owner, args.wait):
            return subprocess.call(command)
    except TimeoutError as exc:
        print(str(exc), file=sys.stderr)
        return 75


if __name__ == "__main__":
    raise SystemExit(main())
