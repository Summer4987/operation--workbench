#!/bin/zsh
set -euo pipefail

ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
# Direct calls from production must use the same verified UI as the launchd wrapper.
BASE="$HOME/Library/Application Support/xiong-operation"
if [[ "$ROOT" == "$BASE/production" && -z "${OPERATION_UI_SOURCE_ROOT:-}" ]]; then
  export OPERATION_UI_SOURCE_ROOT="$BASE/order-margin-release"
fi
UI_SOURCE_ROOT="${OPERATION_UI_SOURCE_ROOT:-$ROOT}"
if [[ "$ROOT" == "$BASE/production" ]]; then
  # Serialize only workbench publishers. Fleet workers never acquire this lock.
  mkdir -p "$ROOT/outputs/locks"
  zmodload zsh/system
  publish_lock="$ROOT/outputs/locks/workbench-publish.lock"
  : >> "$publish_lock"
  zsystem flock -t 90 -f publish_fd "$publish_lock" || {
    echo "看板发布仍在进行，保留当前发布。" >&2
    exit 1
  }
  [[ "${UI_SOURCE_ROOT:A}" != "${ROOT:A}" && -f "$UI_SOURCE_ROOT/scripts/customer_complaints.py" &&
     -f "$UI_SOURCE_ROOT/scripts/render_customer_messages.py" &&
     -f "$UI_SOURCE_ROOT/business-report-dashboard/process_reports.py" &&
     -f "$UI_SOURCE_ROOT/account-permissions/member.js" ]] || {
    echo "未找到独立看板发布版本，保留线上页面。" >&2
    exit 1
  }
fi
SERVER="${OPERATION_CLOUD_SERVER:-ubuntu@139.155.148.169}"
REMOTE_DIR="${OPERATION_CLOUD_REMOTE_DIR:-/var/www/html/operation-workbench}"
PUBLIC_URL="${OPERATION_CLOUD_PUBLIC_URL:-https://139.155.148.169/operation-workbench/}"
DEPLOY_MODE="${OPERATION_CLOUD_DEPLOY_MODE:-ui-data}"
DEPLOY_VERSION="${OPERATION_DEPLOY_VERSION:-$(date +%Y%m%d%H%M%S)}"
STAGE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/operation-workbench-deploy.XXXXXX")"
trap 'rm -rf "$STAGE_DIR"' EXIT
SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 -o ServerAliveCountMax=2)
IDENTITY_FILE="${OPERATION_CLOUD_IDENTITY_FILE:-$HOME/.ssh/xiong_operation_cloud_ed25519}"
if [[ -f "$IDENTITY_FILE" ]]; then
  SSH_OPTS+=(-i "$IDENTITY_FILE")
fi

cd "$ROOT"

PYTHON="$ROOT/business-report-dashboard/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="/Users/summer/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
fi
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

run_optional() {
  local label="$1"
  shift
  if ! "$@"; then
    echo "警告：${label}失败，继续发布其它已生成数据。" >&2
  fi
}

if [[ "${WORKBENCH_SKIP_BUDGET_SYNC:-0}" != 1 ]]; then
  "$PYTHON" scripts/sync_promo_budget_overrides.py
fi
if [[ "$DEPLOY_MODE" != "data-only" ]]; then
  "$PYTHON" business-report-dashboard/process_reports.py --render-existing
fi
run_optional "日报重点状态更新" "$PYTHON" scripts/build_daily_focus_status.py
run_optional "评价待办状态更新" "$PYTHON" scripts/build_review_action_status.py
# Realtime publication reuses the existing daily report. Re-reading every workbook
# twice per collection can exhaust the launchd publication timeout.
if [[ "$DEPLOY_MODE" != "data-only" ]]; then
  run_optional "直营店日报看板生成" "$PYTHON" business-report-dashboard/process_direct_reports.py
fi
run_optional "客服消息网页生成" "$PYTHON" scripts/render_customer_messages.py
run_optional "推广余额状态更新" "$PYTHON" scripts/build_promo_balance_status.py --complete-morning
"$PYTHON" scripts/build_agent_mobile_status.py
"$PYTHON" scripts/build_workbench_data.py
mkdir -p "$STAGE_DIR/data"
"$PYTHON" - <<PY
from pathlib import Path
import shutil
import re

root = Path("$ROOT")
ui_root = Path("$UI_SOURCE_ROOT")
stage = Path("$STAGE_DIR")
version = "$DEPLOY_VERSION"
if stage.exists():
    shutil.rmtree(stage)
stage.mkdir(parents=True, exist_ok=True)
(stage / "data").mkdir(parents=True, exist_ok=True)

index = (ui_root / "index.html").read_text(encoding="utf-8")
for name in ("workbench-data.js", "workbench.js", "workbench.css", "eleme-bidding.js", "order-margin.js"):
    index = re.sub(rf'(\./{re.escape(name)}\?v=)[^"]+', rf'\g<1>{version}', index)
(stage / "index.html").write_text(index, encoding="utf-8")

for name in ("workbench.css", "workbench.js", "workbench-data.js", "account-session.js", "eleme-bidding.js", "order-margin.js"):
    asset_root = root if name == "workbench-data.js" else ui_root
    (stage / name).write_bytes((asset_root / name).read_bytes())
copy_agent_page = root / "agent.html"
if copy_agent_page.exists():
    (stage / "agent.html").write_bytes(copy_agent_page.read_bytes())
(stage / "data" / "realtime-history.json").write_bytes((root / "data" / "realtime-history.json").read_bytes())

def copy_if_exists(source: Path, target: Path) -> None:
    if source.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

def copy_tree_if_exists(source: Path, target: Path) -> None:
    if source.exists():
        shutil.copytree(source, target, dirs_exist_ok=True)

copy_if_exists(root / "PROJECT_TREE.md", stage / "PROJECT_TREE.md")
copy_if_exists(root / "outputs/eleme_bid_dashboard/latest.json", stage / "outputs/eleme_bid_dashboard/latest.json")
copy_tree_if_exists(root / "business-report-dashboard" / "dashboard", stage / "business-report-dashboard" / "dashboard")
copy_tree_if_exists(root / "business-report-dashboard" / "direct-dashboard", stage / "business-report-dashboard" / "direct-dashboard")
if ui_root.resolve() != root.resolve():
    import importlib.util
    import json
    import sys
    pr_path = ui_root / "business-report-dashboard" / "process_reports.py"
    if pr_path.exists():
        spec = importlib.util.spec_from_file_location("ui_process_reports", pr_path)
        pr_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pr_mod)
        targets = [("direct-latest.json", "direct-dashboard")]
        if "$DEPLOY_MODE" != "data-only":
            targets.insert(0, ("latest.json", "dashboard"))
        for data_name, target_sub in targets:
            payload_file = root / "business-report-dashboard" / "data" / data_name
            if payload_file.exists():
                payload = json.loads(payload_file.read_text(encoding="utf-8"))
                if isinstance(payload, dict) and payload.get("generated_at") and pr_mod.latest_report_date(payload):
                    orig_dir = pr_mod.DASHBOARD_DIR
                    try:
                        pr_mod.DASHBOARD_DIR = stage / "business-report-dashboard" / target_sub
                        pr_mod.write_dashboard(payload)
                        pr_mod.write_store_reports(payload)
                    finally:
                        pr_mod.DASHBOARD_DIR = orig_dir
    cm_path = ui_root / "scripts" / "render_customer_messages.py"
    if cm_path.exists():
        scripts_dir = str(ui_root / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        spec = importlib.util.spec_from_file_location("ui_render_customer_messages", cm_path)
        cm_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cm_mod)
        cm_mod.ROOT = root
        cm_mod.OUT = root / "outputs" / "customer_messages"
        cm_mod.WEB = stage / "business-report-dashboard" / "direct-dashboard" / "customer-messages"
        cm_mod.build(generate=True)
copy_tree_if_exists(root / "franchise-contract-generator", stage / "franchise-contract-generator")
copy_tree_if_exists(root / "floor-plan-designer", stage / "floor-plan-designer")
copy_tree_if_exists(ui_root / "account-permissions", stage / "account-permissions")
for name in ("latest.json", "unified_daily.csv", "unified_reviews.csv", "direct-latest.json", "direct_unified_daily.csv", "direct_unified_reviews.csv"):
    copy_if_exists(root / "business-report-dashboard" / "data" / name, stage / "business-report-dashboard" / "data" / name)
for name in ("index.html", "meituan-budget.html", "styles.css", "app.js", "latest.json", "latest-data.js", "budget-editor.html"):
    copy_if_exists(root / "store-inspection" / name, stage / "store-inspection" / name)
for name in ("index.html", "styles.css", "app.js", "logic.js", "rules.js", "current_state.js", "execution_preview.js"):
    copy_if_exists(root / "dianjin-prototype" / name, stage / "dianjin-prototype" / name)
for name in ("latest.json", "latest-data.js"):
    copy_if_exists(root / "outputs" / "promo_budget_preview" / name, stage / "outputs" / "promo_budget_preview" / name)
copy_if_exists(root / "outputs" / "agent_mobile" / "latest.json", stage / "outputs" / "agent_mobile" / "latest.json")
copy_if_exists(root / "outputs" / "realtime_order_income" / "latest.json", stage / "outputs" / "realtime_order_income" / "latest.json")
PY

ssh "${SSH_OPTS[@]}" "$SERVER" "sudo mkdir -p '$REMOTE_DIR' && sudo chown -R \$(whoami):\$(whoami) '$REMOTE_DIR' && chmod -R u+rwX '$REMOTE_DIR'"

validate_realtime_history_deploy() {
  local local_file="$STAGE_DIR/data/realtime-history.json"
  local local_metrics local_count local_latest
  local_metrics="$("$PYTHON" - "$local_file" <<'PY'
import json
import sys
from pathlib import Path

payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
snapshots = payload.get("snapshots") or []
if not snapshots:
    raise SystemExit("待发布实时历史没有快照，拒绝覆盖线上数据。")
latest = str(snapshots[-1].get("generated_at") or "").replace(" ", "T")
print(len(snapshots), latest)
PY
)"
  read -r local_count local_latest <<< "$local_metrics"

  if ssh "${SSH_OPTS[@]}" "$SERVER" \
    "python3 - '$REMOTE_DIR/data/realtime-history.json' '$local_count' '$local_latest' '${ALLOW_REALTIME_HISTORY_SHRINK:-0}'" <<'PY'
import json
import sys
from pathlib import Path

remote_path = Path(sys.argv[1])
local_count = int(sys.argv[2])
local_latest = sys.argv[3]
allow_shrink = sys.argv[4] == "1"
if not remote_path.exists():
    raise SystemExit(0)

payload = json.loads(remote_path.read_text(encoding="utf-8"))
snapshots = payload.get("snapshots") or []
remote_count = len(snapshots)
remote_latest = str(snapshots[-1].get("generated_at") or "").replace(" ", "T") if snapshots else ""
history_regressed = bool(
    remote_latest
    and (
        not local_latest
        or local_latest < remote_latest
        or (local_latest == remote_latest and local_count < remote_count)
    )
)
if not allow_shrink and history_regressed:
    raise SystemExit(
        "拒绝用较旧的实时历史覆盖线上数据："
        f"待发布 count={local_count}, latest={local_latest or '-'}；"
        f"线上 count={remote_count}, latest={remote_latest or '-'}。"
    )
PY
  then
    PUBLISH_REALTIME_HISTORY=1
  else
    PUBLISH_REALTIME_HISTORY=0
    echo "实时历史较线上旧，本次保留线上实时历史，继续发布其它工作台数据。" >&2
  fi
}

if [[ "$DEPLOY_MODE" != "data-only" ]]; then
  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/account-permissions'"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/account-permissions/" "$SERVER:$REMOTE_DIR/account-permissions/"
fi

PUBLISH_REALTIME_HISTORY=1
validate_realtime_history_deploy

validate_franchise_daily_deploy() {
  local local_file="$STAGE_DIR/business-report-dashboard/data/latest.json"
  local local_latest
  local_latest="$("$PYTHON" - "$local_file" <<'PY'
import json
import sys
from pathlib import Path

payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
dates = [str(item) for item in payload.get("source_dates") or [] if item]
if not dates:
    raise SystemExit("待发布加盟店日报没有有效日期，跳过加盟店日报发布。")
print(max(dates))
PY
)"

  if ssh "${SSH_OPTS[@]}" "$SERVER" \
    "python3 - '$REMOTE_DIR/business-report-dashboard/data/latest.json' '$local_latest' '${ALLOW_FRANCHISE_DAILY_REGRESSION:-0}'" <<'PY'
import json
import sys
from pathlib import Path

remote_path = Path(sys.argv[1])
local_latest = sys.argv[2]
allow_regression = sys.argv[3] == "1"
if not remote_path.exists():
    raise SystemExit(0)

payload = json.loads(remote_path.read_text(encoding="utf-8"))
dates = [str(item) for item in payload.get("source_dates") or [] if item]
remote_latest = max(dates) if dates else ""
if not allow_regression and remote_latest and local_latest < remote_latest:
    raise SystemExit(
        "拒绝用较旧的加盟店日报覆盖线上数据："
        f"待发布 latest={local_latest}；线上 latest={remote_latest}。"
    )
PY
  then
    PUBLISH_FRANCHISE_DAILY=1
  else
    PUBLISH_FRANCHISE_DAILY=0
    echo "加盟店日报较线上旧，本次保留线上日报，继续发布其它工作台数据。" >&2
  fi
}

PUBLISH_FRANCHISE_DAILY=1
if [[ "$DEPLOY_MODE" != "data-only" ]]; then
  validate_franchise_daily_deploy
fi

# Publish only the read-only catalogue before the dashboard that embeds it.
if grep -q 'id="skills"' "$STAGE_DIR/index.html"; then
  rsync -az --checksum --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" "$UI_SOURCE_ROOT/ops-skills/index.html" "$SERVER:$REMOTE_DIR/ops-skills/"
fi

if [[ "$DEPLOY_MODE" == "full" ]]; then
  rsync -az --delete \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/index.html" "$STAGE_DIR/account-session.js" "$STAGE_DIR/order-margin.js" "$STAGE_DIR/workbench.css" "$STAGE_DIR/workbench.js" "$STAGE_DIR/workbench-data.js" "$STAGE_DIR/PROJECT_TREE.md" \
    "$SERVER:$REMOTE_DIR/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/agent.html" \
    "$SERVER:$REMOTE_DIR/"

  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/business-report-dashboard/data'"
  if [[ "$PUBLISH_FRANCHISE_DAILY" == "1" ]]; then
    rsync -az --delete --exclude='/direct-dashboard/' --exclude='/data/' \
      -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/business-report-dashboard/dashboard/" \
      "$SERVER:$REMOTE_DIR/business-report-dashboard/"
    rsync -az -e "ssh ${SSH_OPTS[*]}" "$STAGE_DIR/business-report-dashboard/data/" "$SERVER:$REMOTE_DIR/business-report-dashboard/data/"
  fi
  rsync -az --delete --delete-excluded --exclude='* 2.html' \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/business-report-dashboard/direct-dashboard/" \
    "$SERVER:$REMOTE_DIR/business-report-dashboard/direct-dashboard/"
  rsync -az --delete --exclude='* 2*' \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/franchise-contract-generator/" \
    "$SERVER:$REMOTE_DIR/franchise-contract-generator/"

  rsync -az --delete --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/floor-plan-designer/" \
    "$SERVER:$REMOTE_DIR/floor-plan-designer/"

  rsync -az --delete \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/store-inspection/" \
    "$SERVER:$REMOTE_DIR/store-inspection/"

  rsync -az --delete \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/dianjin-prototype/" \
    "$SERVER:$REMOTE_DIR/dianjin-prototype/"

  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/outputs/promo_budget_preview'"
  rsync -az -e "ssh ${SSH_OPTS[*]}" "$STAGE_DIR/outputs/promo_budget_preview/" "$SERVER:$REMOTE_DIR/outputs/promo_budget_preview/"
  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/outputs/agent_mobile'"
  rsync -az -e "ssh ${SSH_OPTS[*]}" "$STAGE_DIR/outputs/agent_mobile/" "$SERVER:$REMOTE_DIR/outputs/agent_mobile/"
  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/outputs/realtime_order_income'"
  rsync -az -e "ssh ${SSH_OPTS[*]}" "$STAGE_DIR/outputs/realtime_order_income/" "$SERVER:$REMOTE_DIR/outputs/realtime_order_income/"
elif [[ "$DEPLOY_MODE" == "data-only" ]]; then
  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/data' '$REMOTE_DIR/business-report-dashboard/data' '$REMOTE_DIR/business-report-dashboard/direct-dashboard' '$REMOTE_DIR/outputs/agent_mobile' '$REMOTE_DIR/outputs/realtime_order_income' '$REMOTE_DIR/outputs/promo_budget_preview'"
  # The installed publisher uses the verified UI checkout. Ship the scripts
  # matching its index before updating that index, even on scheduled refreshes.
  if [[ "$UI_SOURCE_ROOT" != "$ROOT" ]]; then
    rsync -az --checksum --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/workbench.css" "$STAGE_DIR/workbench.js" "$SERVER:$REMOTE_DIR/"
  fi
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/index.html" "$STAGE_DIR/account-session.js" "$STAGE_DIR/order-margin.js" "$STAGE_DIR/agent.html" \
    "$STAGE_DIR/workbench-data.js" \
    "$SERVER:$REMOTE_DIR/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/outputs/agent_mobile/latest.json" \
    "$SERVER:$REMOTE_DIR/outputs/agent_mobile/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/outputs/realtime_order_income/latest.json" \
    "$SERVER:$REMOTE_DIR/outputs/realtime_order_income/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/outputs/promo_budget_preview/latest.json" "$STAGE_DIR/outputs/promo_budget_preview/latest-data.js" \
    "$SERVER:$REMOTE_DIR/outputs/promo_budget_preview/"
  if [[ "$PUBLISH_REALTIME_HISTORY" == "1" ]]; then
    rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/data/realtime-history.json" \
      "$SERVER:$REMOTE_DIR/data/"
  fi
  rsync -az --delete --delete-excluded --exclude='* 2.html' --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/business-report-dashboard/direct-dashboard/" \
    "$SERVER:$REMOTE_DIR/business-report-dashboard/direct-dashboard/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/business-report-dashboard/data/direct-latest.json" "$STAGE_DIR/business-report-dashboard/data/direct_unified_daily.csv" "$STAGE_DIR/business-report-dashboard/data/direct_unified_reviews.csv" \
    "$SERVER:$REMOTE_DIR/business-report-dashboard/data/"
  echo "已按 data-only 模式发布，更新工作台数据、Agent 手机入口、实时明细、预算预览、实时历史、直营日报数据和直营日报独立看板。"
else
  ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/data' '$REMOTE_DIR/business-report-dashboard/data' '$REMOTE_DIR/business-report-dashboard/direct-dashboard' '$REMOTE_DIR/store-inspection' '$REMOTE_DIR/outputs/agent_mobile' '$REMOTE_DIR/outputs/realtime_order_income' '$REMOTE_DIR/outputs/promo_budget_preview'"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/index.html" "$STAGE_DIR/account-session.js" "$STAGE_DIR/order-margin.js" "$STAGE_DIR/agent.html" "$STAGE_DIR/workbench.css" "$STAGE_DIR/workbench.js" "$STAGE_DIR/workbench-data.js" \
    "$SERVER:$REMOTE_DIR/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/outputs/agent_mobile/latest.json" \
    "$SERVER:$REMOTE_DIR/outputs/agent_mobile/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/outputs/realtime_order_income/latest.json" \
    "$SERVER:$REMOTE_DIR/outputs/realtime_order_income/"
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/outputs/promo_budget_preview/latest.json" "$STAGE_DIR/outputs/promo_budget_preview/latest-data.js" \
    "$SERVER:$REMOTE_DIR/outputs/promo_budget_preview/"
  if [[ "$PUBLISH_REALTIME_HISTORY" == "1" ]]; then
    rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/data/realtime-history.json" \
      "$SERVER:$REMOTE_DIR/data/"
  fi
  if [[ "$PUBLISH_FRANCHISE_DAILY" == "1" ]]; then
    rsync -az --delete --exclude='/direct-dashboard/' --exclude='/data/' --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/business-report-dashboard/dashboard/" \
      "$SERVER:$REMOTE_DIR/business-report-dashboard/"
  fi
  rsync -az --delete --delete-excluded --exclude='* 2.html' --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/business-report-dashboard/direct-dashboard/" \
    "$SERVER:$REMOTE_DIR/business-report-dashboard/direct-dashboard/"
  rsync -az --delete --exclude='* 2*' --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/franchise-contract-generator/" \
    "$SERVER:$REMOTE_DIR/franchise-contract-generator/"
  rsync -az --delete --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    -e "ssh ${SSH_OPTS[*]}" \
    "$STAGE_DIR/floor-plan-designer/" \
    "$SERVER:$REMOTE_DIR/floor-plan-designer/"
  if [[ "$PUBLISH_FRANCHISE_DAILY" == "1" ]]; then
    rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/business-report-dashboard/data/" \
      "$SERVER:$REMOTE_DIR/business-report-dashboard/data/"
  fi
  if [[ -f "$STAGE_DIR/store-inspection/latest.json" && -f "$STAGE_DIR/store-inspection/latest-data.js" ]]; then
    rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      -e "ssh ${SSH_OPTS[*]}" \
      "$STAGE_DIR/store-inspection/latest.json" "$STAGE_DIR/store-inspection/latest-data.js" \
      "$SERVER:$REMOTE_DIR/store-inspection/"
  else
    echo "提示：本地没有余额巡检 latest.json/latest-data.js，跳过余额巡检静态数据发布。"
  fi
  echo "已按 ui-data 模式发布，更新首页 UI、工作台数据、实时明细、预算预览、加盟/直营日报和余额巡检数据。"
fi

ssh "${SSH_OPTS[@]}" "$SERVER" "find '$REMOTE_DIR' -type d -exec chmod 755 {} + && find '$REMOTE_DIR' -type f -exec chmod 644 {} +"

# The read-only Eleme page is shipped in every mode, including data-only.
ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/outputs/eleme_bid_dashboard'"
rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r -e "ssh ${SSH_OPTS[*]}" "$STAGE_DIR/eleme-bidding.js" "$SERVER:$REMOTE_DIR/"
# The dedicated readback publisher owns latest.json once installed. Avoid
# overwriting a newer round with the earlier snapshot from this long build.
ELEME_FEED_MANAGED=0
if [[ -f "$ROOT/outputs/eleme_bid_dashboard/published.sha256" ]] && launchctl print "gui/$(id -u)/com.summer.operation.eleme-dashboard" >/dev/null 2>&1; then
  ELEME_FEED_MANAGED=1
else
  rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r -e "ssh ${SSH_OPTS[*]}" "$STAGE_DIR/outputs/eleme_bid_dashboard/latest.json" "$SERVER:$REMOTE_DIR/outputs/eleme_bid_dashboard/"
fi

verify_remote_file() {
  local file="$1"
  local local_file="${2:-$file}"
  local local_hash remote_hash
  local_hash="$(shasum -a 256 "$local_file" | awk '{print $1}')"
  remote_hash="$(ssh "${SSH_OPTS[@]}" "$SERVER" "sha256sum '$REMOTE_DIR/$file'" | awk '{print $1}')"
  if [[ "$local_hash" != "$remote_hash" ]]; then
    echo "发布校验失败：$file 本地与云端不一致" >&2
    echo "local:  $local_hash" >&2
    echo "remote: $remote_hash" >&2
    exit 1
  fi
}

if [[ "$UI_SOURCE_ROOT" != "$ROOT" ]]; then
  for page in direct-dashboard/index.html direct-dashboard/customer-messages/index.html; do
    verify_remote_file "business-report-dashboard/$page" "$STAGE_DIR/business-report-dashboard/$page"
  done
  if [[ "$DEPLOY_MODE" != "data-only" ]]; then
    for page in index.html app.js member.html member.js; do
      verify_remote_file "account-permissions/$page" "$STAGE_DIR/account-permissions/$page"
    done
  fi
fi
verify_remote_file "eleme-bidding.js" "$STAGE_DIR/eleme-bidding.js"
verify_remote_file "order-margin.js" "$STAGE_DIR/order-margin.js"
if [[ "$ELEME_FEED_MANAGED" == 0 ]]; then
  verify_remote_file "outputs/eleme_bid_dashboard/latest.json" "$STAGE_DIR/outputs/eleme_bid_dashboard/latest.json"
fi

if [[ "$DEPLOY_MODE" == "data-only" ]]; then
  if [[ "$UI_SOURCE_ROOT" != "$ROOT" ]]; then
    verify_remote_file "workbench.css" "$STAGE_DIR/workbench.css"
    verify_remote_file "workbench.js" "$STAGE_DIR/workbench.js"
  fi
  verify_remote_file "index.html" "$STAGE_DIR/index.html"
  verify_remote_file "agent.html" "$STAGE_DIR/agent.html"
  verify_remote_file "outputs/agent_mobile/latest.json" "$STAGE_DIR/outputs/agent_mobile/latest.json"
  verify_remote_file "outputs/realtime_order_income/latest.json" "$STAGE_DIR/outputs/realtime_order_income/latest.json"
  verify_remote_file "outputs/promo_budget_preview/latest.json" "$STAGE_DIR/outputs/promo_budget_preview/latest.json"
  if [[ "$PUBLISH_REALTIME_HISTORY" == "1" ]]; then
    verify_remote_file "data/realtime-history.json" "$STAGE_DIR/data/realtime-history.json"
  fi
  verify_remote_file "workbench-data.js" "$STAGE_DIR/workbench-data.js"
  verify_remote_file "business-report-dashboard/data/direct-latest.json" "$STAGE_DIR/business-report-dashboard/data/direct-latest.json"
else
  verify_remote_file "index.html" "$STAGE_DIR/index.html"
  verify_remote_file "agent.html" "$STAGE_DIR/agent.html"
  verify_remote_file "outputs/agent_mobile/latest.json" "$STAGE_DIR/outputs/agent_mobile/latest.json"
  verify_remote_file "outputs/realtime_order_income/latest.json" "$STAGE_DIR/outputs/realtime_order_income/latest.json"
  verify_remote_file "outputs/promo_budget_preview/latest.json" "$STAGE_DIR/outputs/promo_budget_preview/latest.json"
  if [[ "$PUBLISH_REALTIME_HISTORY" == "1" ]]; then
    verify_remote_file "data/realtime-history.json" "$STAGE_DIR/data/realtime-history.json"
  fi
  verify_remote_file "workbench.css" "$STAGE_DIR/workbench.css"
  verify_remote_file "workbench.js" "$STAGE_DIR/workbench.js"
  verify_remote_file "workbench-data.js" "$STAGE_DIR/workbench-data.js"
  if [[ "$PUBLISH_FRANCHISE_DAILY" == "1" ]]; then
    verify_remote_file "business-report-dashboard/index.html" "$STAGE_DIR/business-report-dashboard/dashboard/index.html"
    verify_remote_file "business-report-dashboard/data/latest.json" "$STAGE_DIR/business-report-dashboard/data/latest.json"
  fi
  verify_remote_file "franchise-contract-generator/index.html" "$STAGE_DIR/franchise-contract-generator/index.html"
  verify_remote_file "franchise-contract-generator/app.js" "$STAGE_DIR/franchise-contract-generator/app.js"
  verify_remote_file "floor-plan-designer/index.html" "$STAGE_DIR/floor-plan-designer/index.html"
  verify_remote_file "floor-plan-designer/styles.css" "$STAGE_DIR/floor-plan-designer/styles.css"
  verify_remote_file "floor-plan-designer/app.js" "$STAGE_DIR/floor-plan-designer/app.js"
fi

# Preserve separately published runtime images/data when refreshing UI.
ssh "${SSH_OPTS[@]}" "$SERVER" "mkdir -p '$REMOTE_DIR/customer-inspection'"
rsync -az --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r --exclude=data --exclude=images \
  -e "ssh ${SSH_OPTS[*]}" "$ROOT/customer-inspection/" "$SERVER:$REMOTE_DIR/customer-inspection/"
echo "运营总看板已发布：$PUBLIC_URL"
