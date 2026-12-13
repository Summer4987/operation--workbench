#!/bin/zsh
# 安装 Mac mini 内存守护（每 60 秒检查一次）。只在 Mac mini 生产目录运行。
set -euo pipefail

code="$(cd "$(dirname "$0")/.." && pwd)"
root="${OPERATION_ROOT:-$code}"
expected="$HOME/Library/Application Support/xiong-operation/production"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || { print -u2 -- '只能在 Mac mini 上安装'; exit 2; }
[[ "$root" == "$expected" ]] || { print -u2 -- '请在生产目录运行'; exit 2; }

label=com.summer.operation.memory-guard
plist="$HOME/Library/LaunchAgents/$label.plist"
python="$root/business-report-dashboard/.venv/bin/python"
logdir="$HOME/Library/Logs/xiong-operation/memory-guard"
mkdir -p "$logdir"
[[ -x "$python" ]]
OPERATION_ROOT="$root" "$python" "$code/scripts/memory_guard.py" --dry-run > /dev/null

cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>$label</string>
	<key>ProgramArguments</key>
	<array>
		<string>$python</string>
		<string>$code/scripts/memory_guard.py</string>
	</array>
	<key>EnvironmentVariables</key>
	<dict>
		<key>OPERATION_ROOT</key><string>$root</string>
		<key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin</string>
		<key>PYTHONNOUSERSITE</key><string>1</string>
		<key>TZ</key><string>Asia/Shanghai</string>
	</dict>
	<key>WorkingDirectory</key><string>$root</string>
	<key>StartInterval</key><integer>60</integer>
	<key>RunAtLoad</key><true/>
	<key>ProcessType</key><string>Interactive</string>
	<key>StandardOutPath</key><string>$logdir/launchd.out.log</string>
	<key>StandardErrorPath</key><string>$logdir/launchd.err.log</string>
</dict>
</plist>
PLIST
plutil -lint "$plist" > /dev/null
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
print -r -- "已安装 $label"
