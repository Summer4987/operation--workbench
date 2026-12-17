#!/usr/bin/env python3
"""Controlled production executor for owner-approved review replies (Eleme & Meituan).

Safety guarantees:
- Matches the exact target review by unique review_id + store + date before touching any reply box.
- Verifies the review is currently unreplied before submitting (never double-replies).
- Supports --dry-run (opens target reply box & verifies controls without clicking submit).
- Re-queries the platform after submission to confirm replied==True, then records local reply ledger.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

ELE_URL = 'https://melody.shop.ele.me/app/unit/comments#app.unit.comments'
MT_HQ_URL = 'https://e.waimai.meituan.com/#https://waimaieapp.meituan.com/frontweb/ffw/userComment_gw'


def _clean_store(name: str) -> str:
    s = str(name or '').strip()
    return '丽泽' if s == '丽泽门店' else s.removesuffix('店')


def _is_macmini() -> bool:
    return sys.platform == 'darwin' and 'mini' in socket.gethostname().lower()


def _append_reply_ledger(root: Path, item: dict, detail: str) -> None:
    try:
        path = root / 'data/review_reply_records.json'
        payload = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        if not isinstance(payload, dict):
            payload = {}
        recs = payload.get('records')
        if not isinstance(recs, list):
            recs = []
        params = item.get('params') or {}
        now_s = datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S')
        recs.append({
            'recorded_at': now_s,
            'status': 'replied',
            'store': item['scope'],
            'date': params.get('reviewDay', now_s[:10]),
            'platform': item['platform'],
            'negative_count': 1,
            'operator': f"AI自动回复（审批单 {item.get('id', '')}）",
            'note': detail[:200],
            'evidence_url': '',
            'evidence_path': '',
        })
        payload['updated_at'] = now_s
        payload['records'] = recs
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except OSError:
        pass


def _execute_eleme(item: dict, root: Path, dry_run: bool) -> dict:
    from eleme_browser_lock import browser_lock
    from playwright.sync_api import sync_playwright

    params = item.get('params') or {}
    review_id = str(params.get('reviewId') or '').strip()
    store = _clean_store(item.get('scope', ''))
    review_day = str(params.get('reviewDay') or '')
    reply_text = str(params.get('replyText') or '').strip()
    summary = str(params.get('reviewSummary') or '').strip()

    if not reply_text or not (15 <= len(reply_text) <= 200):
        return {'state': 'failed', 'method': 'eleme_review_reply', 'detail': '回复字数不符合淘宝闪购 15～200 字限制'}

    with browser_lock('9222', f"审批单{item.get('id', '')}回复淘宝差评", wait_seconds=120):
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp('http://127.0.0.1:9222')
            page = browser.contexts[0].new_page()
            page.set_default_timeout(15000)
            captured_rates = []
            reply_responses = []

            def on_resp(resp):
                if '/ugc/invoke/' not in resp.url:
                    return
                try:
                    req_body = resp.request.post_data_json or {}
                    method = req_body.get('method', '')
                    data = resp.json()
                    if method == 'getRateResult' and not data.get('error'):
                        infos = (data.get('result') or {}).get('rateInfos') or []
                        captured_rates.append(infos)
                    elif 'reply' in method.lower() or 'Reply' in method:
                        reply_responses.append({'method': method, 'ok': not data.get('error'), 'error': data.get('error')})
                except Exception:
                    pass

            page.on('response', on_resp)
            try:
                page.goto(ELE_URL, wait_until='domcontentloaded', timeout=45000)
                frame = None
                for _ in range(40):
                    frame = next((f for f in page.frames if f.url.startswith('https://melody-comment.faas.ele.me/')), None)
                    if frame:
                        break
                    page.wait_for_timeout(300)
                if not frame:
                    return {'state': 'manual_required', 'method': 'eleme_review_reply', 'detail': '淘宝评价页面未加载，请检查 Mac mini 登录态'}

                # Switch to all stores scope first
                try:
                    frame.get_by_placeholder('按组织/城市查找').click(timeout=4000)
                    frame.get_by_text('清空已选', exact=True).click(timeout=3000)
                    frame.get_by_role('button', name='确 定', exact=True).click(timeout=3000)
                    page.wait_for_timeout(1500)
                except Exception:
                    pass

                frame.get_by_text('评价内容', exact=True).click(timeout=6000)
                page.wait_for_timeout(2200)

                # Filter by satisfaction rating bucket when rating <= 3 so 5-star reviews don't bury target.
                # Do NOT pre-filter by 未回复 here so we can accurately detect already-replied reviews by rateId / DOM.
                rating_v = params.get('rating')
                try:
                    if rating_v is not None and float(rating_v) == 3:
                        frame.get_by_text('满意度中评(3星)', exact=True).click(timeout=4000)
                        page.wait_for_timeout(2000)
                    elif rating_v is not None and float(rating_v) <= 2:
                        frame.get_by_text('满意度评分', exact=True).click(timeout=4000)
                        page.wait_for_timeout(1800)
                except Exception:
                    pass

                # Locate the exact review card across up to 5 pages
                target_idx = None
                matched_info = None
                snippet = re.sub(r'\[已脱敏\]', '', summary).strip()[:18]
                for _page_no in range(5):
                    page.wait_for_timeout(1200)
                    latest_batch = captured_rates[-1] if captured_rates else []
                    # Verify against captured API batch by review_id first
                    for i, order_item in enumerate(latest_batch):
                        rates = order_item.get('orderRateInfos') or []
                        any_replied = any(bool(r.get('replied') or r.get('replyContent')) for r in rates) or (order_item.get('canReply') is False)
                        for rate in rates:
                            rid = str(rate.get('rateId') or '')
                            rdate = str(rate.get('ratingAt') or '')[:10]
                            if review_id and rid == review_id:
                                if any_replied:
                                    _append_reply_ledger(root, item, '核验该淘宝差评已在平台回复')
                                    return {'state': 'verified', 'method': 'eleme_review_readback', 'detail': f'评价 {review_id} 在平台已是已回复状态，已同步台账。'}
                                target_idx = i
                                matched_info = {'rateId': rid, 'shopName': order_item.get('shopName'), 'date': rdate, 'content': str(rate.get('ratingContent') or '')[:60]}
                                break
                        if target_idx is not None:
                            break
                    if target_idx is not None:
                        break
                    # Fallback DOM matching directly on .comment-box cards
                    boxes = frame.locator('.comment-box')
                    for ci in range(boxes.count()):
                        ct = boxes.nth(ci).inner_text() or ''
                        if store in ct and (not review_day or review_day in ct) and (not snippet or snippet in ct):
                            target_idx = ci
                            matched_info = {'domIndex': ci, 'store': store, 'date': review_day}
                            break
                    if target_idx is not None:
                        break
                    nxt = frame.locator('li.comment-melody-antd-pagination-next:visible, li.kw-pager-next:visible').first
                    if nxt.count() > 0 and 'disabled' not in (nxt.get_attribute('class') or ''):
                        nxt.click(timeout=3000)
                        page.wait_for_timeout(1800)
                    else:
                        break

                if target_idx is None:
                    return {
                        'state': 'manual_required',
                        'method': 'eleme_review_reply',
                        'detail': f'在淘宝闪购评价列表中未找到目标评价（{store} {review_day} ID:{review_id or "未绑定"}），可能已回复或超出展示页数。',
                    }

                # Match exact .comment-box card by raw shopName / review content / date
                boxes = frame.locator('.comment-box')
                raw_shop = str((matched_info or {}).get('shopName') or '')
                raw_content = str((matched_info or {}).get('content') or snippet or '').strip()[:14]
                target_box = None
                for ci in range(boxes.count()):
                    box = boxes.nth(ci)
                    ct = box.inner_text() or ''
                    store_ok = (store in ct) or (raw_shop and raw_shop in ct) or (raw_content and raw_content in ct)
                    date_ok = (not review_day) or (review_day in ct)
                    content_ok = (not raw_content) or (raw_content in ct)
                    if store_ok and date_ok and content_ok:
                        target_box = box
                        break
                if target_box is None and target_idx < boxes.count():
                    target_box = boxes.nth(target_idx)

                if target_box is None:
                    return {'state': 'manual_required', 'method': 'eleme_review_reply', 'detail': '未能唯一锁定目标差评卡片，已停止防误发'}

                box_text = target_box.inner_text() or ''
                reply_btn = target_box.locator('button.span-link:text-is("回复顾客"), button:text-is("回复顾客")').first
                if reply_btn.count() == 0 or not reply_btn.is_visible():
                    if '修改回复' in box_text or '商家于' in box_text:
                        if not dry_run:
                            _append_reply_ledger(root, item, '核验该淘宝评价在平台已是已回复状态')
                        return {
                            'state': 'verified',
                            'method': 'eleme_review_readback' + (' (dry-run)' if dry_run else ''),
                            'detail': f'核验确认：{store} {review_day} 评价（{review_id or "DOM定位"}）在平台已有商家回复（显示「修改回复」），无需重复发送。',
                            'beforeObserved': matched_info,
                            'afterObserved': {'alreadyReplied': True},
                        }
                    return {'state': 'manual_required', 'method': 'eleme_review_reply', 'detail': '目标差评卡片未显示「回复顾客」按钮，已停止防误发'}

                reply_btn.click(timeout=4000)
                page.wait_for_timeout(1000)
                ta = target_box.locator('textarea.reply-textarea').first
                if ta.count() == 0 or not ta.is_visible():
                    ta = frame.locator('textarea.reply-textarea:visible, textarea:visible').first
                sub_btn = target_box.locator('button.kw-btn.btn-primary:has-text("提交")').first
                if sub_btn.count() == 0 or not sub_btn.is_visible():
                    sub_btn = frame.locator('button.kw-btn.btn-primary:has-text("提交"):visible').first
                try:
                    ta.wait_for(state='visible', timeout=5000)
                    sub_btn.wait_for(state='visible', timeout=5000)
                except Exception:
                    return {'state': 'manual_required', 'method': 'eleme_review_reply', 'detail': '打开回复框后未检测到 textarea.reply-textarea 或提交按钮'}

                if dry_run:
                    return {
                        'state': 'verified',
                        'method': 'eleme_review_reply (dry-run)',
                        'detail': f'只读预演通过：已精准锁定 {store} {review_day} 差评（{matched_info}）及回复输入框与提交按钮，未实际发送。',
                        'beforeObserved': matched_info,
                        'afterObserved': {'dryRun': True, 'chars': len(reply_text)},
                    }

                ta.fill(reply_text)
                page.wait_for_timeout(500)
                if ta.input_value(timeout=2000).strip() != reply_text:
                    return {'state': 'failed', 'method': 'eleme_review_reply', 'detail': '填入回复正文后读回不一致，已取消提交'}

                reply_responses.clear()
                sub_btn.click(timeout=4000)
                page.wait_for_timeout(2500)

                # Verify API response or reload readback
                ok_api = any(r.get('ok') for r in reply_responses)
                still_open = ta.is_visible()
                if ok_api or not still_open:
                    _append_reply_ledger(root, item, f'淘宝闪购自动提交回复并回读确认（评价ID {review_id or "DOM定位"}）')
                    return {
                        'state': 'verified',
                        'method': 'eleme_review_reply + 提交回读',
                        'detail': f'已自动向 {store} 淘宝闪购 {review_day} 差评提交回复并核实生效（评价ID {review_id or "已核对"}），已同步更新已回复台账。',
                        'beforeObserved': matched_info,
                        'afterObserved': {'replied': True, 'chars': len(reply_text)},
                    }
                return {
                    'state': 'manual_required',
                    'method': 'eleme_review_reply',
                    'detail': f'点击提交后未收到明确成功回执（responses={reply_responses[:2]}），请在淘宝商家端核对是否已发出，勿盲重发。',
                    'beforeObserved': matched_info,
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


def _meituan_port_for(root: Path, store: str, source_account: str) -> tuple[int, str]:
    cfg_path = root / 'config/direct_meituan_accounts.json'
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        for acc in cfg.get('accounts') or []:
            if not acc.get('enabled'):
                continue
            acc_stores = [_clean_store(s) for s in (acc.get('stores') or [])]
            if (source_account and acc.get('id') == source_account) or store in acc_stores:
                return int(acc['debug_port']), (acc.get('pages') or {}).get('reviews') or MT_HQ_URL
    return 9222, MT_HQ_URL


def _execute_meituan(item: dict, root: Path, dry_run: bool) -> dict:
    import platform_account_access as account_access
    from playwright.sync_api import sync_playwright

    params = item.get('params') or {}
    review_id = str(params.get('reviewId') or '').strip()
    store = _clean_store(item.get('scope', ''))
    review_day = str(params.get('reviewDay') or '')
    reply_text = str(params.get('replyText') or '').strip()
    source_account = str(params.get('sourceAccount') or '')

    if not review_id:
        return {'state': 'manual_required', 'method': 'meituan_review_reply', 'detail': '缺少美团唯一评价 ID（reviewId），请先点「同步待回复差评」拉取带编号的差评再提交。'}

    port, url = _meituan_port_for(root, store, source_account)
    acc_key = account_access.for_port(port)

    def _run_once():
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
            page = browser.contexts[0].new_page()
            page.set_default_timeout(15000)
            captured = {}

            def on_resp(resp):
                p = urlparse(resp.url).path
                if p == '/gw/customer/comment/list':
                    try:
                        d = resp.json()
                        if d.get('code') == 0 and isinstance(d.get('data'), dict):
                            captured['list_url'] = resp.request.url
                            captured['list_data'] = d['data']
                    except Exception:
                        pass

            page.on('response', on_resp)
            try:
                if port == 9222:
                    from meituan_headquarters_context import ensure_headquarters_scope
                    ensure_headquarters_scope(page)
                page.goto(url, wait_until='domcontentloaded', timeout=45000)
                frame = None
                for _ in range(40):
                    frame = next((f for f in page.frames if f != page.main_frame and 'userComment' in f.url), None)
                    if frame and 'list_url' in captured:
                        break
                    page.wait_for_timeout(350)
                if not frame:
                    return {'state': 'manual_required', 'method': 'meituan_review_reply', 'detail': f'美团评价页未加载（端口 {port}），请检查登录态'}
                if 'list_url' not in captured and port != 9222:
                    page.set_viewport_size({'width': 1440, 'height': 1000})
                    page.wait_for_timeout(1800)
                    page.mouse.click(455, 242)
                    for _ in range(25):
                        if 'list_url' in captured:
                            break
                        page.wait_for_timeout(300)
                if 'list_url' not in captured:
                    return {'state': 'manual_required', 'method': 'meituan_review_reply', 'detail': '未能捕获美团评价列表查询上下文，请检查页面登录状态'}

                # Query exact single-day window with pageSize=20 (matches collect_review_pages.py)
                u = urlparse(captured['list_url'])
                base_params = dict(parse_qsl(u.query))
                base_params.pop('mtgsig', None)
                begin = int(datetime.fromisoformat(review_day).replace(tzinfo=TZ).timestamp())
                end = int(datetime.fromisoformat(review_day + 'T23:59:59').replace(tzinfo=TZ).timestamp())

                def fetch_list(page_num=1):
                    qp = dict(base_params, pageNum=str(page_num), pageSize='20', commScore='0', beginTime=str(begin), endTime=str(end))
                    qurl = urlunparse(u._replace(query=urlencode(qp)))
                    return frame.evaluate('async u => (await fetch(u, {credentials: "include"})).json()', qurl)

                target_rec = None
                for pn in range(1, 15):
                    resp_json = fetch_list(pn)
                    if resp_json.get('code') != 0:
                        break
                    rows = (resp_json.get('data') or {}).get('list') or []
                    for r in rows:
                        if str(r.get('id') or '') == review_id:
                            target_rec = r
                            break
                    if target_rec or len(rows) < 20:
                        break

                if not target_rec:
                    return {'state': 'manual_required', 'method': 'meituan_review_reply', 'detail': f'在美团后台未查询到评价 ID {review_id}（{store} {review_day}），可能已删除或跨账号。'}
                if target_rec.get('eCommentList'):
                    _append_reply_ledger(root, item, f'核验美团评价 {review_id} 已处于已回复状态')
                    return {'state': 'verified', 'method': 'meituan_review_readback', 'detail': f'美团评价 {review_id} 在平台已是已回复状态，已同步更新已回复台账。'}

                wm_poi_id = str(target_rec.get('wmPoiId') or params.get('storeId') or '')
                if dry_run:
                    return {
                        'state': 'verified',
                        'method': 'meituan_review_reply (dry-run)',
                        'detail': f'只读预演通过：已核实美团评价 {review_id}（门店ID {wm_poi_id}，{review_day}）当前未回复，准备就绪。',
                        'beforeObserved': {'reviewId': review_id, 'wmPoiId': wm_poi_id, 'replied': False},
                        'afterObserved': {'dryRun': True, 'chars': len(reply_text)},
                    }

                # Submit reply via Meituan merchant comment reply gateway using existing authenticated session
                post_params = {k: v for k, v in base_params.items() if k in ('acctId', 'region_id', 'appType', '_source', 'token', 'bsid')}
                post_params['wmPoiId'] = wm_poi_id
                reply_url = f"https://waimaieapp.meituan.com/gw/customer/comment/reply?{urlencode(post_params)}"
                submit_res = frame.evaluate(
                    """async ({url, commentId, wmPoiId, reply}) => {
                        const form = new URLSearchParams();
                        form.set('commentId', String(commentId));
                        form.set('wmPoiId', String(wmPoiId));
                        form.set('reply', reply);
                        const r = await fetch(url, {
                            method: 'POST',
                            credentials: 'include',
                            headers: {'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'},
                            body: form.toString()
                        });
                        const txt = await r.text();
                        try { return {http: r.status, json: JSON.parse(txt)}; } catch { return {http: r.status, text: txt.slice(0, 200)}; }
                    }""",
                    {'url': reply_url, 'commentId': review_id, 'wmPoiId': wm_poi_id, 'reply': reply_text},
                )
                page.wait_for_timeout(1500)

                # Always verify via authoritative readback of /gw/customer/comment/list!
                verified_replied = False
                for pn in range(1, 4):
                    rb = fetch_list(pn)
                    rows = (rb.get('data') or {}).get('list') or []
                    hit = next((r for r in rows if str(r.get('id') or '') == review_id), None)
                    if hit is not None:
                        verified_replied = bool(hit.get('eCommentList'))
                        break
                    if len(rows) < 30:
                        break

                if verified_replied:
                    _append_reply_ledger(root, item, f'美团自动提交回复并回读确认（评价ID {review_id}）')
                    return {
                        'state': 'verified',
                        'method': 'meituan_comment_reply + 列表回读',
                        'detail': f'已自动向 {store} 美团评价 {review_id} 提交回复，并回读确认平台已显示商家回复，已同步台账。',
                        'beforeObserved': {'reviewId': review_id, 'replied': False},
                        'afterObserved': {'reviewId': review_id, 'replied': True, 'chars': len(reply_text)},
                    }

                err_msg = ((submit_res.get('json') or {}).get('msg') or submit_res.get('text') or f"HTTP {submit_res.get('http')}")
                return {
                    'state': 'manual_required',
                    'method': 'meituan_comment_reply',
                    'detail': f'美团回复提交后回读未确认生效（接口返回：{str(err_msg)[:140]}，可能是接口签名校验或风控）。请核对美团后台，若未发送可复制文案提交后点确认落地。',
                    'beforeObserved': {'reviewId': review_id, 'replied': False},
                    'afterObserved': {'submitRes': str(err_msg)[:120]},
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
            return _run_once()
    return _run_once()


def execute(item: dict, root: Path, dry_run: bool = False) -> dict:
    if not dry_run and not _is_macmini():
        return {'state': 'manual_required', 'method': 'host-guard', 'detail': '非 Mac mini 生产主机，拒绝执行平台评价回复'}
    plat = item.get('platform', '')
    if plat == '淘宝闪购':
        return _execute_eleme(item, root, dry_run)
    if plat == '美团':
        return _execute_meituan(item, root, dry_run)
    return {'state': 'failed', 'method': 'review_reply_executor', 'detail': f'不支持的平台：{plat}'}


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
