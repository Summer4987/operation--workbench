#!/bin/zsh
set -euo pipefail
ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
CODE="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || exit 64
LABEL="com.summer.operation.longxia-advisor"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/xiong-operation/longxia-advisor"
mkdir -p "$LOG_DIR"
/usr/bin/python3 - "$PLIST" "$LABEL" "$ROOT/business-report-dashboard/.venv/bin/python" "$ROOT" "$LOG_DIR" "$CODE" <<'PY'
import plistlib, sys
plist, label, python, root, log, code = sys.argv[1:]
plistlib.dump({"Label": label, "ProgramArguments": ["/bin/zsh", "-fc", '"$@"; exit $?', label, python, f"{code}/scripts/longxia_advisor.py", "--scheduled"],
               "WorkingDirectory": root, "StartCalendarInterval": [{"Hour": h, "Minute": m} for h,m in [(9,45),(11,35),(18,5)]],
               "EnvironmentVariables": {"OPERATION_ROOT":root,"TZ": "Asia/Shanghai", "PYTHONNOUSERSITE": "1"},
               "StandardOutPath": f"{log}/stdout.log", "StandardErrorPath": f"{log}/stderr.log"}, open(plist, "wb"))
PY
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "$LABEL"
