#!/bin/zsh
# 安装自动值守调度：每 2 分钟检查定时任务是否失败，失败时自动唤醒 Codex（规则见 docs/AI_WATCH_AUTO.md）。只在 Mac mini 生产主机运行。
# 首次安装会把当前已存在的失败记为已处理，避免一装上就去处理旧问题。关闭：创建 config/ai_watch_auto.disabled。
set -euo pipefail
ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || { echo "仅允许在 Mac mini 安装"; exit 64; }
LABEL="com.summer.operation.ai-watch-auto"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/xiong-operation/ai-watch"
mkdir -p "$LOG_DIR"
PYTHON="$ROOT/business-report-dashboard/.venv/bin/python"
[[ -x "$PYTHON" ]] || PYTHON=/usr/bin/python3
[[ -e "$ROOT/outputs/ai_watch/auto_state.json" ]] || "$PYTHON" "$ROOT/scripts/ai_watch_auto.py" --seed >/dev/null
/usr/bin/python3 - "$PLIST" "$LABEL" "$PYTHON" "$ROOT" "$LOG_DIR" <<'PY'
import plistlib, sys
plist, label, python, root, log = sys.argv[1:]
plistlib.dump({"Label": label, "ProgramArguments": [python, f"{root}/scripts/ai_watch_auto.py"],
               "WorkingDirectory": root, "StartInterval": 120, "RunAtLoad": False,
               "EnvironmentVariables": {"TZ": "Asia/Shanghai", "PYTHONNOUSERSITE": "1",
                                        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"},
               "StandardOutPath": f"{log}/auto-dispatch.log", "StandardErrorPath": f"{log}/auto-dispatch.err.log"},
              open(plist, "wb"))
PY
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "已安装：每 2 分钟检查定时任务失败并自动唤醒值守（$LABEL）"
