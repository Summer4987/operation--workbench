#!/bin/zsh
# 安装 Codex 额度提醒：每 30 分钟检查一次，到 80% / 90% / 用完时发到“通知助手”群（规则见 scripts/codex_quota.py 开头）。只在 Mac mini 运行。
set -euo pipefail
ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
[[ "$(hostname | tr '[:upper:]' '[:lower:]')" == *mini* ]] || { echo "仅允许在 Mac mini 安装"; exit 64; }
LABEL="com.summer.operation.codex-quota"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/xiong-operation/codex-quota"  # 不放 ai-watch 目录：那里的日志会被扫描
mkdir -p "$LOG_DIR"
PYTHON="$ROOT/business-report-dashboard/.venv/bin/python"
[[ -x "$PYTHON" ]] || PYTHON=/usr/bin/python3
/usr/bin/python3 - "$PLIST" "$LABEL" "$PYTHON" "$ROOT" "$LOG_DIR" <<'PY'
import plistlib, sys
plist, label, python, root, log = sys.argv[1:]
plistlib.dump({"Label": label, "ProgramArguments": [python, f"{root}/scripts/codex_quota.py", "check"],
               "WorkingDirectory": root, "StartInterval": 1800, "RunAtLoad": True,
               "EnvironmentVariables": {"TZ": "Asia/Shanghai", "PYTHONNOUSERSITE": "1",
                                        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"},
               "StandardOutPath": f"{log}/codex-quota.log", "StandardErrorPath": f"{log}/codex-quota.err.log"},
              open(plist, "wb"))
PY
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "已安装：每 30 分钟检查 Codex 额度（$LABEL）"
