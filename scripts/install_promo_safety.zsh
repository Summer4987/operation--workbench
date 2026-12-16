#!/bin/zsh
set -euo pipefail
cd "${0:A:h:h}"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* && "$(git branch --show-current)" == main && -z "$(git status --porcelain)" && "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]]
label=com.summer.operation.promo-safety
plist="$HOME/Library/LaunchAgents/$label.plist"
/usr/bin/python3 - "$plist" "$label" "$PWD" <<'PY'
from pathlib import Path
import plistlib,sys
p,label,code=sys.argv[1:]
base=Path.home()/'Library/Application Support/xiong-operation'
assert Path(code)==base/'lunch-release'
with open(p,'wb') as f:
 plistlib.dump(dict(Label=label,StartInterval=60,ProgramArguments=[str(base/'production/business-report-dashboard/.venv/bin/python'),code+'/scripts/promo_safety.py','--scheduled'],EnvironmentVariables={'TZ':'Asia/Shanghai'},StandardErrorPath=str(base/'production/outputs/promo-safety-error.log')),f)
PY
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
