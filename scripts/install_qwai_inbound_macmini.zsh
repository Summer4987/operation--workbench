#!/bin/zsh
set -euo pipefail

project="$(cd "$(dirname "$0")/.." && pwd)"
assistant_data="$HOME/.local/share/xiong-wecom-assistant"
robot="$HOME/qiwei-enterprise/Robot-Enterprise-v1.3.0"
patch_file="$project/scripts/qwai_patches/inbound_reservation.patch"
label="gui/$(id -u)/com.xiongxiaoxiao.qwai-enterprise"

[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]]
[[ "$project" == "$assistant_data/source" ]]
[[ "$(git -C "$project" rev-parse HEAD)" == "$(git -C "$project" rev-parse origin/main)" ]]
[[ -z "$(git -C "$project" status --porcelain)" ]]
[[ -z "$(git -C "$robot" status --porcelain)" ]]
[[ -x "$assistant_data/runtime/node" && -r "$assistant_data/templates/inbound.xlsx" ]]
[[ -r "$project/wecom-assistant/node_modules/exceljs/package.json" ]]
launchctl print "$label" > /dev/null

if git -C "$robot" apply --reverse --check "$patch_file" 2>/dev/null; then
  print -r -- '易代仓预约补丁已安装'
else
  git -C "$robot" apply --index --check "$patch_file"
  git -C "$robot" apply --index "$patch_file"
  git -C "$robot" diff --cached --check
  git -C "$robot" -c user.name=deploy -c user.email=deploy@local \
    commit -m 'Generate YiDa warehouse reservations in the owner chat'
fi

launchctl kickstart -k "$label"
