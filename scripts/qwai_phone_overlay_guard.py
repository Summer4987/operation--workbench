#!/usr/bin/env python3
"""Keep the dedicated Mac mini phone's existing QWAI attachment permissions enabled."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import plistlib
import re
import socket
import subprocess
import sys

ADB = Path.home() / "Library/Android/sdk/platform-tools/adb"
PACKAGE = "com.zhiqiweixing.agent"
OPS = ("SYSTEM_ALERT_WINDOW", "10021")
LABEL = "com.summer.operation.qwai-phone-overlay-guard"


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=8).stdout


def usb_serial():
    serial = run(str(ADB), "-d", "get-serialno").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", serial) or serial == "unknown":
        raise RuntimeError("无法识别已连接的 USB 手机")
    return serial


def check(serial):
    if usb_serial() != serial:
        raise RuntimeError("已连接的 USB 手机与安装时的设备不一致")
    appops = (str(ADB), "-s", serial, "shell", "cmd", "appops")
    for op in OPS:
        def allowed():
            status = run(*appops, "get", PACKAGE, op)
            return bool(re.search(r"^\S+:\s+allow(?:[;\s]|$)", status, re.M))

        if not allowed():
            run(*appops, "set", PACKAGE, op, "allow")
            if not allowed():
                raise RuntimeError(f"悬浮窗权限恢复后读回失败（{op}）")
            print(f"{datetime.now().isoformat(timespec='seconds')} 已恢复悬浮窗权限（{op}）")


def install():
    if sys.platform != "darwin" or "mini" not in socket.gethostname().lower():
        raise RuntimeError("只能在 Mac mini 安装")
    serial = usb_serial()
    check(serial)
    home = Path.home() / "Library"
    logs = home / "Logs/xiong-operation/qwai-phone-overlay-guard"
    logs.mkdir(parents=True, exist_ok=True)
    agents = home / "LaunchAgents"
    agents.mkdir(exist_ok=True)
    plist = agents / f"{LABEL}.plist"
    temp = plist.with_suffix(".tmp")
    temp.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/python3", str(Path(__file__).resolve()), "--serial", serial],
        "RunAtLoad": True,
        "StartInterval": 60,
        "StandardOutPath": str(logs / "stdout.log"),
        "StandardErrorPath": str(logs / "stderr.log"),
    }))
    temp.replace(plist)
    domain = f"gui/{os.getuid()}"
    launchctl = "/bin/launchctl"
    if subprocess.run([launchctl, "print", f"{domain}/{LABEL}"], capture_output=True).returncode == 0:
        run(launchctl, "bootout", f"{domain}/{LABEL}")
    run(launchctl, "bootstrap", domain, str(plist))
    print("已安装智企微行悬浮窗权限检查，每分钟执行一次")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--install", action="store_true")
    action.add_argument("--serial")
    args = parser.parse_args()
    try:
        if args.install:
            install()
        else:
            check(args.serial)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(f"{datetime.now().isoformat(timespec='seconds')} 悬浮窗权限检查失败：{detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
