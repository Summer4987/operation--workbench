#!/bin/zsh
# Mac mini：每天 13:00（午餐）和 20:10（晚餐）发送美团 + 淘宝闪购推广时段汇总到通知助手。
set -euo pipefail
ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
CODE="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || exit 64
LABEL="com.summer.operation.promo-period-summary"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/xiong-operation/promo-period-summary"
mkdir -p "$LOG_DIR"
/usr/bin/python3 - "$PLIST" "$LABEL" "$ROOT/business-report-dashboard/.venv/bin/python" "$ROOT" "$LOG_DIR" "$CODE" <<'PY'
import plistlib, sys
plist, label, python, root, log, code = sys.argv[1:]
plistlib.dump({"Label": label, "ProgramArguments": ["/bin/zsh", "-fc", '"$@"; exit $?', label, python, f"{code}/scripts/promo_period_summary.py", "--period", "auto"],
               "WorkingDirectory": root, "StartCalendarInterval": [{"Hour": h, "Minute": m} for h,m in [(10,33),(11,10),(11,50),(12,18),(13,0),(13,10),(20,10)]],
               "EnvironmentVariables": {"OPERATION_ROOT":root,"TZ": "Asia/Shanghai", "PYTHONNOUSERSITE": "1"},
               "StandardOutPath": f"{log}/stdout.log", "StandardErrorPath": f"{log}/stderr.log"}, open(plist, "wb"))
PY
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "已安装：午餐核对、13:00 和 20:10 时段汇总、13:10 复盘（$LABEL）"
