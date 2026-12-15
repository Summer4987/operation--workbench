#!/bin/zsh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* && "$root" == "$HOME/Library/Application Support/xiong-operation/production" ]] || exit 64
label=com.summer.operation.ops-digest
dir="$root/outputs/ops_digest"
plist="$HOME/Library/LaunchAgents/$label.plist"
mkdir -p -m 700 "$dir"
cd "$root/scripts"
/usr/bin/python3 - "$plist" "$label" "$dir" <<'PY'
import sys,plistlib
from pathlib import Path
import ops_digest,ops_notify
path,label,folder=sys.argv[1:]
assert ops_notify.SEND_LOG_DIR.parent/'ops_digest'==Path(folder)
slots=[dict(Hour=int(t[:2]), Minute=int(t[3:])) for t in ops_digest.SLOTS]
with open(path,'wb') as f:
    plistlib.dump(dict(Label=label,ProgramArguments=['/usr/bin/python3',str(Path.cwd()/'ops_digest.py'),'--scheduled'],
        EnvironmentVariables={'TZ':'Asia/Shanghai'},StartCalendarInterval=slots,
        StandardErrorPath=folder+'/errors.log',StandardOutPath=folder+'/schedule.log'),f)
PY
plutil -lint "$plist"
domain="gui/$(id -u)"
launchctl bootout "$domain/$label" 2>/dev/null || true
launchctl bootstrap "$domain" "$plist"
launchctl print "$domain/$label" >/dev/null
touch "$dir/enabled"
