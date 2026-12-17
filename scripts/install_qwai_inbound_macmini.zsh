#!/bin/zsh
set -euo pipefail

project="$(cd "$(dirname "$0")/.." && pwd)"
assistant_data="$HOME/.local/share/xiong-wecom-assistant"
robot="$HOME/qiwei-enterprise/Robot-Enterprise-v1.3.0"
label="gui/$(id -u)/com.xiongxiaoxiao.qwai-enterprise"
case "${1:-}" in
  '')
    patch_name=inbound_reservation
    message='Generate YiDa warehouse reservations in the owner chat'
    ;;
  --external-owner)
    patch_name=owner_channels
    message='Pair a verified external WeChat conversation with the existing owner'
    ;;
  --hub-owner)
    patch_name=hub_owner
    message='Route verified owner-only conversations to the local operations hub'
    [[ -r "$project/wecom-assistant/hub.mjs" && -r "$HOME/Library/Application Support/xiong-operation/hub-release/ai-business-center/hub/dialogue.py" ]]
    ;;
  --supplier-orders)
    patch_name=supplier_orders
    message='Restrict supplier groups to validated daily order rows'
    ;;
  --group-learning)
    patch_name=group_learning
    message="Extract limited group facts locally without enabling group chat"
    [[ -r "$HOME/Library/Application Support/xiong-operation/hub-release/ai-business-center/hub/bot_learning.py" ]]
    ;;
  --group-silent)
    patch_name=group_silent
    message="Quarantine group callbacks before chat processing"
    ;;
  --bot-name)
    patch_name=bot_name
    message='Use current WeCom name in phone and delivery alerts'
    ;;
  --warehouse-file)
    patch_name=warehouse_file
    message='Allow one daily Excel attachment only in the external warehouse group'
    ;;
  --sqlite-reuse)
    patch_name=repository_connection_reuse
    message='Reuse one SQLite connection per thread to stop constant WAL index rewrites'
    ;;
  *)
    print -u2 -- '不支持的安装选项'
    exit 2
    ;;
esac
patch_file="$project/scripts/qwai_patches/$patch_name.patch"

[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]]
[[ "$project" == "$assistant_data/source" ]]
[[ "$(git -C "$project" rev-parse HEAD)" == "$(git -C "$project" rev-parse origin/main)" ]]
[[ -z "$(git -C "$project" status --porcelain)" ]]
[[ -z "$(git -C "$robot" status --porcelain)" ]]
[[ -x "$assistant_data/runtime/node" && -r "$assistant_data/templates/inbound.xlsx" ]]
[[ -r "$project/wecom-assistant/node_modules/exceljs/package.json" ]]
launchctl print "$label" > /dev/null

if [[ "$patch_name" == warehouse_file ]] && git -C "$robot" apply --reverse --check "$project/scripts/qwai_patches/bot_name.patch" 2>/dev/null; then
  sed 's/熊小小助手/熊小小BOT/g' "$patch_file" | git -C "$robot" apply --reverse --check -
  print -r -- "已安装 $patch_name"
  exit 0
fi
if git -C "$robot" apply --reverse --check "$patch_file" 2>/dev/null; then
  print -r -- "已安装 $patch_name"
else
  git -C "$robot" apply --index --check "$patch_file"
  git -C "$robot" apply --index "$patch_file"
  git -C "$robot" diff --cached --check
  git -C "$robot" -c user.name=deploy -c user.email=deploy@local \
    commit -m "$message"
fi

if [[ "$patch_name" == bot_name ]]; then
  python3 "$project/scripts/qwai_bot_name.py" "$robot/working/wechat-knowledge-bridge/control"
fi
launchctl kickstart -k "$label"
