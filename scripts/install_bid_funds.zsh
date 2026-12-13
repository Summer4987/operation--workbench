#!/bin/zsh
set -euo pipefail
ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
CODE="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || exit 64
LABEL="com.summer.operation.bid-funds"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/xiong-operation/bid-funds"
mkdir -p "$LOG_DIR"
/usr/bin/python3 - "$PLIST" "$LABEL" "$ROOT/business-report-dashboard/.venv/bin/python" "$ROOT" "$LOG_DIR" "$CODE" <<'PY'
import plistlib, sys
sys.path.insert(0,sys.argv[6]+"/scripts")
slots = [*range(589,751,3), *range(970,1201,3)]
plist, label, python, root, log, code = sys.argv[1:]
plistlib.dump({"Label": label, "ProgramArguments": ["/bin/zsh", "-fc", '"$@"; exit $?', label, python, f"{code}/scripts/bid_funds.py", "--scheduled"],
               "WorkingDirectory": root, "StartCalendarInterval": [{"Hour": h, "Minute": m} for h,m in map(lambda t:divmod(t,60),slots)],
               "EnvironmentVariables": {"OPERATION_ROOT":root,"TZ": "Asia/Shanghai", "PYTHONNOUSERSITE": "1"},
               "StandardOutPath": f"{log}/stdout.log", "StandardErrorPath": f"{log}/stderr.log"}, open(plist, "wb"))
PY
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "$LABEL"
