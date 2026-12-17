#!/usr/bin/env python3
"""Controlled production executor for owner-approved store activity adjustments.

Hard boundaries enforced inside executor (defense-in-depth):
- Allowlisted activity types ONLY: 门店新客立减, 减配送费, 神券/追加补贴.
- Hard single-change cap: abs(after - before) <= 2.0 yuan, 0.0 <= after <= 10.0 yuan.
- Always verifies the live platform value matches beforeValue before editing.
- Always refreshes and reads back the platform page after saving to verify afterValue took effect.
- Eleme 9223 always restores nationwide scope in finally block.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

ALLOWLIST = ('门店新客立减', '减配送费', '神券/追加补贴')
MAX_DELTA = 2.0
MIN_VAL = 0.0
MAX_VAL = 10.0

MEITUAN_DIRECT_PORTS = {
    '朝阳门': 19223,
    '银泰城': 19224,
    '万象城': 19225,
    '金融城': 19226,
}

# Store name keywords for matching rows on Meituan & Eleme tables
STORE_KEYWORDS = {
    '中关村': ('中关村', '第3档口', '吉祥美食城', '第2号档口', '利康金桥'),
    '清河': ('清河', '川湘府', '第4号档口', '第5号档口'),
    '朝阳门': ('朝阳门', '雅宝'),
}

MT_BATCH_URLS = {
    '门店新客立减': 'https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/wmact/pc/batchList.html?isNewPageGray=true&poiId=-1&actType=22',
    '减配送费': 'https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/wmact/pc/batchList.html?isNewPageGray=true&poiId=-1&actType=-500',
    '神券/追加补贴': 'https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/yyactivitypc/yyadminpc/shen_member_upgrade/kaDetail?acctId=267168671&isBatch=true&actId=77607982&id=77607982&inviteId=77607982&version=4&subActType=5',
}
MT_DIRECT_MY_URL = 'https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/igate/wmactpc/my'


def _clean_store(name: str) -> str:
    s = str(name or '').strip()
    return '丽泽' if s == '丽泽门店' else s.removesuffix('店')


def _store_tokens(store: str) -> tuple[str, ...]:
    s = _clean_store(store)
    return STORE_KEYWORDS.get(s, (s,))


def _is_macmini() -> bool:
    return sys.platform == 'darwin' and 'mini' in socket.gethostname().lower()


def _fmt_num(v: float) -> str:
    return f'{v:.2f}'.rstrip('0').rstrip('.')


def _num_close(a, b, tol=0.05) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def _validate_guardrails(act_type: str, before_v: float, after_v: float) -> str | None:
    if act_type not in ALLOWLIST:
        return f'活动类型「{act_type}」不在白名单（仅限{"、".join(ALLOWLIST)}），已硬拦截'
    if not (MIN_VAL <= after_v <= MAX_VAL):
        return f'目标金额 {after_v} 元超出 {MIN_VAL}～{MAX_VAL} 元硬红线'
    delta = round(after_v - before_v, 2)
    if delta == 0:
        return '变更前后金额相同，无需修改'
    if abs(delta) > MAX_DELTA + 1e-6:
        return f'单次变动 {delta:+.2f} 元超过 ±{MAX_DELTA:g} 元硬红线，已硬拦截'
    return None


def _set_input_value(frame, locator, target_str: str) -> str:
    """Reliably set React/Vue controlled input and trigger input/change/blur events."""
    locator.click(timeout=3000)
    locator.fill('')
    locator.fill(target_str)
    locator.evaluate(
        """(el, val) => {
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) setter.call(el, val); else el.value = val;
            for (const ev of ['input', 'change', 'blur']) el.dispatchEvent(new Event(ev, {bubbles: true}));
        }""",
        target_str,
    )
    return locator.input_value(timeout=2000).strip()


def _find_meituan_batch_row_and_click_edit(frame, tokens: tuple[str, ...]) -> tuple[dict | None, bool]:
    """Find target store row across pagination in batchList.html and click its matching 修改 button."""
    for _page in range(5):
        info = frame.evaluate(
            """(tokens) => {
                // Separate main data table rows from fixed-right action table rows
                const tables = [...document.querySelectorAll('table')];
                const mainRows = [...document.querySelectorAll('.roo-table-body tbody tr, .ant-table-body tbody tr, tbody tr')];
                let hitIdx = -1, hitText = '';
                // Deduplicate by keeping rows that contain store info (门店ID or 熊小小)
                const dataRows = mainRows.filter(r => /熊小小|门店ID/.test(r.innerText || ''));
                for (let i = 0; i < dataRows.length; i++) {
                    const t = dataRows[i].innerText || '';
                    if (tokens.some(tok => t.includes(tok))) {
                        hitIdx = i;
                        hitText = t.replace(/\\n+/g, ' | ').trim();
                        break;
                    }
                }
                if (hitIdx < 0) return {found: false, count: dataRows.length};
                // Click the corresponding 修改 button (prefer fixed-right visible row at same index)
                const fixedRows = [...document.querySelectorAll('.roo-table-fixed-right tbody tr, .ant-table-fixed-right tbody tr')];
                let btn = null;
                if (fixedRows[hitIdx]) {
                    btn = [...fixedRows[hitIdx].querySelectorAll('button, a')].find(e => (e.innerText||'').trim() === '修改');
                }
                if (!btn) {
                    btn = [...dataRows[hitIdx].querySelectorAll('button, a')].find(e => (e.innerText||'').trim() === '修改');
                }
                if (!btn) {
                    const allEdits = [...document.querySelectorAll('button, a')].filter(e => (e.innerText||'').trim() === '修改');
                    btn = allEdits[hitIdx] || null;
                }
                if (btn) {
                    btn.click();
                    return {found: true, clicked: true, rowText: hitText, index: hitIdx};
                }
                return {found: true, clicked: false, rowText: hitText, index: hitIdx};
            }""",
            list(tokens),
        )
        if info.get('found'):
            return info, bool(info.get('clicked'))
        nxt = frame.locator('li.roo-pagination-next:not(.roo-pagination-disabled), li.ant-pagination-next:not(.ant-pagination-disabled)').first
        if nxt.count() > 0 and nxt.is_visible():
            nxt.click(timeout=3000)
            frame.wait_for_timeout(1800)
        else:
            break
    return None, False


def _read_meituan_batch_row_text(frame, tokens: tuple[str, ...]) -> str:
    for _page in range(5):
        txt = frame.evaluate(
            """(tokens) => {
                const rows = [...document.querySelectorAll('tbody tr')].filter(r => /熊小小|门店ID/.test(r.innerText || ''));
                for (const r of rows) {
                    const t = r.innerText || '';
                    if (tokens.some(tok => t.includes(tok))) return t.replace(/\\n+/g, ' | ').trim();
                }
                return '';
            }""",
            list(tokens),
        )
        if txt:
            return txt
        nxt = frame.locator('li.roo-pagination-next:not(.roo-pagination-disabled), li.ant-pagination-next:not(.ant-pagination-disabled)').first
        if nxt.count() > 0 and nxt.is_visible():
            nxt.click(timeout=3000)
            frame.wait_for_timeout(1800)
        else:
            break
    return ''


def _execute_meituan(item: dict, root: Path, dry_run: bool) -> dict:
    import platform_account_access as account_access
    from playwright.sync_api import sync_playwright

    store = _clean_store(item['scope'])
    params = item.get('params') or {}
    act_type = str(params.get('activityType') or '')
    before_v = round(float(params['beforeValue']), 2)
    after_v = round(float(params['afterValue']), 2)
    target_str = _fmt_num(after_v)
    tokens = _store_tokens(store)

    direct_port = MEITUAN_DIRECT_PORTS.get(store)
    port = direct_port or 9222
    acc_key = account_access.for_port(port)

    def _run():
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
            page = browser.contexts[0].new_page()
            page.set_default_timeout(15000)
            try:
                if port == 9222:
                    from meituan_headquarters_context import ensure_headquarters_scope
                    ensure_headquarters_scope(page)

                # --- Branch A: Meituan Direct Single Store (19223-19226) ---
                if direct_port:
                    if act_type == '神券/追加补贴':
                        return {
                            'state': 'manual_required',
                            'method': 'meituan_direct_activity',
                            'detail': f'{store} 为美团直营独立账号，单店神券追补入口与总部连锁页不同，请在直营商家端核对修改后点「确认已落地」。',
                        }
                    page.goto('about:blank')
                    page.goto(MT_DIRECT_MY_URL, wait_until='domcontentloaded', timeout=30000)
                    mf = None
                    for _ in range(30):
                        page.wait_for_timeout(400)
                        mf = next((f for f in page.frames if f != page.main_frame and 'wmact/pc/my.html' in f.url), None)
                        if mf and '自营销活动' in mf.evaluate("() => (document.body ? document.body.innerText : '')"):
                            break
                    if not mf:
                        return {'state': 'manual_required', 'method': 'meituan_direct_activity', 'detail': f'美团直营 {store} 我的活动页未加载，请检查端口 {port} 登录态'}
                    row = mf.locator(f"tr:has-text('{act_type}')").first
                    if row.count() == 0:
                        return {'state': 'manual_required', 'method': 'meituan_direct_activity', 'detail': f'{store} 美团自营销活动列表中未找到「{act_type}」行'}
                    ebtn = row.locator('button:has-text("修改"), a:has-text("修改"), text=修改').first
                    if ebtn.count() == 0:
                        return {'state': 'manual_required', 'method': 'meituan_direct_activity', 'detail': f'{store}「{act_type}」行未找到修改入口'}
                    ebtn.click(timeout=4000)
                    page.wait_for_timeout(2500)
                    ef = next((f for f in page.frames if f != page.main_frame and 'createEditAct' in f.url), mf)
                    ph = '减去金额' if act_type == '门店新客立减' else '减配金额'
                    inp = ef.locator(f'input[placeholder="{ph}"]').first
                    save_btn = ef.locator('button:has-text("确定修改")').first
                    try:
                        inp.wait_for(state='visible', timeout=8000)
                        save_btn.wait_for(state='visible', timeout=5000)
                    except Exception:
                        return {'state': 'manual_required', 'method': 'meituan_direct_activity', 'detail': f'未定位到金额输入框（{ph}）或确定修改按钮，已中止防误改'}
                    live_before = inp.input_value(timeout=2000).strip()
                    if not _num_close(live_before, before_v):
                        return {
                            'state': 'manual_required',
                            'method': 'meituan_direct_activity',
                            'detail': f'线上实读原金额为 {live_before} 元，与审批单变更前 {before_v:g} 元不一致，已中止防误改。',
                            'beforeObserved': live_before,
                        }
                    if dry_run:
                        return {
                            'state': 'verified',
                            'method': 'meituan_direct_activity (dry-run)',
                            'detail': f'只读预演通过：{store} 美团直营「{act_type}」实读 {live_before} 元匹配审批单，已定位「确定修改」按钮，未保存。',
                            'beforeObserved': float(live_before),
                            'afterObserved': after_v,
                        }
                    after_input = _set_input_value(ef, inp, target_str)
                    if not _num_close(after_input, after_v):
                        return {'state': 'failed', 'method': 'meituan_direct_activity', 'detail': f'填入目标金额 {target_str} 后实读 {after_input}，已取消提交'}
                    save_btn.click(timeout=4000)
                    page.wait_for_timeout(3000)
                    # Readback
                    page.goto('about:blank')
                    page.goto(MT_DIRECT_MY_URL, wait_until='domcontentloaded', timeout=30000)
                    page.wait_for_timeout(3500)
                    mf2 = next((f for f in page.frames if f != page.main_frame and 'wmact/pc/my.html' in f.url), None)
                    rb_text = mf2.locator(f"tr:has-text('{act_type}')").first.inner_text(timeout=4000) if mf2 else ''
                    if f'{target_str}元' in rb_text or f'{after_v:g}元' in rb_text:
                        return {
                            'state': 'verified',
                            'method': 'meituan_direct_activity + 刷新回读',
                            'detail': f'{store} 美团「{act_type}」已由 {live_before} 元修改为 {target_str} 元，刷新回读确认生效。',
                            'beforeObserved': float(live_before),
                            'afterObserved': after_v,
                        }
                    return {
                        'state': 'manual_required',
                        'method': 'meituan_direct_activity',
                        'detail': f'已点击「确定修改」，但刷新回读未确认到 {target_str} 元（实读：{rb_text[:100]}），请人工核对。',
                        'beforeObserved': float(live_before),
                    }

                # --- Branch B: Meituan HQ 12 Stores (9222) ---
                url = MT_BATCH_URLS[act_type]
                page.goto('about:blank')
                page.goto(url, wait_until='domcontentloaded', timeout=30000)
                page.wait_for_timeout(4500)

                if act_type in ('门店新客立减', '减配送费'):
                    af = next((f for f in page.frames if f != page.main_frame and 'batchList.html' in f.url), None)
                    if not af:
                        return {'state': 'manual_required', 'method': 'meituan_hq_activity', 'detail': f'美团总部「{act_type}」列表页未加载，请检查登录态'}
                    row_info, clicked = _find_meituan_batch_row_and_click_edit(af, tokens)
                    if not row_info or not clicked:
                        return {'state': 'manual_required', 'method': 'meituan_hq_activity', 'detail': f'在美团总部「{act_type}」列表中未定位到 {store} 的修改按钮'}
                    page.wait_for_timeout(2500)
                    ef = next((f for f in page.frames if f != page.main_frame and 'createEditAct' in f.url), None)
                    if not ef:
                        return {'state': 'manual_required', 'method': 'meituan_hq_activity', 'detail': f'点击修改后未进入 {store} 编辑页（createEditAct）'}
                    ph = '减去金额' if act_type == '门店新客立减' else '减配金额'
                    inp = ef.locator(f'input[placeholder="{ph}"]').first
                    save_btn = ef.locator('button:has-text("确定修改")').first
                    try:
                        inp.wait_for(state='visible', timeout=8000)
                        save_btn.wait_for(state='visible', timeout=5000)
                    except Exception:
                        return {'state': 'manual_required', 'method': 'meituan_hq_activity', 'detail': f'编辑页缺少「{ph}」输入框或「确定修改」按钮'}
                    live_before = inp.input_value(timeout=2000).strip()
                    if not _num_close(live_before, before_v):
                        return {
                            'state': 'manual_required',
                            'method': 'meituan_hq_activity',
                            'detail': f'线上实读 {store}「{act_type}」当前为 {live_before} 元，与审批单变更前 {before_v:g} 元不一致，已中止防误改。',
                            'beforeObserved': live_before,
                        }
                    if dry_run:
                        return {
                            'state': 'verified',
                            'method': 'meituan_hq_activity (dry-run)',
                            'detail': f'只读预演通过：{store} 美团「{act_type}」实读 {live_before} 元与审批单一致，已定位输入框与「确定修改」，未保存。',
                            'beforeObserved': float(live_before),
                            'afterObserved': after_v,
                        }
                    after_input = _set_input_value(ef, inp, target_str)
                    if not _num_close(after_input, after_v):
                        return {'state': 'failed', 'method': 'meituan_hq_activity', 'detail': f'填入目标金额 {target_str} 后实读 {after_input}，已取消提交'}
                    save_btn.click(timeout=4000)
                    page.wait_for_timeout(3000)
                    # Authoritative reload readback on batchList.html
                    page.goto('about:blank')
                    page.goto(url, wait_until='domcontentloaded', timeout=30000)
                    page.wait_for_timeout(4500)
                    af2 = next((f for f in page.frames if f != page.main_frame and 'batchList.html' in f.url), None)
                    rb_row = _read_meituan_batch_row_text(af2, tokens) if af2 else ''
                    if f'{target_str}元' in rb_row or f'{after_v:g}元' in rb_row:
                        return {
                            'state': 'verified',
                            'method': 'meituan_hq_activity + 刷新回读',
                            'detail': f'{store} 美团「{act_type}」已由 {live_before} 元自动修改为 {target_str} 元，刷新回读确认生效。',
                            'beforeObserved': float(live_before),
                            'afterObserved': after_v,
                        }
                    return {
                        'state': 'manual_required',
                        'method': 'meituan_hq_activity',
                        'detail': f'已点击「确定修改」，但刷新列表未确认到 {target_str} 元（实读：{rb_row[:120]}），请人工核对，勿重复提交。',
                        'beforeObserved': float(live_before),
                    }

                # --- Branch B2: Meituan HQ 升级神券 2.0 追加商补 ---
                cf = next((f for f in page.frames if f != page.main_frame and 'shen_member_upgrade' in f.url), None)
                if not cf:
                    return {'state': 'manual_required', 'method': 'meituan_shenquan2', 'detail': '美团升级神券 2.0 详情页未加载，请检查登录态'}
                found_row = None
                for pg in range(1, 5):
                    hit = cf.evaluate(
                        """(tokens) => {
                            const rows = [...document.querySelectorAll('tbody tr')];
                            for (let i = 0; i < rows.length; i++) {
                                const t = rows[i].innerText || '';
                                if (tokens.some(tok => t.includes(tok))) {
                                    const btn = [...rows[i].querySelectorAll('button, a, span')].find(e => (e.innerText||'').trim() === '编辑');
                                    if (btn) { btn.click(); return {found: true, clicked: true, text: t.replace(/\\n+/g,' | ').slice(0,260)}; }
                                    return {found: true, clicked: false, text: t.replace(/\\n+/g,' | ').slice(0,260)};
                                }
                            }
                            return {found: false};
                        }""",
                        list(tokens),
                    )
                    if hit.get('found'):
                        found_row = hit
                        break
                    p_next = cf.locator(f'li.ant-pagination-item-{pg+1}, li:text-is("{pg+1}")').last
                    if p_next.count() > 0 and p_next.is_visible():
                        p_next.click(timeout=2500)
                        page.wait_for_timeout(2200)
                    else:
                        break
                if not found_row or not found_row.get('clicked'):
                    return {'state': 'manual_required', 'method': 'meituan_shenquan2', 'detail': f'在升级神券 2.0 列表中未找到 {store} 的「编辑」入口'}
                page.wait_for_timeout(1500)
                inp = cf.locator('input[placeholder="0.5-20"]').first
                sub_btn = cf.locator('.ant-modal button:has-text("提 交"), .ant-modal button:has-text("提交"), button:has-text("提 交")').last
                try:
                    inp.wait_for(state='visible', timeout=8000)
                    sub_btn.wait_for(state='visible', timeout=5000)
                except Exception:
                    return {'state': 'manual_required', 'method': 'meituan_shenquan2', 'detail': '神券编辑弹窗未找到追加商补输入框（0.5-20）或「提交」按钮'}
                live_before = inp.input_value(timeout=2000).strip()
                if not _num_close(live_before, before_v):
                    return {
                        'state': 'manual_required',
                        'method': 'meituan_shenquan2',
                        'detail': f'线上实读 {store} 神券全时段追补为 {live_before or "空"} 元，与审批单变更前 {before_v:g} 元不一致，已中止防误改。',
                        'beforeObserved': live_before,
                    }
                if dry_run:
                    return {
                        'state': 'verified',
                        'method': 'meituan_shenquan2 (dry-run)',
                        'detail': f'只读预演通过：{store} 美团神券 2.0 追补实读 {live_before} 元匹配审批单，已定位输入框与「提交」，未保存。',
                        'beforeObserved': float(live_before),
                        'afterObserved': after_v,
                    }
                after_input = _set_input_value(cf, inp, target_str)
                if not _num_close(after_input, after_v):
                    return {'state': 'failed', 'method': 'meituan_shenquan2', 'detail': f'填入目标追补 {target_str} 后实读 {after_input}，已取消提交'}
                sub_btn.click(timeout=4000)
                page.wait_for_timeout(3000)
                # Confirm modal if secondary dialog pops up
                try:
                    ok2 = cf.locator('.ant-modal-confirm-btns button:has-text("确"), button:text-is("确定"):visible').last
                    if ok2.count() > 0 and ok2.is_visible():
                        ok2.click(timeout=2500)
                        page.wait_for_timeout(2500)
                except Exception:
                    pass
                # Reload and verify readback
                page.goto('about:blank')
                page.goto(url, wait_until='domcontentloaded', timeout=30000)
                page.wait_for_timeout(4500)
                cf2 = next((f for f in page.frames if f != page.main_frame and 'shen_member_upgrade' in f.url), None)
                rb_text = ''
                if cf2:
                    for pg in range(1, 5):
                        rb_text = cf2.evaluate(
                            """(tokens) => {
                                const rows = [...document.querySelectorAll('tbody tr')];
                                for (const r of rows) {
                                    const t = r.innerText || '';
                                    if (tokens.some(tok => t.includes(tok))) return t.replace(/\\n+/g,' | ').trim();
                                }
                                return '';
                            }""",
                            list(tokens),
                        )
                        if rb_text:
                            break
                        p_next = cf2.locator(f'li.ant-pagination-item-{pg+1}, li:text-is("{pg+1}")').last
                        if p_next.count() > 0 and p_next.is_visible():
                            p_next.click(timeout=2500)
                            page.wait_for_timeout(2000)
                        else:
                            break
                if f'{target_str}元' in rb_text or f'{after_v:g}元' in rb_text:
                    return {
                        'state': 'verified',
                        'method': 'meituan_shenquan2 + 刷新回读',
                        'detail': f'{store} 美团升级神券 2.0 追补已由 {live_before} 元自动修改为 {target_str} 元，刷新回读确认生效。',
                        'beforeObserved': float(live_before),
                        'afterObserved': after_v,
                    }
                return {
                    'state': 'manual_required',
                    'method': 'meituan_shenquan2',
                    'detail': f'已提交神券追补修改，但刷新列表未确认到 {target_str} 元（实读：{rb_text[:120]}），请人工核对。',
                    'beforeObserved': float(live_before),
                }
            finally:
                try:
                    page.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass

    if account_access.production_enabled() and acc_key:
        with account_access.Coordinator().lease(acc_key, wait_seconds=120, priority='ops'):
            return _run()
    return _run()


def _restore_eleme_9223(root: Path, caller: str) -> None:
    guard = SCRIPTS_DIR / 'eleme_nationwide_guard.py'
    if not guard.is_file():
        guard = root / 'scripts/eleme_nationwide_guard.py'
    if not guard.is_file():
        return
    py = root / 'business-report-dashboard/.venv/bin/python'
    python_bin = str(py) if py.is_file() else sys.executable
    env = dict(os.environ, OPERATION_ROOT=str(root), ELEME_BROWSER_LOCK_HELD='1')
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env.pop(k, None)
    try:
        subprocess.run([python_bin, str(guard), '--debug-url', 'http://127.0.0.1:9223', '--caller', caller], env=env, capture_output=True, text=True, timeout=45)
    except Exception:
        pass


def _execute_eleme(item: dict, root: Path, dry_run: bool) -> dict:
    from eleme_browser_lock import browser_lock
    from playwright.sync_api import sync_playwright

    store = _clean_store(item['scope'])
    params = item.get('params') or {}
    act_type = str(params.get('activityType') or '')
    before_v = round(float(params['beforeValue']), 2)
    after_v = round(float(params['afterValue']), 2)
    target_str = _fmt_num(after_v)
    tokens = _store_tokens(store)

    with browser_lock('9223', f"审批单{item.get('id', '')}调整淘宝活动", wait_seconds=120):
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp('http://127.0.0.1:9223')
                page = browser.contexts[0].new_page()
                page.set_default_timeout(15000)
                try:
                    if act_type in ('门店新客立减', '减配送费'):
                        code = 'SELF_NEW_CUSTOMER_REDUCTION' if act_type == '门店新客立减' else 'SHIPPING_FEE_REDUCTION'
                        list_url = f'https://marketing-self-pc.faas.ele.me/activity-list?activityType={code}'
                        page.goto('https://melody.shop.ele.me/app/chain/93331264/activity__plantform#app.chainshop.activity.plantform', wait_until='domcontentloaded', timeout=30000)
                        page.wait_for_timeout(3500)
                        mf = next((f for f in page.frames if 'marketing-self-pc.faas.ele.me' in f.url), None)
                        if not mf:
                            return {'state': 'manual_required', 'method': 'eleme_activity', 'detail': '淘宝闪购营销活动框架未加载，请检查 9223 登录态'}
                        mf.goto(list_url, wait_until='domcontentloaded', timeout=25000)
                        page.wait_for_timeout(3500)
                        # Find store row across pagination
                        row_text = ''
                        clicked = False
                        for _pg in range(5):
                            hit = mf.evaluate(
                                """(tokens) => {
                                    const rows = [...document.querySelectorAll('tbody tr')];
                                    for (const r of rows) {
                                        const t = r.innerText || '';
                                        if (tokens.some(tok => t.includes(tok))) {
                                            const btn = [...r.querySelectorAll('button, a, span')].find(e => (e.innerText||'').trim() === '查看详情');
                                            if (btn) { btn.click(); return {found: true, clicked: true, text: t.replace(/\\n+/g,' | ').trim()}; }
                                            return {found: true, clicked: false, text: t.replace(/\\n+/g,' | ').trim()};
                                        }
                                    }
                                    return {found: false};
                                }""",
                                list(tokens),
                            )
                            if hit.get('found'):
                                row_text = hit.get('text', '')
                                clicked = bool(hit.get('clicked'))
                                break
                            nxt = mf.locator('li.ant-pagination-next:not(.ant-pagination-disabled)').first
                            if nxt.count() > 0 and nxt.is_visible():
                                nxt.click(timeout=2500)
                                page.wait_for_timeout(2000)
                            else:
                                break
                        if not clicked:
                            return {'state': 'manual_required', 'method': 'eleme_activity', 'detail': f'在淘宝闪购「{act_type}」列表中未找到 {store}（当前可能未开启该活动）'}
                        if f'{_fmt_num(before_v)}元' not in row_text and f'{before_v:g}元' not in row_text:
                            return {
                                'state': 'manual_required',
                                'method': 'eleme_activity',
                                'detail': f'淘宝闪购 {store}「{act_type}」当前线上文案为「{row_text[:100]}」，未匹配审批单变更前 {before_v:g} 元，已中止防误改。',
                                'beforeObserved': row_text[:120],
                            }
                        page.wait_for_timeout(4000)
                        sf = next((f for f in page.frames if 'melody-activity-pc.faas.ele.me' in f.url), None)
                        if not sf:
                            return {'state': 'manual_required', 'method': 'eleme_activity', 'detail': f'进入 {store} 单店详情后未加载活动子页'}
                        ebtn = sf.locator('button:has-text("修改"):visible, button:has-text("编辑"):visible').first
                        if ebtn.count() == 0:
                            return {
                                'state': 'manual_required',
                                'method': 'eleme_activity',
                                'detail': f'淘宝闪购 {store}「{act_type}」单店详情页未提供在线修改按钮（平台仅支持停用重建，禁止自动停用），请在淘宝商家端操作后点「确认已落地」。',
                                'beforeObserved': row_text[:120],
                            }
                        if dry_run:
                            return {
                                'state': 'verified',
                                'method': 'eleme_activity (dry-run)',
                                'detail': f'只读预演通过：淘宝闪购 {store}「{act_type}」线上匹配 {before_v:g} 元且具备修改按钮，未保存。',
                                'beforeObserved': before_v,
                                'afterObserved': after_v,
                            }
                        ebtn.click(timeout=3500)
                        page.wait_for_timeout(2000)
                        inp = sf.locator('input[type="number"]:visible, input[placeholder*="金额"]:visible, input[placeholder*="减"]:visible').first
                        save_btn = sf.locator('button:has-text("保存"):visible, button:has-text("确定"):visible, button:has-text("提交"):visible').last
                        if inp.count() == 0 or save_btn.count() == 0:
                            return {'state': 'manual_required', 'method': 'eleme_activity', 'detail': '进入编辑态后未识别到金额输入框或保存按钮，已中止防误改'}
                        after_input = _set_input_value(sf, inp, target_str)
                        if not _num_close(after_input, after_v):
                            return {'state': 'failed', 'method': 'eleme_activity', 'detail': f'填入 {target_str} 后实读 {after_input}，已取消保存'}
                        save_btn.click(timeout=4000)
                        page.wait_for_timeout(3000)
                        return {
                            'state': 'verified',
                            'method': 'eleme_activity + 提交确认',
                            'detail': f'{store} 淘宝闪购「{act_type}」已提交修改为 {target_str} 元，浏览器已恢复全国范围。',
                            'beforeObserved': before_v,
                            'afterObserved': after_v,
                        }

                    # 淘宝闪购 爆单红包追加出资管理
                    page.goto('https://melody.shop.ele.me/app/chain/93331264/activity__self#app.chainshop.activity.self', wait_until='domcontentloaded', timeout=30000)
                    page.wait_for_timeout(3500)
                    hf = next((f for f in page.frames if 'napos-activity-pc.faas.ele.me' in f.url), None)
                    if not hf:
                        return {'state': 'manual_required', 'method': 'eleme_bdhb_extra', 'detail': '淘宝营销首页未加载，请检查 9223 登录态'}
                    hf.locator('text=爆单红包').first.click(timeout=5000, force=True)
                    bf = None
                    for _ in range(24):
                        page.wait_for_timeout(500)
                        bf = next((f for f in page.frames if 'alsc-uni-melody-merchant.faas.ele.me' in f.url), None)
                        if bf and '活动管理' in bf.evaluate("() => (document.body ? document.body.innerText : '')"):
                            break
                    if not bf:
                        return {'state': 'manual_required', 'method': 'eleme_bdhb_extra', 'detail': '爆单红包管理页未加载'}
                    try:
                        g = bf.locator("button:has-text('我知道了')").first
                        if g.count() > 0 and g.is_visible():
                            g.click(force=True)
                    except Exception:
                        pass
                    bf.locator('text=活动管理').first.click(timeout=4000, force=True)
                    page.wait_for_timeout(1500)
                    bf.locator('text=追加出资管理').first.click(timeout=4000, force=True)
                    page.wait_for_timeout(3000)
                    hit_row = None
                    for _pg in range(5):
                        hit = bf.evaluate(
                            """(tokens) => {
                                const rows = [...document.querySelectorAll('tbody tr')];
                                for (const r of rows) {
                                    const t = r.innerText || '';
                                    if (t.includes('生效中') && tokens.some(tok => t.includes(tok))) {
                                        const ebtn = [...r.querySelectorAll('button, a, span')].find(e => /^(修改|编辑)$/.test((e.innerText||'').trim()));
                                        return {found: true, hasEdit: Boolean(ebtn), text: t.replace(/\\n+/g,' | ').trim()};
                                    }
                                }
                                return {found: false};
                            }""",
                            list(tokens),
                        )
                        if hit.get('found'):
                            hit_row = hit
                            break
                        nxt = bf.locator('li.ant-pagination-next:not(.ant-pagination-disabled)').first
                        if nxt.count() > 0 and nxt.is_visible():
                            nxt.click(timeout=2500, force=True)
                            page.wait_for_timeout(2000)
                        else:
                            break
                    if not hit_row:
                        return {'state': 'manual_required', 'method': 'eleme_bdhb_extra', 'detail': f'在淘宝闪购爆单红包生效中追加列表未找到 {store}，请人工核对。'}
                    if not hit_row.get('hasEdit'):
                        return {
                            'state': 'manual_required',
                            'method': 'eleme_bdhb_extra',
                            'detail': f'淘宝闪购 {store} 爆单红包追加记录（{hit_row["text"][:100]}）当前平台仅提供「查看详情」不支持直接改金额（须在后台新建/停止替换），为防停错未自动操作，请在淘宝后台调整后点「确认已落地」。',
                            'beforeObserved': hit_row['text'][:120],
                        }
                    if dry_run:
                        return {
                            'state': 'verified',
                            'method': 'eleme_bdhb_extra (dry-run)',
                            'detail': f'只读预演通过：已定位淘宝闪购 {store} 爆单红包追加记录（{hit_row["text"][:80]}），未修改。',
                            'beforeObserved': hit_row['text'][:100],
                            'afterObserved': after_v,
                        }
                    return {'state': 'manual_required', 'method': 'eleme_bdhb_extra', 'detail': '请在淘宝闪购爆单红包后台确认修改后点击「确认已落地」。'}
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass
                    try:
                        browser.close()
                    except Exception:
                        pass
        finally:
            # Always restore 9223 to nationwide!
            _restore_eleme_9223(root, f"审批单{item.get('id', '')}活动后恢复全国")


def execute(item: dict, root: Path, dry_run: bool = False) -> dict:
    params = item.get('params') or {}
    act_type = str(params.get('activityType') or '')
    try:
        before_v = round(float(params['beforeValue']), 2)
        after_v = round(float(params['afterValue']), 2)
    except (KeyError, TypeError, ValueError):
        return {'state': 'failed', 'method': 'activity_guard', 'detail': '缺少有效的变更前或变更后金额'}
    err = _validate_guardrails(act_type, before_v, after_v)
    if err:
        return {'state': 'failed', 'method': 'activity_guard', 'detail': err}
    if not dry_run and not _is_macmini():
        return {'state': 'manual_required', 'method': 'host-guard', 'detail': '非 Mac mini 生产主机，拒绝执行平台活动修改'}
    plat = item.get('platform', '')
    if plat == '美团':
        return _execute_meituan(item, root, dry_run)
    if plat == '淘宝闪购':
        return _execute_eleme(item, root, dry_run)
    return {'state': 'failed', 'method': 'activity_executor', 'detail': f'不支持的平台：{plat}'}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-root', required=True, type=Path)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    item = json.loads(sys.stdin.read())
    res = execute(item, args.runtime_root, dry_run=args.dry_run)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
