#!/bin/zsh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* && "$root" == "$HOME/Library/Application Support/xiong-operation/production" ]] || exit 64
dir="$root/outputs/ops_digest"
[[ -f "$dir/enabled" ]] || exit 65
label=com.summer.operation.ops-wechat-receipts
plist="$HOME/Library/LaunchAgents/$label.plist"
cd "$root/scripts"
/usr/bin/python3 - "$plist" "$label" "$dir" <<'PY'
import sys,plistlib
from pathlib import Path
import ops_wechat,ops_notify
ops_wechat.owner()
assert ops_notify.ASSISTANT_TOKEN.is_file()
path,label,folder=sys.argv[1:]
with open(path,'wb') as f:
    plistlib.dump(dict(Label=label,ProgramArguments=['/usr/bin/python3',str(Path.cwd()/'ops_notify.py'),'--check-wechat-receipts'],
        StartInterval=30,RunAtLoad=True,StandardErrorPath=folder+'/receipts.log'),f)
PY
plutil -lint "$plist"
domain="gui/$(id -u)"
launchctl bootout "$domain/$label" 2>/dev/null || true
launchctl bootstrap "$domain" "$plist"
launchctl print "$domain/$label" >/dev/null
touch "$dir/personal-wechat"
