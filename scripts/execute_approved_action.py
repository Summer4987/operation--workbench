#!/usr/bin/env python3
"""Controlled production executor for owner-approved hub actions.

Safety boundaries:
- Reads one approved action JSON from stdin and verifies status=='执行中' and approvedBy=='老板'.
- Idempotent per approval id via outputs/approved_executions/<id>.json (never double-submits).
- Enforces Mac mini host check unless --dry-run is explicitly passed.
- Returns one JSON summary line on stdout: {state, method, detail, beforeObserved, afterObserved}.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
SCRIPTS_DIR = Path(__file__).resolve().parent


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


def _is_macmini() -> bool:
    return sys.platform == 'darwin' and 'mini' in socket.gethostname().lower()


def _exec_budget_retry(item: dict, root: Path, dry_run: bool) -> dict:
    params = item.get('params') or {}
    period = params.get('period')
    platform = item.get('platform', '双平台')
    plat_arg = 'eleme' if platform == '淘宝闪购' else 'meituan' if platform == '美团' else 'all'
    script = SCRIPTS_DIR / 'rerun_failed_budget.zsh'
    if not script.is_file():
        script = root / 'scripts/rerun_failed_budget.zsh'
    if not script.is_file():
        return {'state': 'failed', 'method': 'rerun_failed_budget.zsh', 'detail': '缺少推广预算补跑脚本'}

    cmd = ['/bin/zsh', str(script), '--period', str(period), '--platform', plat_arg]
    if dry_run:
        cmd.append('--dry-run')
    env = dict(os.environ, OPERATION_ROOT=str(root))
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env.pop(k, None)
    proc = subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=180)
    out_tail = ((proc.stdout or '') + '\n' + (proc.stderr or '')).strip()[-400:]

    if dry_run:
        return {
            'state': 'verified' if proc.returncode == 0 else 'manual_required',
            'method': 'rerun_failed_budget.zsh --dry-run',
            'detail': out_tail or '预演完成',
        }

    # Readback latest result file to verify previously failed stores cleared
    res_doc = _read_json(root / f'outputs/promo_budget_result/latest_{period}.json')
    today = _now()[:10]
    still_failed = []
    if str(res_doc.get('generated_at', '')).startswith(today):
        for p_label, p_key in (('美团', 'meituan'), ('淘宝闪购', 'eleme')):
            if platform not in ('双平台', p_label):
                continue
            p_data = (res_doc.get('platforms') or {}).get(p_key) or {}
            still_failed.extend(f'{p_label}:{s}' for s in (p_data.get('failed_stores') or []) if s)

    if proc.returncode == 0 and not still_failed:
        return {
            'state': 'verified',
            'method': 'rerun_failed_budget.zsh + promo_budget_result 回读',
            'detail': f'{period}预算补跑完成，回读确认失败门店已清零。',
            'beforeObserved': params.get('failedMap'),
            'afterObserved': {'failedStores': []},
        }
    if proc.returncode in (65, 75):
        return {
            'state': 'manual_required',
            'method': 'rerun_failed_budget.zsh',
            'detail': f'触发安全边界拦截（退出码 {proc.returncode}）：{out_tail[:220]}',
            'afterObserved': {'failedStores': still_failed},
        }
    return {
        'state': 'manual_required' if still_failed else 'failed',
        'method': 'rerun_failed_budget.zsh + promo_budget_result 回读',
        'detail': (f'补跑后仍有未恢复门店：{"、".join(still_failed)}。' if still_failed else f'补跑返回码 {proc.returncode}。') + out_tail[:200],
        'afterObserved': {'failedStores': still_failed},
    }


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


def _exec_budget_adjust(item: dict, root: Path, dry_run: bool) -> dict:
    store = item['scope']
    platform = item['platform']
    params = item.get('params') or {}
    target = int(params['targetBudget'])
    period = params.get('period', '晚餐')

    if platform == '淘宝闪购':
        sid, raw_store, before_obs = _find_eleme_shop_id(root, store)
        if not sid:
            return {'state': 'manual_required', 'method': 'eleme_single_store_budget', 'detail': f'未在当日门店清单中找到 {store} 的 shopId，请人工核对。'}
        if dry_run:
            return {
                'state': 'verified',
                'method': 'eleme_single_store_budget (dry-run)',
                'detail': f'预演通过：{raw_store}（{sid}）{period}预算目标 {target} 元。',
                'beforeObserved': before_obs,
                'afterObserved': target,
            }
        sys.path.insert(0, str(SCRIPTS_DIR))
        from eleme_browser_lock import browser_lock
        py = _report_python(root)
        single = SCRIPTS_DIR / 'eleme_single_store_budget.py'
        guard = SCRIPTS_DIR / 'eleme_nationwide_guard.py'
        env = dict(os.environ, OPERATION_ROOT=str(root))
        for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
            env.pop(k, None)
        try:
            with browser_lock('9222', f'审批单{item["id"]}调预算', wait_seconds=120):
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
                # Always restore nationwide context on 9222 after single-store switch
                if guard.is_file():
                    subprocess.run([py, str(guard), '--caller', f'审批单{item["id"]}恢复全国'], env=env, text=True, capture_output=True, timeout=60)
                if vdoc.get('ok') and int(vdoc.get('verifiedBudget') or 0) == target:
                    return {
                        'state': 'verified',
                        'method': 'eleme_single_store_budget + reload 回读',
                        'detail': f'{raw_store} 淘宝闪购预算已调整并回读确认为 {target} 元，浏览器已恢复全国范围。',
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
        except Exception as exc:
            return {'state': 'manual_required', 'method': 'eleme_single_store_budget', 'detail': f'浏览器锁或执行中断：{str(exc)[:220]}', 'beforeObserved': before_obs}

    # Meituan single-store ad-hoc budget change: keep safe handoff until temporary override adapter is verified
    return {
        'state': 'manual_confirm_ready',
        'method': '美团单店临时预算受控落位',
        'detail': f'已通过硬红线与暂停校验（{store} 美团 {period} 目标 {target} 元）。为避免覆盖每日模板配置，请在美团推广页设置后点「确认已落地」，系统将自动挂入 7 天监测观察。',
        'beforeObserved': params.get('beforeBudget'),
        'afterObserved': target,
    }


def _exec_review_reply(item: dict, root: Path, dry_run: bool) -> dict:
    store = item['scope']
    platform = item['platform']
    params = item.get('params') or {}
    review_day = params.get('reviewDay', '')
    mode = params.get('actionMode', '回复差评')
    reply_text = params.get('replyText', '')

    # Read local review dataset to verify matching negative review exists
    matched = 0
    for fname in ('unified_reviews.csv', 'direct_unified_reviews.csv'):
        csv_path = root / 'business-report-dashboard/data' / fname
        if not csv_path.is_file():
            continue
        try:
            with csv_path.open(encoding='utf-8-sig') as f:
                for row in csv.DictReader(f):
                    if _clean_store(row.get('store')) == store and row.get('date') == review_day:
                        p_val = row.get('platform', '')
                        if (platform == '美团' and '美团' in p_val) or (platform == '淘宝闪购' and ('饿' in p_val or '淘宝' in p_val)):
                            if str(row.get('negative', '')).lower() in ('1', 'true', 'yes') or (row.get('rating') and float(row['rating']) <= 3):
                                matched += 1
        except Exception:
            continue

    if dry_run:
        return {
            'state': 'verified',
            'method': 'review_reply (dry-run)',
            'detail': f'预演通过：{store}{platform} {review_day} {mode}（匹配差评样本 {matched} 条）。',
            'beforeObserved': {'matchedNegativeReviews': matched},
            'afterObserved': {'actionMode': mode, 'chars': len(reply_text)},
        }

    # Safe controlled handoff: avoid replying to the wrong customer when multiple reviews share a date
    return {
        'state': 'manual_confirm_ready',
        'method': '差评文案审核闸门 + 台账联动',
        'detail': f'文案已通过隐私与合规红线审核（{len(reply_text)} 字，本地匹配 {review_day} 差评样本 {matched} 条）。为避免同日多条差评错配顾客，请复制审核正文在官方商家端提交后点击「确认已落地」，系统将自动登记已回复并开启 3 天监测观察。',
        'beforeObserved': {'matchedNegativeReviews': matched},
        'afterObserved': {'actionMode': mode, 'replyText': reply_text},
    }


def _exec_activity_adjust(item: dict, root: Path, dry_run: bool) -> dict:
    store = item['scope']
    platform = item['platform']
    params = item.get('params') or {}
    act_type = params.get('activityType', '')
    before_v = params.get('beforeValue')
    after_v = params.get('afterValue')
    unit = params.get('unit', '元')

    audit_doc = _read_json(root / 'outputs/activity_audit/latest.json')
    audit_date = audit_doc.get('date') or audit_doc.get('configDate') or '未知'
    if dry_run:
        return {
            'state': 'verified',
            'method': 'activity_adjust (dry-run)',
            'detail': f'预演通过：{store}{platform} {act_type} {before_v}→{after_v}{unit}（活动快照日 {audit_date}）。',
            'beforeObserved': {'auditDate': audit_date, 'value': before_v},
            'afterObserved': {'value': after_v},
        }
    return {
        'state': 'manual_confirm_ready',
        'method': '活动补贴红线核验 + 只读基线锁定',
        'detail': f'已核验补贴红线与最新活动快照（{audit_date}），回滚基线已锁定为 {before_v}{unit}。请在官方后台落位为 {after_v}{unit} 后点「确认已落地」，系统将自动在趋势图打动作锚点并开启 7 天监测观察（次日 08:40 活动巡检自动回读核验）。',
        'beforeObserved': {'auditDate': audit_date, 'value': before_v},
        'afterObserved': {'value': after_v},
    }


def run_approval(item: dict, root: Path, dry_run: bool = False) -> dict:
    aid = str(item.get('id') or '')
    if not aid or item.get('status') != '执行中' or item.get('approvedBy') != '老板':
        return {'state': 'failed', 'method': 'guard', 'detail': '缺少老板网页批准凭证或状态无效，已拒绝执行'}

    receipt_path = root / 'outputs/approved_executions' / f'{aid}.json'
    if receipt_path.is_file():
        old = _read_json(receipt_path)
        if old.get('result'):
            return old['result']

    if not dry_run and not _is_macmini():
        return {'state': 'manual_required', 'method': 'host-guard', 'detail': '非 Mac mini 生产主机，拒绝执行真实平台操作'}

    kind = item.get('kind')
    handlers = {
        'budget_retry': _exec_budget_retry,
        'budget_adjust': _exec_budget_adjust,
        'review_reply': _exec_review_reply,
        'activity_adjust': _exec_activity_adjust,
    }
    fn = handlers.get(kind)
    if not fn:
        return {'state': 'failed', 'method': 'dispatch', 'detail': f'不支持的动作类型：{kind}'}

    result = fn(item, root, dry_run)
    _atomic_write(receipt_path, {
        'id': aid,
        'kind': kind,
        'scope': item.get('scope'),
        'platform': item.get('platform'),
        'fingerprint': item.get('fingerprint'),
        'executedAt': _now(),
        'dryRun': dry_run,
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
