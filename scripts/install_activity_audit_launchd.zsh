#!/bin/zsh
# 安装每天 08:40（避开 08:00–08:36 上午运营一键采集与午/晚推广调价高峰，且在 09:00 早报之前）的双平台活动只读巡检任务。
# 仅在 Mac mini 生产主机运行，绝不修改任何线上平台活动。
set -euo pipefail
ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
CODE="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || exit 64
LABEL="com.summer.operation.activity-audit"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/xiong-operation/activity-audit"
mkdir -p "$LOG_DIR"
PYTHON="$ROOT/business-report-dashboard/.venv/bin/python"
/usr/bin/python3 - "$PLIST" "$LABEL" "$PYTHON" "$ROOT" "$LOG_DIR" "$CODE" <<'PY'
import plistlib, sys
plist, label, python, root, log, code = sys.argv[1:]
plistlib.dump(
    {
        "Label": label,
        "ProgramArguments": [
            "/bin/zsh",
            "-fc",
            '"$@"; exit $?',
            label,
            python,
            f"{code}/scripts/collect_activity_audit.py",
        ],
        "WorkingDirectory": root,
        "StartCalendarInterval": {"Hour": 8, "Minute": 40},
        "EnvironmentVariables": {
            "OPERATION_ROOT": root,
            "TZ": "Asia/Shanghai",
            "PYTHONNOUSERSITE": "1",
        },
        "StandardOutPath": f"{log}/stdout.log",
        "StandardErrorPath": f"{log}/stderr.log",
    },
    open(plist, "wb"),
)
PY
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "已安装：每天 08:40 双平台活动只读巡检（$LABEL）"
