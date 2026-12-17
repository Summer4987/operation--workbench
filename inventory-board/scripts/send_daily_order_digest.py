"""Cloud timer entry (15:30 Asia/Shanghai): send the daily-supply order digest.

Runs as root from systemd (xiongxiaoxiao-daily-order-digest.timer). It loads the
running inventory-board service's working directory and environment, so the digest
uses exactly the deployed code, webhook and robot settings.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
import sys


def service(prop):
    return subprocess.check_output(["systemctl", "show", "inventory-board", "-p", prop, "--value"], text=True).strip()


def main():
    # A timer reload can start the service early. Never resend yesterday's digest.
    now = datetime.now(timezone(timedelta(hours=8)))
    if (now.hour, now.minute) < (15, 30):
        print(json.dumps({"status": "skipped_before_cutoff"}))
        return
    pid, workdir = service("MainPID"), service("WorkingDirectory")
    if not pid or pid == "0" or not workdir:
        raise SystemExit("inventory-board is not running")
    with open(f"/proc/{pid}/environ", encoding="utf-8", errors="replace") as handle:
        os.environ.update(dict(e.split("=", 1) for e in handle.read().split("\0") if "=" in e))
    os.chdir(workdir)
    sys.path.insert(0, workdir)
    from app import main as app_main
    result = app_main.send_daily_order_digest(now)
    print(json.dumps(result, ensure_ascii=False))
    if result.get("missing") or (result["status"] == "ready" and (not result["robot"] or result["backup"] != "sent")):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
