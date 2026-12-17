#!/bin/zsh
# 推广预算补跑（值守专用入口）：只补本时段汇总里“失败”的门店，按原预览的目标值重新提交并读回。
# 用法：scripts/rerun_failed_budget.zsh --period 晚餐 [--platform eleme|meituan|all] [--dry-run]
# 安全边界写在脚本里，不靠提示词：
#   - 只补今天该时段结果里 failed 的门店；按配置跳过的门店（skipped）不补。
#   - 预算是“设置为某个金额”（不是累加），重复提交同一目标值不会多花钱；提交后逐店读回。
#   - 时间窗口：午餐 10:50–12:30（10:50 前由上午运营自己续跑），晚餐 16:20–19:30。
#   - 每个平台每个时段每天最多补跑 1 次；正在跑正式预算时拒绝。
set -uo pipefail
ORIG_ARGS=("$@")
SELF="${0:A}"

ROOT="${OPERATION_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$ROOT"
PERIOD=""; PLATFORM="all"; DRY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --period) PERIOD="$2"; shift 2 ;;
    --platform) PLATFORM="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    *) echo "未知参数：$1"; exit 64 ;;
  esac
done
[[ "$PERIOD" == 午餐 || "$PERIOD" == 晚餐 ]] || { echo "需要 --period 午餐|晚餐"; exit 64; }
[[ "$PLATFORM" == all || "$PLATFORM" == eleme || "$PLATFORM" == meituan ]] || { echo "--platform 只能是 eleme/meituan/all"; exit 64; }

PYTHON="/Users/summer/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
[[ -x "$PYTHON" ]] || PYTHON=python3
REPORT_PYTHON="$ROOT/business-report-dashboard/.venv/bin/python"
[[ -x "$REPORT_PYTHON" ]] || REPORT_PYTHON="$PYTHON"
TODAY="$(date +%F)"
NOW_MIN=$(( 10#$(date +%H) * 60 + 10#$(date +%M) ))
if [[ "$PERIOD" == 午餐 ]]; then TIME_POINT="10:30"; START=$((10*60+50)); END=$((12*60+30)); else TIME_POINT="16:00"; START=$((16*60+20)); END=$((19*60+30)); fi
LOG_DIR="$ROOT/outputs/promo_budget_rerun"; mkdir -p "$LOG_DIR"
STATE="$LOG_DIR/$TODAY.json"
RUN_LOG="$LOG_DIR/${TODAY}_${PERIOD}_$(date +%H%M%S).log"
if [[ -z "${_RERUN_BUDGET_LOGGED:-}" ]]; then
  # 自己再跑一遍并把输出同时写日志；保证拒绝原因在退出前完整打印出来。
  _RERUN_BUDGET_LOGGED=1 /bin/zsh "$SELF" "${ORIG_ARGS[@]}" 2>&1 | tee -a "$RUN_LOG"
  exit "${pipestatus[1]}"
fi

refuse() { echo "不补跑：$1"; exit "${2:-65}"; }
(( DRY == 1 || (NOW_MIN >= START && NOW_MIN <= END) )) || refuse "现在不在${PERIOD}补跑窗口内（$(printf '%02d:%02d-%02d:%02d' $((START/60)) $((START%60)) $((END/60)) $((END%60)))）。"
if /usr/bin/pgrep -f "run_current_budget.zsh|run_morning_ops.py" >/dev/null; then
  refuse "正式预算或上午运营正在运行，等它结束。" 75
fi

RESULT="$ROOT/outputs/promo_budget_result/latest_${PERIOD}.json"
[[ -r "$RESULT" ]] || refuse "没有找到${PERIOD}预算结果。"
# 输出：since_epoch、各平台失败门店（逗号分隔）；结果不是今天的就拒绝。
PLAN="$("$PYTHON" - "$RESULT" "$TODAY" "$STATE" "$PERIOD" "$PLATFORM" <<'PY'
import json, sys
result, today, state_path, period, platform = sys.argv[1:]
d = json.load(open(result, encoding="utf-8"))
if not str(d.get("generated_at", "")).startswith(today):
    print("ERR 预算结果不是今天的"); raise SystemExit
try:
    done = json.load(open(state_path, encoding="utf-8"))
except Exception:
    done = {}
print(f"SINCE {d.get('since_epoch') or 0}")
for key in ("eleme", "meituan"):
    if platform not in ("all", key):
        continue
    failed = [s for s in (d.get("platforms", {}).get(key, {}).get("failed_stores") or []) if s]
    if key == "eleme":
        pending = {item["store"] for item in d["platforms"][key].get("failure_details", [])
                   if item.get("failure_type") == "budget_unverified"}
        if pending:
            print("待核实预算，不自动补跑：" + "、".join(sorted(pending)), file=sys.stderr)
        failed = [name for name in failed if name not in pending]
    if failed and done.get(f"{period}|{key}"):
        print(f"DONE {key}")
    elif failed:
        print(f"FAIL {key} {','.join(failed)}")
PY
)"
[[ "$PLAN" != ERR* ]] || refuse "${PLAN#ERR }"
SINCE="$(echo "$PLAN" | awk '/^SINCE/{print $2}')"
echo "$PLAN" | grep '^DONE' | while read -r _ key; do echo "${key} 今天${PERIOD}已补跑过一次，不再重复。"; done
TARGETS=("${(@f)$(echo "$PLAN" | grep '^FAIL' || true)}")
[[ -n "${TARGETS[1]:-}" ]] || { echo "${PERIOD}预算没有需要补跑的失败门店。"; exit 0; }

mark_done() {
  "$PYTHON" - "$STATE" "$PERIOD|$1" <<'PY'
import json, sys, time
path, key = sys.argv[1:]
try: d = json.load(open(path, encoding="utf-8"))
except Exception: d = {}
d[key] = time.strftime("%H:%M:%S")
json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False)
PY
}

export MEITUAN_ACCOUNT_PRIORITY=budget
for line in "${TARGETS[@]}"; do
  key="$(echo "$line" | awk '{print $2}')"; stores="$(echo "$line" | cut -d' ' -f3-)"
  echo "== 补跑 ${PERIOD} ${key}：${stores} =="
  if (( DRY == 1 )); then echo "（预演，不提交）"; continue; fi
  mark_done "$key"   # 先占位：即使中途失败也不会在同一天被反复补跑
  if [[ "$key" == eleme ]]; then
    "$REPORT_PYTHON" scripts/eleme_nationwide_guard.py --caller "${PERIOD}预算补跑" || echo "全国范围前置检查未通过，交给预算校准步骤再确认。"
    # run_eleme_automation 内部会强制“单店→全国”校准并核对 16 家门店，未通过则不提交。
    /bin/zsh scripts/run_eleme_automation.zsh --time "$TIME_POINT" --mode commit --stores "$stores" || echo "淘宝闪购补跑有失败门店，见汇总。"
  else
    PRE="$LOG_DIR/meituan_preflight_${PERIOD}_$(date +%H%M%S).json"
    "$REPORT_PYTHON" store-inspection/meituan_budget_cdp.py --period "$PERIOD" --mode preview --stores "$stores" \
      --preflight --preflight-result-output "$PRE" || true
    passed="$("$PYTHON" -c 'import json,sys;print(",".join(json.load(open(sys.argv[1])).get("successfulKeywords",[])))' "$PRE" 2>/dev/null || true)"
    if [[ -n "$passed" ]]; then
      "$REPORT_PYTHON" store-inspection/meituan_budget_cdp.py --period "$PERIOD" --mode commit --stores "$passed" || echo "美团补跑有失败门店，见汇总。"
    else
      echo "美团补跑门店没有通过提交前预检，未提交。"
    fi
  fi
done

(( DRY == 1 )) && exit 0
# 重新汇总本时段（包含原始运行和本次补跑），写入任务账本并按规则通知。
rc=0
"$PYTHON" scripts/build_promo_budget_result.py --period "$PERIOD" --since-epoch "$SINCE" --record --log-path "$RUN_LOG" \
  --print-message --check-success || rc=$?
"$PYTHON" scripts/build_workbench_data.py >/dev/null 2>&1 || true
OPERATION_CLOUD_DEPLOY_MODE=data-only /bin/zsh scripts/deploy_workbench_to_cloud.zsh >/dev/null 2>&1 || true
"$PYTHON" scripts/agent_task_notifier.py || true
exit "$rc"
