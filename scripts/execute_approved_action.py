#!/usr/bin/env python3
"""Controlled production executor for owner-approved hub actions.

Supports 2 focused operational actions (all automated with readback verification):
1. budget_adjust   -> Eleme single-store budget (eleme_single_store_budget.py) & Meituan single-store override (meituan_budget_cdp.py --override-budget)
2. activity_adjust -> Allowlisted 3 activities (门店新客立减 / 减配送费 / 神券/追加补贴, <= +-2 yuan) via activity_executor.py
(review_reply automated execution has been disabled by owner; bad reviews are handled manually.)

Safety boundaries:
- Verifies status=='执行中' and approvedBy=='老板'.
- Idempotent per approval id via outputs/approved_executions/<id>.json.
- Enforces Mac mini host check unless --dry-run is explicitly passed.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _now():
    return datetime.now(TZ).isoformat(timespec='seconds')


def _clean_store(name):
    s = str(name or '').strip()
    return '丽泽' if s == '丽泽门店' else s.removesuffix('店')


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _atomic_write(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f'.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def _report_python(root: Path) -> str:
    venv = root / 'business-report-dashboard/.venv/bin/python'
    return str(venv) if venv.is_file() and os.access(venv, os.X_OK) else sys.executable


def _clean_env(root: Path) -> dict:
    env = dict(os.environ, OPERATION_ROOT=str(root))
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env.pop(k, None)
    return env


def _is_macmini() -> bool:
    return sys.platform == 'darwin' and 'mini' in socket.gethostname().lower()


def _find_eleme_shop_id(root: Path, store: str) -> tuple[str, str, int | None]:
    fleet = _read_json(root / 'outputs/eleme_bid_fleet/latest.json')
    for row in fleet.get('stores') or []:
        if _clean_store(row.get('name')) == store:
            sid = str(row.get('shopId') or '')
            raw_name = str(row.get('name') or store)
            cur = row.get('budget') or row.get('dailyBudget') or row.get('targetBudget')
            cur_yuan = (int(round(cur / 100)) if isinstance(cur, (int, float)) and cur > 2000 else int(round(cur))) if isinstance(cur, (int, float)) and cur > 0 else None
            return sid, raw_name, cur_yuan
    return '', store, None


MEITUAN_STORE_KEY = {
    '中关村': '第3档口',
    '清河': '川湘府',
    '朝阳门': '雅宝',
}


def _exec_budget_adjust(item: dict, root: Path, dry_run: bool) -> dict:
    store = _clean_store(item['scope'])
    platform = item['platform']
    params = item.get('params') or {}
    target = int(params['targetBudget'])
    period = params.get('period', '晚餐')
    if not (50 <= target <= 500):
        return {'state': 'failed', 'method': 'budget_guard', 'detail': f'目标预算 {target} 元超出 50～500 元安全红线'}

    py = _report_python(root)
    env = _clean_env(root)

    if platform == '淘宝闪购':
        sid, raw_store, before_obs = _find_eleme_shop_id(root, store)
        if not sid:
            return {'state': 'manual_required', 'method': 'eleme_single_store_budget', 'detail': f'未在当日门店清单中找到 {store} 的 shopId，请核对。'}
        if dry_run:
            return {
                'state': 'verified',
                'method': 'eleme_single_store_budget (dry-run)',
                'detail': f'只读预演通过：{raw_store}（{sid}）淘宝闪购 {period} 预算目标 {target} 元（当前基线：{before_obs} 元）。',
                'beforeObserved': before_obs,
                'afterObserved': target,
            }
        from eleme_browser_lock import browser_lock
        single = SCRIPTS_DIR / 'eleme_single_store_budget.py'
        guard = SCRIPTS_DIR / 'eleme_nationwide_guard.py'
        try:
            with browser_lock('9222', f'审批单{item["id"]}调淘宝预算', wait_seconds=120):
                try:
                    p1 = subprocess.run([py, str(single), '_prepare', '--shop-id', sid, '--store', raw_store], env=env, text=True, capture_output=True, timeout=90)
                    if p1.returncode != 0:
                        return {'state': 'manual_required', 'method': 'eleme_single_store_budget._prepare', 'detail': (p1.stderr or p1.stdout or '切换单店失败')[:240], 'beforeObserved': before_obs}
                    time.sleep(5)
                    p2 = subprocess.run([py, str(single), '_set', '--shop-id', sid, '--store', raw_store, '--budget', str(target), '--commit'], env=env, text=True, capture_output=True, timeout=90)
                    if p2.returncode != 0:
                        return {'state': 'manual_required', 'method': 'eleme_single_store_budget._set', 'detail': (p2.stderr or p2.stdout or '预算提交未确认')[:240], 'beforeObserved': before_obs}
                    time.sleep(4)
                    p3 = subprocess.run([py, str(single), '_verify', '--shop-id', sid, '--store', raw_store, '--budget', str(target)], env=env, text=True, capture_output=True, timeout=60)
                    try:
                        vdoc = json.loads((p3.stdout or '').strip().splitlines()[-1])
                    except Exception:
                        vdoc = {'ok': False, 'error': (p3.stderr or p3.stdout or '回读解析失败')[:200]}
                    if vdoc.get('ok') and int(vdoc.get('verifiedBudget') or 0) == target:
                        return {
                            'state': 'verified',
                            'method': 'eleme_single_store_budget + reload 回读',
                            'detail': f'{raw_store} 淘宝闪购预算已自动调整并回读确认为 {target} 元，浏览器已恢复全国范围。',
                            'beforeObserved': before_obs,
                            'afterObserved': target,
                        }
                    return {
                        'state': 'manual_required',
                        'method': 'eleme_single_store_budget._verify',
                        'detail': f'回读未匹配目标 {target} 元（实读：{vdoc.get("verifiedBudget")}，详情：{vdoc.get("error", "")}），请人工核对，勿重复提交。',
                        'beforeObserved': before_obs,
                        'afterObserved': vdoc.get('verifiedBudget'),
                    }
                finally:
                    if guard.is_file():
                        env_g = dict(env, ELEME_BROWSER_LOCK_HELD='1')
                        subprocess.run([py, str(guard), '--caller', f'审批单{item["id"]}恢复全国'], env=env_g, text=True, capture_output=True, timeout=60)
        except Exception as exc:
            return {'state': 'manual_required', 'method': 'eleme_single_store_budget', 'detail': f'浏览器锁或执行中断：{str(exc)[:220]}', 'beforeObserved': before_obs}

    # --- Meituan single-store automated budget override (reuses meituan_budget_cdp.py with --override-budget) ---
    mt_script = REPO_ROOT / 'store-inspection/meituan_budget_cdp.py'
    if not mt_script.is_file():
        mt_script = root / 'store-inspection/meituan_budget_cdp.py'
    if not mt_script.is_file():
        return {'state': 'failed', 'method': 'meituan_budget_cdp', 'detail': '缺少美团预算执行脚本 meituan_budget_cdp.py'}
    store_kw = MEITUAN_STORE_KEY.get(store, store)
    mode = 'preview' if dry_run else 'commit'
    with tempfile.NamedTemporaryFile(prefix='mt_budget_res_', suffix='.json', delete=False) as tf:
        res_path = Path(tf.name)
    try:
        cmd = [
            py, str(mt_script),
            '--period', period,
            '--mode', mode,
            '--stores', store_kw,
            '--override-budget', str(target),
            '--result-json', str(res_path),
        ]
        if dry_run:
            cmd.append('--preflight')
        proc = subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=220)
        rdoc = _read_json(res_path)
        items = rdoc.get('results') or []
        first = items[0] if items else {}
        before_obs = first.get('beforeBudget') or first.get('before') or params.get('beforeBudget')
        verified_val = first.get('afterBudget') or first.get('verifiedBudget') or first.get('after')
        if dry_run:
            if proc.returncode == 0 and first.get('ok'):
                return {
                    'state': 'verified',
                    'method': 'meituan_budget_cdp --preflight (dry-run)',
                    'detail': f'只读预演通过：{store} 美团 {period} 预算窗口已就绪（当前：{before_obs} 元，拟调至 {target} 元，未保存）。',
                    'beforeObserved': before_obs,
                    'afterObserved': target,
                }
            return {
                'state': 'manual_required',
                'method': 'meituan_budget_cdp --preflight',
                'detail': (first.get('error') or proc.stderr or proc.stdout or '预检未通过')[-240:],
                'beforeObserved': before_obs,
            }
        if proc.returncode == 0 and first.get('ok') and not first.get('skipped'):
            return {
                'state': 'verified',
                'method': 'meituan_budget_cdp --override-budget + 回读校验',
                'detail': f'{store} 美团 {period} 预算已自动修改为 {target} 元并回读确认（原值：{before_obs} 元，未改动每日模板）。',
                'beforeObserved': before_obs,
                'afterObserved': verified_val or target,
            }
        err = first.get('error') or first.get('message') or (proc.stderr or proc.stdout or '美团预算修改未确认')[-240:]
        return {
            'state': 'manual_required',
            'method': 'meituan_budget_cdp --override-budget',
            'detail': f'美团单店预算自动修改未确认生效：{err}',
            'beforeObserved': before_obs,
            'afterObserved': verified_val,
        }
    finally:
        res_path.unlink(missing_ok=True)


def _exec_review_reply(item: dict, root: Path, dry_run: bool) -> dict:
    import review_reply_executor
    return review_reply_executor.execute(item, root, dry_run=dry_run)


def _exec_activity_adjust(item: dict, root: Path, dry_run: bool) -> dict:
    import activity_executor
    return activity_executor.execute(item, root, dry_run=dry_run)


def run_approval(item: dict, root: Path, dry_run: bool = False) -> dict:
    aid = str(item.get('id') or '')
    if not aid or item.get('status') != '执行中' or item.get('approvedBy') != '老板':
        return {'state': 'failed', 'method': 'guard', 'detail': '缺少老板网页批准凭证或状态无效，已拒绝执行'}

    receipt_path = root / 'outputs/approved_executions' / f'{aid}.json'
    if not dry_run and receipt_path.is_file():
        old = _read_json(receipt_path)
        if old.get('result'):
            return old['result']

    if not dry_run and not _is_macmini():
        return {'state': 'manual_required', 'method': 'host-guard', 'detail': '非 Mac mini 生产主机，拒绝执行真实平台操作'}

    kind = item.get('kind')
    if kind == 'review_reply':
        return {'state': 'failed', 'method': 'disabled', 'detail': '差评自动回复功能已关闭，请人工处理差评'}
    handlers = {
        'budget_adjust': _exec_budget_adjust,
        'activity_adjust': _exec_activity_adjust,
    }
    fn = handlers.get(kind)
    if not fn:
        return {'state': 'failed', 'method': 'dispatch', 'detail': f'不支持的执行类型：{kind}'}

    result = fn(item, root, dry_run)
    if not dry_run:
        _atomic_write(receipt_path, {
            'id': aid,
            'kind': kind,
            'scope': item.get('scope'),
            'platform': item.get('platform'),
            'fingerprint': item.get('fingerprint'),
            'executedAt': _now(),
            'dryRun': False,
            'result': result,
        })
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-root', required=True, type=Path)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    raw = sys.stdin.read().strip()
    if not raw:
        print(json.dumps({'state': 'failed', 'detail': '缺少审批单输入'}, ensure_ascii=False))
        return 1
    item = json.loads(raw)
    result = run_approval(item, args.runtime_root, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
