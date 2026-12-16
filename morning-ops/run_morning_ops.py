from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
LOG_DIR = ROOT / "logs"
LOCK_FILE = WORKSPACE / "outputs" / "locks" / "morning-ops.lock"
DAILY_RUNNER = WORKSPACE / "business-report-dashboard" / "run_daily_publish.command"
REPORT_DIR = WORKSPACE / "business-report-dashboard"
REPORT_AUTOMATION = REPORT_DIR / "chrome_cdp_reports.py"
REPORT_PROCESSOR = REPORT_DIR / "process_reports.py"
DIRECT_MEITUAN_DAILY_RUNNER = WORKSPACE / "scripts" / "download_direct_meituan_daily.py"
DIRECT_MEITUAN_REVIEW_RUNNER = WORKSPACE / "scripts" / "download_direct_meituan_reviews.py"
BALANCE_RUNNER = WORKSPACE / "store-inspection" / "run_all_balances.py"
EVIDENCE_MANIFEST_RUNNER = WORKSPACE / "scripts" / "build_store_inspection_evidence_manifest.py"
EVIDENCE_UPLOAD_RUNNER = WORKSPACE / "scripts" / "upload_store_inspection_evidence.zsh"
DAILY_FOCUS_STATUS_RUNNER = WORKSPACE / "scripts" / "build_daily_focus_status.py"
REVIEW_ACTION_STATUS_RUNNER = WORKSPACE / "scripts" / "build_review_action_status.py"
PROMO_BALANCE_STATUS_RUNNER = WORKSPACE / "scripts" / "build_promo_balance_status.py"
MORNING_BALANCE_PREPARE_RUNNER = WORKSPACE / "scripts" / "prepare_morning_balances.py"
PROMO_BALANCE_NOTIFY_RUNNER = WORKSPACE / "scripts" / "agent_task_notifier.py"
LOGIN_PREFLIGHT_RUNNER = WORKSPACE / "scripts" / "check_platform_login_preflight.py"
ELEME_BUDGET_RUNNER = WORKSPACE / "scripts" / "run_eleme_automation.zsh"
PROMO_PREVIEW_RUNNER = WORKSPACE / "scripts" / "build_promo_budget_preview.mjs"
PROMO_BUDGET_SYNC_RUNNER = WORKSPACE / "scripts" / "sync_promo_budget_overrides.py"
WORKBENCH_DATA_RUNNER = WORKSPACE / "scripts" / "build_workbench_data.py"
MORNING_COLLECTION_STATUS_RUNNER = WORKSPACE / "scripts" / "build_morning_collection_status.py"
TASK_HEALTH_RUNNER = WORKSPACE / "scripts" / "build_task_health.py"
MEITUAN_BUDGET_RUNNER = WORKSPACE / "store-inspection" / "meituan_budget_automation.py"
MEITUAN_BUDGET_CDP_RUNNER = WORKSPACE / "store-inspection" / "meituan_budget_cdp.py"
CHROME_CLEANUP_RUNNER = WORKSPACE / "scripts" / "cleanup_chrome_tabs.py"
_LAUNCHD_DEPLOY_RUNNER = Path.home() / "Library" / "Scripts" / "xiong-operation" / "deploy_workbench_to_cloud.zsh"
WORKBENCH_DEPLOY_RUNNER = Path(
    os.environ.get("WORKBENCH_DEPLOY_RUNNER")
    or (str(_LAUNCHD_DEPLOY_RUNNER) if _LAUNCHD_DEPLOY_RUNNER.exists() else str(WORKSPACE / "scripts" / "deploy_workbench_to_cloud.zsh"))
)
NOTIFY_RUNNER = WORKSPACE / "scripts" / "ops_notify.py"
TASK_RUN_RECORDER = WORKSPACE / "scripts" / "record_task_run.py"
RESUME_FLAG = WORKSPACE / "outputs" / "manual_resume" / "continue.flag"
NODE = Path("/Users/summer/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node")
REPORT_VENV_PYTHON = REPORT_DIR / ".venv" / "bin" / "python"
REPORT_PYTHON = REPORT_VENV_PYTHON if REPORT_VENV_PYTHON.exists() else Path("/usr/bin/python3")
TASK_ID = "ops.morning_collection"
sys.path.insert(0, str(WORKSPACE / "scripts"))
from morning_recovery_state import RecoveryState
RECOVERY = None
DEFAULT_MEITUAN_BUDGET_TIMEOUT_SECONDS = 1800
# Shared Meituan accounts are serialized with Longxia's balance rounds; step
# limits must exceed MEITUAN_ACCOUNT_WAIT_SECONDS set by the morning wrapper.
LOGIN_PREFLIGHT_TIMEOUT_SECONDS = int(os.environ.get("MORNING_LOGIN_PREFLIGHT_TIMEOUT_SECONDS", "600"))
DIRECT_MEITUAN_DAILY_TIMEOUT_SECONDS = int(os.environ.get("MORNING_DIRECT_MEITUAN_DAILY_TIMEOUT_SECONDS", "1200"))


BUDGET_PERIODS = {
    "午餐": {"time": "10:30", "label": "午餐"},
    "晚餐": {"time": "17:30", "label": "晚餐"},
}

AUTH_BLOCK_PATTERNS = [
    "验证码",
    "安全验证",
    "风控",
    "未登录",
    "登录页",
    "请确认日常 Chrome 已登录",
    "请先在本地 Chrome 打开",
    "没有进入美团",
    "没有找到“立即充值”",
    "UNAUTHORIZED",
    "Permission denied",
]


@dataclass
class StepResult:
    name: str
    returncode: int
    output: str
    log_path: Path


@contextlib.contextmanager
def morning_ops_lock(source: str):
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{datetime.now().strftime('%Y-%m-%d')}.log"
    with LOCK_FILE.open("a+", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            holder = lock.read().strip() or "已有上午运营任务正在运行。"
            message = f"已有上午运营任务正在运行，本次不重复启动。当前锁信息：{holder}"
            print(message, file=sys.stderr, flush=True)
            with log_path.open("a", encoding="utf-8") as log:
                log.write(f"\n[{datetime.now().strftime('%F %T')}] {message}\n")
            raise SystemExit(75)
        lock.seek(0)
        lock.truncate()
        lock.write(
            "\n".join(
                [
                    f"pid={os.getpid()}",
                    f"source={source}",
                    f"started_at={datetime.now().strftime('%F %T')}",
                    f"workspace={WORKSPACE}",
                ]
            )
        )
        lock.flush()
        try:
            yield
        finally:
            lock.seek(0)
            lock.truncate()
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def resolve_budget_period(value: str = "auto") -> str:
    if value in BUDGET_PERIODS:
        return value
    now = datetime.now().time()
    return "午餐" if now.hour < 15 else "晚餐"


def notify(text: str) -> None:
    try:
        subprocess.run([sys.executable, str(NOTIFY_RUNNER), text], cwd=WORKSPACE, timeout=12)
    except Exception:
        pass


def record_task_run(
    status: str,
    message: str,
    step: str,
    log_path: Path,
    *,
    returncode: int | None = None,
    failure_type: str = "",
    **extra: str,
) -> None:
    args = [
        sys.executable,
        str(TASK_RUN_RECORDER),
        TASK_ID,
        status,
        "--message",
        message,
        "--step",
        step,
        "--log-path",
        str(log_path),
    ]
    if returncode is not None:
        args.extend(["--returncode", str(returncode)])
    if failure_type:
        args.extend(["--failure-type", failure_type])
    for key, value in extra.items():
        args.extend(["--extra", f"{key}={value}"])
    try:
        subprocess.run(args, cwd=WORKSPACE, timeout=10)
    except Exception as exc:
        print(f"记录上午运营任务状态失败：{exc}", file=sys.stderr, flush=True)


def looks_like_auth_block(text: str) -> bool:
    return any(pattern in text for pattern in AUTH_BLOCK_PATTERNS)


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        print(f"环境变量 {name}={raw!r} 不是整数，使用默认值 {default}。", file=sys.stderr, flush=True)
        return default
    if value <= 0:
        print(f"环境变量 {name}={raw!r} 必须大于 0，使用默认值 {default}。", file=sys.stderr, flush=True)
        return default
    return value


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def is_production_environment() -> bool:
    env = os.environ.get("AI_BUSINESS_CENTER_ENV", "").strip().lower()
    hostname = os.uname().nodename.lower()
    return env == "production" or "mini" in hostname


def wait_for_manual_resume(reason: str, *, timeout_minutes: int = 60) -> bool:
    RESUME_FLAG.parent.mkdir(parents=True, exist_ok=True)
    pause_started = time.time()
    message = "\n".join(
        [
            "【上午运营自动化暂停】",
            reason,
            "请在 Mac mini 的 Chrome 里完成登录/验证码/安全验证。",
            "处理完成后，双击：morning-ops/我已处理验证码继续.command",
            f"最多等待 {timeout_minutes} 分钟。",
        ]
    )
    print(message, flush=True)
    notify(message)
    deadline = pause_started + timeout_minutes * 60
    while time.time() < deadline:
        if RESUME_FLAG.exists() and RESUME_FLAG.stat().st_mtime >= pause_started:
            resumed = "已收到人工继续信号，自动化继续执行。"
            print(resumed, flush=True)
            notify(f"【上午运营自动化继续】{resumed}")
            return True
        time.sleep(10)
    timeout_message = "等待人工接管超时，上午运营自动化停止。"
    print(timeout_message, file=sys.stderr, flush=True)
    notify(f"【上午运营自动化停止】{timeout_message}")
    return False


def run_step(name: str, args: list[str], *, required: bool = True, timeout_seconds: int | None = None) -> StepResult:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{datetime.now().strftime('%Y-%m-%d')}.log"
    if RECOVERY and RECOVERY.completed(name):
        message = f"{name}本日已验证成功，保留结果，仅补跑失败步骤。"
        print(message, flush=True)
        record_task_run("success", message, name, log_path, returncode=0)
        return StepResult(name, 0, message, log_path)
    print(f"\n== {name} ==", flush=True)
    record_task_run("running", f"{name}开始。", name, log_path)
    output = ""
    returncode = 0
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n[{datetime.now().strftime('%F %T')}] {name}\n")
        try:
            result = subprocess.run(
                args,
                cwd=WORKSPACE,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout_seconds,
            )
            output = result.stdout or ""
            returncode = result.returncode
            log.write(output)
        except subprocess.TimeoutExpired as exc:
            partial = exc.stdout or ""
            output = (
                f"{partial}\n"
                f"{name}超时：超过 {timeout_seconds} 秒，已停止本步骤。\n"
            )
            log.write(output)
            returncode = 124
    if RECOVERY:
        RECOVERY.record(name, returncode == 0)
    if returncode == 0:
        print(f"{name}完成。", flush=True)
        record_task_run("success", f"{name}完成。", name, log_path, returncode=0)
        return StepResult(name, returncode, output, log_path)
    message = f"{name}失败，详情见 {log_path}"
    failure_type = "auth_block" if looks_like_auth_block(output) else ""
    record_task_run("failed", message, name, log_path, returncode=returncode, failure_type=failure_type)
    if required:
        raise RuntimeError(message)
    print(message, file=sys.stderr, flush=True)
    return StepResult(name, returncode, output, log_path)


def ensure_eleme_nationwide(python: str, caller: str) -> bool:
    """淘宝闪购采集前把门店切换器切到“全国”（全国首屏白屏属正常）。失败只记日志，不中断上午运营。"""
    log_path = LOG_DIR / f"{datetime.now().strftime('%Y-%m-%d')}.log"
    try:
        result = subprocess.run(
            [python, str(WORKSPACE / "scripts" / "eleme_nationwide_guard.py"), "--caller", caller],
            cwd=WORKSPACE, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180,
        )
        output, ok = result.stdout or "", result.returncode == 0
    except Exception as exc:
        output, ok = str(exc), False
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n[{datetime.now().strftime('%F %T')}] 淘宝闪购切换全国门店\n{output}\n")
    print("淘宝闪购：已切到全国门店范围。" if ok else "淘宝闪购：未能确认全国范围，后续步骤会各自再校验。", flush=True)
    return ok


def run_step_with_pause(name: str, args: list[str], *, required: bool = True, timeout_seconds: int | None = None) -> StepResult:
    result = run_step(name, args, required=required, timeout_seconds=timeout_seconds)
    if result.returncode != 0 and looks_like_auth_block(result.output):
        reason = f"{name}遇到登录/验证码/安全验证问题，已跳过。日志：{result.log_path}"
        print(reason, file=sys.stderr, flush=True)
        notify(f"【上午运营自动化跳过】{reason}")
    return result


def add_failure(failures: list[dict[str, object]], label: str, result: StepResult) -> None:
    output_tail = (result.output or "").strip()[-1600:]
    failure_type = "auth_block" if looks_like_auth_block(result.output) else ""
    failures.append(
        {
            "name": label,
            "step": result.name,
            "returncode": result.returncode,
            "failure_type": failure_type,
            "message": f"{result.name}失败，退出码 {result.returncode}。",
            "output_tail": output_tail,
            "log_path": str(result.log_path),
        }
    )


def failure_names(failures: list[dict[str, object]]) -> list[str]:
    return [str(item.get("name") or item.get("step") or "未知失败项") for item in failures]


def ensure_backend_chrome(report_python: str) -> None:
    run_step(
        "启动/检查后台 Chrome",
        [report_python, str(REPORT_AUTOMATION), "start-chrome"],
        required=False,
        timeout_seconds=120,
    )


def cleanup_chrome_sessions(label: str) -> None:
    if not CHROME_CLEANUP_RUNNER.exists():
        return
    try:
        result = subprocess.run(
            [sys.executable, str(CHROME_CLEANUP_RUNNER)],
            cwd=WORKSPACE,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=90,
        )
        output = (result.stdout or "").strip()
        print(f"{label}：{output or '完成'}", flush=True)
    except Exception as exc:
        print(f"{label}失败，已跳过：{exc}", file=sys.stderr, flush=True)


def refresh_final_status() -> None:
    for label, runner in (
        ("上午采集状态刷新", MORNING_COLLECTION_STATUS_RUNNER),
        ("任务健康状态刷新", TASK_HEALTH_RUNNER),
        ("运营总看板数据刷新", WORKBENCH_DATA_RUNNER),
    ):
        if not runner.exists():
            continue
        try:
            result = subprocess.run(
                [sys.executable, str(runner)],
                cwd=WORKSPACE,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=180,
            )
            output = (result.stdout or "").strip()
            if result.returncode == 0:
                print(f"{label}：{output or '完成'}", flush=True)
            else:
                print(f"{label}失败，已跳过：{output or result.returncode}", file=sys.stderr, flush=True)
        except Exception as exc:
            print(f"{label}失败，已跳过：{exc}", file=sys.stderr, flush=True)


def publish_budget_result(period: str, since_epoch: float, log_path: Path) -> bool:
    """Record business results independently from the collection task."""
    try:
        result = subprocess.run([
            sys.executable, str(WORKSPACE / "scripts" / "build_promo_budget_result.py"),
            "--period", period, "--since-epoch", str(since_epoch),
            "--record", "--log-path", str(log_path),
        ], cwd=WORKSPACE, timeout=60)
        if result.returncode:
            print("预算结果汇总写入失败，将在收尾重试。", file=sys.stderr, flush=True)
        return result.returncode == 0
    except Exception as exc:
        print(f"预算结果汇总失败：{exc}", file=sys.stderr, flush=True)
        return False


def publish_final_status(mode: str, log_path: Path) -> bool:
    if mode != "commit" or not is_production_environment():
        return True
    try:
        result = subprocess.run(
            ["/bin/zsh", str(WORKBENCH_DEPLOY_RUNNER)], cwd=WORKSPACE,
            env={**os.environ, "OPERATION_CLOUD_DEPLOY_MODE": "data-only"},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300,
        )
        with log_path.open("a", encoding="utf-8") as log:
            log.write("\n最终状态发布：\n" + (result.stdout or ""))
        if result.returncode == 0:
            return True
    except Exception as exc:
        print(f"最终状态发布未完成：{type(exc).__name__}", file=sys.stderr)
    record_task_run("failed", "采集已结束，但最终状态云端同步失败，等待自动续跑。", "最终状态发布", log_path, returncode=1)
    refresh_final_status()
    return False


def flush_result_notifications(*task_ids: str) -> None:
    """Deliver now; persisted signatures retain failed sends for scheduled retry."""
    try:
        result = subprocess.run(
            [sys.executable, str(PROMO_BALANCE_NOTIFY_RUNNER),
             *[part for task_id in task_ids for part in ("--task-id", task_id)]],
            cwd=WORKSPACE, timeout=90,
        )
        if result.returncode:
            print("结果通知发送器异常，保留账本供定时重试。", file=sys.stderr, flush=True)
    except Exception as exc:
        print(f"结果通知未完成，保留待发送记录：{exc}", file=sys.stderr, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="运营一键采集")
    parser.add_argument(
        "--budget-period",
        choices=["auto", "午餐", "晚餐"],
        default="auto",
        help="预算时段：auto 按当前时间判断，15:00 前午餐，15:00 后晚餐。",
    )
    parser.add_argument(
        "--mode",
        choices=["commit", "preview"],
        default="commit",
        help="commit 正式执行预算和云端发布；preview 只做安全预演，不保存预算、不上传云端。",
    )
    parser.add_argument(
        "--source",
        default=os.environ.get("MORNING_OPS_SOURCE", "scheduled"),
        help="运行来源标记，用于区分 launchd 定时、手动入口或排障补跑。",
    )
    parser.add_argument("--resume", action="store_true", help="仅续跑当天同模式和时段的失败步骤")
    args = parser.parse_args()
    global RECOVERY
    with morning_ops_lock(args.source):
        run_started_epoch = time.time()
        budget_result_recorded = False
        log_path = LOG_DIR / f"{datetime.now().strftime('%Y-%m-%d')}.log"
        budget_period = resolve_budget_period(args.budget_period)
        budget_time = BUDGET_PERIODS[budget_period]["time"]
        RECOVERY = RecoveryState(
            WORKSPACE / "outputs/morning_recovery" / f"{args.mode}-{budget_period}.json",
            day=datetime.now().strftime("%F"), period=budget_period, mode=args.mode,
            started=run_started_epoch, resume=args.resume,
        )
        run_started_epoch = RECOVERY.data["started"]
        skip_eleme_budget = env_flag("MORNING_SKIP_ELEME_BUDGET")
        record_task_run(
            "running",
            "上午运营一键采集开始。",
            "初始化",
            log_path,
            mode=args.mode,
            source=args.source,
            budget_period=budget_period,
            skip_eleme_budget=str(skip_eleme_budget).lower(),
        )
        print(f"运营一键采集开始：日报 + 双平台余额巡检 + {budget_period}推广预算（{args.mode}，来源：{args.source}）。", flush=True)
        record_task_run("success", "运行参数和当天恢复检查点已就绪。", "初始化", log_path, returncode=0)
        cleanup_chrome_sessions("任务开始前 Chrome 会话清理")
        failures: list[dict[str, object]] = []
        try:
            report_python = str(REPORT_PYTHON if REPORT_PYTHON.exists() else Path(sys.executable))
            if args.mode == "preview":
                print("预览模式：跳过平台评价下载、日报后台采集、余额巡检，不打开外卖后台页面。", flush=True)
                result = run_step("本地门店日报生成", [report_python, str(REPORT_PROCESSOR)], required=False)
                if result.returncode != 0:
                    add_failure(failures, "本地门店日报", result)
            else:
                result = run_step("启动上午余额预读", [sys.executable, str(MORNING_BALANCE_PREPARE_RUNNER), "--start-only"], required=False, timeout_seconds=30)
                if result.returncode != 0:
                    add_failure(failures, "启动上午余额预读", result)
                budget_preflight_args = [sys.executable, str(LOGIN_PREFLIGHT_RUNNER), "--scope", "budget", "--notify"]
                if skip_eleme_budget:
                    budget_preflight_args.extend(["--platform", "meituan"])
                preflight = run_step(
                    "总部平台登录态预检",
                    budget_preflight_args,
                    required=False,
                    timeout_seconds=LOGIN_PREFLIGHT_TIMEOUT_SECONDS,
                )
                if preflight.returncode != 0:
                    add_failure(failures, "总部平台登录态预检", preflight)
                    print("总部平台预检异常：各采集器和预算提交前分别校验；正常平台和独立账号继续。", flush=True)
                direct_preflight = run_step(
                    "直营美团逐账号登录态预检",
                    [
                        sys.executable,
                        str(LOGIN_PREFLIGHT_RUNNER),
                        "--scope",
                        "morning",
                        "--continue-on-direct-failure",
                        "--notify",
                    ],
                    required=False,
                    timeout_seconds=LOGIN_PREFLIGHT_TIMEOUT_SECONDS,
                )
                if direct_preflight.returncode != 0:
                    add_failure(failures, "直营美团逐账号登录态", direct_preflight)
                    print(
                        "直营美团存在单账号登录异常：已记录并继续总部平台、其它直营账号及推广预算任务。",
                        file=sys.stderr,
                        flush=True,
                    )
                ensure_backend_chrome(report_python)
                # 淘宝闪购各项采集前先把门店切换器切到“全国”；全国首屏白屏属正常，不算失败。
                # 只做前置，不计入失败项、不进续跑检查点（每次续跑都重新切一次）；后续各步骤仍各自校验范围。
                ensure_eleme_nationwide(report_python, "上午运营")
                result = run_step("上午美团余额预读", [sys.executable, str(MORNING_BALANCE_PREPARE_RUNNER), "--morning"], required=False, timeout_seconds=630)
                if result.returncode != 0:
                    add_failure(failures, "上午美团余额预读", result)
                balance_result = run_step_with_pause("推广余额总巡检", [sys.executable, str(BALANCE_RUNNER), "--morning"], required=False, timeout_seconds=420)
                if balance_result.returncode != 0:
                    add_failure(failures, "推广余额总巡检", balance_result)
                    if args.source == "scheduled":
                        print("推广余额总巡检失败，定时任务已跳过该项并继续后续业务。", file=sys.stderr, flush=True)
                result = run_step("巡检证据清单生成", [sys.executable, str(EVIDENCE_MANIFEST_RUNNER), "--days", "7"], required=False, timeout_seconds=120)
                if result.returncode != 0:
                    add_failure(failures, "巡检证据清单生成", result)
                result = run_step("推广余额状态更新", [sys.executable, str(PROMO_BALANCE_STATUS_RUNNER)], required=False, timeout_seconds=120)
                if result.returncode != 0:
                    add_failure(failures, "推广余额状态", result)
                # Deliver fresh balance alerts before any budget submission can delay them.
                result = run_step("上午推广低余额通知", [sys.executable, str(PROMO_BALANCE_NOTIFY_RUNNER), "--promo-balance-period", "上午"], required=False, timeout_seconds=60)
                if result.returncode != 0:
                    add_failure(failures, "上午推广低余额通知", result)
                if is_production_environment():
                    result = run_step("巡检证据上传云端", ["/bin/zsh", str(EVIDENCE_UPLOAD_RUNNER), "--days", "7"], required=False, timeout_seconds=240)
                    if result.returncode != 0:
                        add_failure(failures, "巡检证据上传云端", result)
                else:
                    print("开发环境：跳过巡检证据云端上传，仅保留本地证据清单。", flush=True)
                result = run_step("双平台评价页及门店评分采集", [report_python, str(WORKSPACE / "scripts" / "collect_review_pages.py"), *(["--retry-failed"] if args.resume else [])], required=False, timeout_seconds=900)
                if result.returncode != 0:
                    add_failure(failures, "评价页及门店评分采集", result)
                result = run_step("直营双平台客服消息采集", [report_python, str(WORKSPACE / "scripts" / "collect_customer_messages.py"), *(["--retry-failed"] if args.resume else [])], required=False, timeout_seconds=1500)
                if result.returncode != 0:
                    add_failure(failures, "直营双平台客服消息采集", result)
                result = run_step("评价看板生成", [report_python, str(REPORT_AUTOMATION), "process-downloaded-reviews"], required=False, timeout_seconds=180)
                if result.returncode != 0:
                    add_failure(failures, "评价看板生成", result)
                result = run_step_with_pause("直营美团日报下载", [report_python, str(DIRECT_MEITUAN_DAILY_RUNNER), "--all", "--submit"], required=False, timeout_seconds=DIRECT_MEITUAN_DAILY_TIMEOUT_SECONDS)
                if result.returncode != 0:
                    add_failure(failures, "直营美团日报", result)
                ensure_backend_chrome(report_python)
                result = run_step_with_pause("门店日报采集并发布", ["/bin/zsh", str(DAILY_RUNNER)], required=False, timeout_seconds=720)
                if result.returncode != 0:
                    add_failure(failures, "门店日报", result)
                result = run_step("直营店日报生成", [report_python, str(REPORT_DIR / "process_direct_reports.py"), "--require-date", (datetime.now() - timedelta(days=1)).date().isoformat()], required=False, timeout_seconds=600)
                if result.returncode != 0:
                    add_failure(failures, "直营店日报生成", result)
                result = run_step("日报重点状态更新", [sys.executable, str(DAILY_FOCUS_STATUS_RUNNER)], required=False, timeout_seconds=120)
                if result.returncode != 0:
                    add_failure(failures, "日报重点状态", result)
                result = run_step("评价待办状态更新", [sys.executable, str(REVIEW_ACTION_STATUS_RUNNER)], required=False, timeout_seconds=120)
                if result.returncode != 0:
                    add_failure(failures, "评价待办状态", result)
            result = run_step("同步云端预算配置", [sys.executable, str(PROMO_BUDGET_SYNC_RUNNER)], required=False)
            budget_inputs_ready = result.returncode == 0
            if result.returncode != 0:
                add_failure(failures, "预算配置同步", result)
            node = str(NODE if NODE.exists() else "node")
            result = run_step("推广预算初始化预览", [node, str(PROMO_PREVIEW_RUNNER)], required=False)
            budget_inputs_ready = budget_inputs_ready and result.returncode == 0
            if result.returncode != 0:
                add_failure(failures, "推广预算预览", result)
            if args.mode == "preview":
                print("预览模式：跳过双平台预算页面检查和保存。", flush=True)
            elif not budget_inputs_ready:
                print("预算配置同步或预览失败：已跳过双平台预算提交，继续采集与看板收尾。", flush=True)
                for platform in ['饿了么', '美团']:
                    record_task_run('skipped', '预算配置同步或预览失败，未执行预算提交。', f'{platform}{budget_period}预算真实提交', log_path)
            else:
                eleme_ready = skip_eleme_budget or (RECOVERY and RECOVERY.completed(f"饿了么{budget_period}预算真实提交")) or run_step(
                    "饿了么预算提交前登录态复核",
                    [report_python, str(LOGIN_PREFLIGHT_RUNNER), "--scope", "budget", "--platform", "eleme"],
                    required=False, timeout_seconds=180,
                ).returncode == 0
                if not eleme_ready:
                    blocked = StepResult("饿了么预算提交前登录态复核", 66, "平台未通过登录态复核，未提交", log_path)
                    add_failure(failures, blocked.name, blocked)
                    record_task_run('failed', blocked.output, f'饿了么{budget_period}预算真实提交', log_path, returncode=66)
                elif skip_eleme_budget:
                    record_task_run('skipped', '按临时运营设置跳过淘宝闪购预算，未提交。', f'饿了么{budget_period}预算真实提交', log_path)
                    print(
                        f"按临时运营设置跳过饿了么{budget_period}预算；美团预算及其它采集、看板任务照常执行。",
                        flush=True,
                    )
                else:
                    result = run_step_with_pause(
                        f"饿了么{budget_period}预算真实提交",
                        ["/bin/zsh", str(ELEME_BUDGET_RUNNER), "--time", budget_time, "--mode", "commit", "--limit", "all"],
                        required=False,
                        timeout_seconds=int(os.environ.get("ELEME_BUDGET_TIMEOUT_SECONDS", "1800")),
                    )
                    if result.returncode != 0:
                        add_failure(failures, f"饿了么{budget_period}预算", result)
                meituan_budget_timeout = env_int(
                    "MEITUAN_BUDGET_TIMEOUT_SECONDS",
                    DEFAULT_MEITUAN_BUDGET_TIMEOUT_SECONDS,
                )
                meituan_ready = (RECOVERY and RECOVERY.completed(f"美团{budget_period}预算真实提交")) or run_step(
                    "美团预算提交前登录态复核",
                    [report_python, str(LOGIN_PREFLIGHT_RUNNER), "--scope", "budget", "--platform", "meituan"],
                    required=False, timeout_seconds=180,
                ).returncode == 0
                if not meituan_ready:
                    blocked = StepResult("美团预算提交前登录态复核", 66, "平台未通过登录态复核，未提交", log_path)
                    add_failure(failures, blocked.name, blocked)
                    record_task_run('failed', blocked.output, f'美团{budget_period}预算真实提交', log_path, returncode=66)
                else:
                    result = run_step_with_pause(
                        f"美团{budget_period}预算真实提交",
                        [
                            str(REPORT_PYTHON),
                            str(MEITUAN_BUDGET_CDP_RUNNER),
                            "--period",
                            budget_period,
                            "--mode",
                            "commit",
                            "--limit",
                            "all",
                        ],
                        required=False,
                        timeout_seconds=meituan_budget_timeout,
                    )
                    if result.returncode != 0:
                        add_failure(failures, f"美团{budget_period}预算", result)
                budget_result_recorded = publish_budget_result(budget_period, run_started_epoch, log_path)
                flush_result_notifications("growth.promo_budget")
            result = run_step("运营总看板数据更新", [sys.executable, str(WORKBENCH_DATA_RUNNER)], required=False)
            if result.returncode != 0:
                add_failure(failures, "运营总看板", result)
            if args.mode == "preview":
                print("预览模式：跳过运营总看板云端发布。", flush=True)
            else:
                result = run_step("运营总看板发布腾讯云", ["/bin/zsh", str(WORKBENCH_DEPLOY_RUNNER)], required=False)
                if result.returncode != 0:
                    add_failure(failures, "总看板云端发布", result)
            cleanup_chrome_sessions("任务结束后 Chrome 会话清理")
            if failures:
                names = failure_names(failures)
                failure_message = f"上午运营部分异常：仅以下项目失败：{'、'.join(names)}。其他已完成项目不受影响。"
                print(f"\n{failure_message}", file=sys.stderr, flush=True)
                record_task_run(
                    "failed",
                    failure_message,
                    "汇总",
                    log_path,
                    returncode=1,
                    mode=args.mode,
                    source=args.source,
                    budget_period=budget_period,
                    failures="、".join(names),
                    failure_details=json.dumps(failures, ensure_ascii=False),
                )
                refresh_final_status()
                publish_final_status(args.mode, log_path)
                return 1
            print("\n运营一键采集完成。", flush=True)
            record_task_run(
                "success",
                "上午运营一键采集完成。",
                "汇总",
                log_path,
                returncode=0,
                mode=args.mode,
                source=args.source,
                budget_period=budget_period,
            )
            refresh_final_status()
            return 0 if publish_final_status(args.mode, log_path) else 1
        except Exception as exc:
            cleanup_chrome_sessions("异常后 Chrome 会话清理")
            print(f"\n运营一键采集失败：{exc}", file=sys.stderr, flush=True)
            record_task_run(
                "failed",
                f"上午运营一键采集失败：{exc}",
                "异常",
                log_path,
                returncode=1,
                mode=args.mode,
                source=args.source,
                budget_period=budget_period,
            )
            refresh_final_status()
            return 1

        finally:
            if args.mode == "commit":
                if not budget_result_recorded:
                    publish_budget_result(budget_period, run_started_epoch, log_path)
                flush_result_notifications("growth.promo_budget", TASK_ID)


if __name__ == "__main__":
    raise SystemExit(main())
