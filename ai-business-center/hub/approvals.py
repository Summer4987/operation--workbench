"""Unified approval queue, hard guardrails, controlled execution dispatch, readback and watch linkage.

Hard boundaries:
- Only owner web actions (owner=True) with matching fingerprint can approve, reject, confirm or rollback.
- Chat channels (WeCom/WeChat) can NEVER approve or execute platform writes.
- Every action passes deterministic guardrail validation before entering the queue.
- Every verified execution automatically attaches an action marker to (or creates) a store watch.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys

import center
import insights as ix
import watches

STORE_KEY = 'approvals'
MAX_ITEMS = 120
EXPIRE_HOURS = 24

KINDS = {
    'budget_retry': {
        'label': '推广预算失败补跑',
        'risk': '低',
        'watchDays': 1,
        'category': 'promo',
        'autoExecute': True,
        'summary': '按当日原模板目标值补跑失败门店并回读校验，不修改预算金额。',
    },
    'budget_adjust': {
        'label': '单店推广预算临时调整',
        'risk': '中',
        'watchDays': 7,
        'category': 'promo',
        'autoExecute': True,
        'summary': '调整单店餐段预算并自动回读确认，留存原预算用于一键回滚。',
    },
    'review_reply': {
        'label': '差评回复 / 申诉提交',
        'risk': '低',
        'watchDays': 3,
        'category': 'review',
        'autoExecute': True,
        'summary': '老板审核文案后受控提交并回读确认，同时同步已回复台账。',
    },
    'activity_adjust': {
        'label': '门店活动 / 券后价调整',
        'risk': '高',
        'watchDays': 7,
        'category': 'activity',
        'autoExecute': True,
        'summary': '在硬补贴红线内调整门店活动配置，落位后回读快照并开启 7 天监测观察。',
    },
}

# Hard safety limits (enforced in code, cannot be bypassed by prompts)
BUDGET_MIN_YUAN = 50
BUDGET_MAX_YUAN = 500
BUDGET_MAX_DELTA_YUAN = 100
BUDGET_MAX_DELTA_RATIO = 0.50

ACTIVITY_LIMITS = {
    '追加大券': {'unit': '元', 'min': 0.0, 'max': 10.0, 'maxDelta': 2.0},
    '新客立减': {'unit': '元', 'min': 0.0, 'max': 10.0, 'maxDelta': 2.0},
    '满减档位': {'unit': '元', 'min': 1.0, 'max': 50.0, 'maxDelta': 3.0},
    '折扣力度': {'unit': '折', 'min': 5.0, 'max': 9.9, 'maxDelta': 0.5},
}

PRIVATE_RE = re.compile(
    r'(?i)https?://|[<>\x00-\x08]|1[3-9]\d{9}|\d{15,}|密码|口令|验证码\s*[:：]?\s*\d|token|cookie|bearer|私钥|[\w.]+@[\w.]+'
)
UNSAFE_PROMISE_RE = re.compile(r'加微信|加我微|微信号|私下转账|支付宝转|微信转|直接退您|退您\s*\d+|赔您\s*\d+|赔偿\s*\d+')


def _digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def load(db):
    return center.read(db, STORE_KEY, []) or []


def save(db, items):
    center.write(db, STORE_KEY, items[:MAX_ITEMS])


def _clean_store(name):
    s = str(name or '').strip()
    return '丽泽' if s == '丽泽门店' else s.removesuffix('店')


def _is_paused_store(root, store, platform):
    if platform == '淘宝闪购':
        fleet = ix.load(root / 'outputs/eleme_bid_fleet/latest.json')
        for r in fleet.get('stores') or []:
            if _clean_store(r.get('name')) == store:
                return r.get('paused') is True or r.get('switchOn') is False
    elif platform == '美团':
        ctrl = ix.load(root / 'config/promo_budget_task_controls.json')
        for k, v in (ctrl.get('meituan') or ctrl.get('stores') or {}).items():
            if _clean_store(k) == store and isinstance(v, dict) and v.get('pausedFrom'):
                return True
    return False


def _current_budget_yuan(root, store, platform, period):
    """Read current effective budget (yuan) from today's result or overrides."""
    res = ix.load(root / f'outputs/promo_budget_result/latest_{period}.json')
    pkey = 'eleme' if platform == '淘宝闪购' else 'meituan'
    plat_doc = (res.get('platforms') or {}).get(pkey) or {}
    for item in plat_doc.get('stores') or plat_doc.get('rows') or []:
        if _clean_store(item.get('store') or item.get('name')) == store:
            for k in ('actual_budget', 'target_budget', 'budget', 'currentBudget'):
                v = item.get(k)
                if isinstance(v, (int, float)) and v > 0:
                    return int(round(v / 100)) if v > 2000 else int(round(v))
    if platform == '淘宝闪购':
        fleet = ix.load(root / 'outputs/eleme_bid_fleet/latest.json')
        for r in fleet.get('stores') or []:
            if _clean_store(r.get('name')) == store:
                for k in ('budget', 'dailyBudget', 'targetBudget'):
                    v = r.get(k)
                    if isinstance(v, (int, float)) and v > 0:
                        return int(round(v / 100)) if v > 2000 else int(round(v))
    return None


def _current_activity_snapshot(root, store, platform):
    doc = ix.load(root / 'outputs/activity_audit/latest.json')
    if not doc:
        return None
    for s in doc.get('stores') or []:
        if _clean_store(s.get('store') or s.get('name')) == store:
            ch = (s.get('platforms') or {}).get(platform)
            if ch:
                return dict(date=doc.get('date') or doc.get('configDate') or '', summary=ch.get('summary') or '', raw=ch)
    return None


def expire_stale(items, stamp):
    changed = False
    for it in items:
        if it.get('status') == '待审批' and it.get('expiresAt') and stamp > it['expiresAt']:
            it['status'] = '已过期'
            it['updated'] = stamp
            it.setdefault('auditLog', []).append({'at': stamp, 'actor': '系统', 'event': '超过24小时未审批，自动过期'})
            changed = True
    return changed


def _validate_proposal(root, b, h, today):
    kind = h.field(b, 'kind', 30)
    h.require(kind in KINDS, '不支持的执行类型')
    meta = KINDS[kind]
    scope = h.field(b, 'scope', 80)
    if kind == 'budget_retry' and scope == '全品牌':
        pass
    else:
        h.require(scope in ix.STORES, '请选择有效门店')
    platform = h.field(b, 'platform', 20)
    if kind == 'budget_retry':
        h.require(platform in (*ix.PLATFORMS, '双平台'), '请选择有效平台')
    else:
        h.require(platform in ix.PLATFORMS, '请选择美团或淘宝闪购')

    reason = h.field(b, 'reason', 600)
    h.require(not PRIVATE_RE.search(reason), '原因说明不能包含链接、隐私或凭证')
    guardrails = []
    params = {}
    before = {}
    after = {}
    rollback = {}

    if kind == 'budget_retry':
        period = h.field(b, 'period', 10)
        h.require(period in ('午餐', '晚餐'), '餐段必须为午餐或晚餐')
        result_doc = ix.load(root / f'outputs/promo_budget_result/latest_{period}.json')
        failed_map = {}
        if result_doc and str(result_doc.get('generated_at', '')).startswith(today):
            for p_label, p_key in (('美团', 'meituan'), ('淘宝闪购', 'eleme')):
                if platform not in ('双平台', p_label):
                    continue
                p_data = (result_doc.get('platforms') or {}).get(p_key) or {}
                unverified = {
                    item.get('store') for item in (p_data.get('failure_details') or [])
                    if item.get('failure_type') == 'budget_unverified'
                }
                failed = [s for s in (p_data.get('failed_stores') or []) if s and s not in unverified]
                if scope != '全品牌':
                    failed = [s for s in failed if _clean_store(s) == scope]
                if failed:
                    failed_map[p_label] = failed
        req_stores = [s.strip() for s in str(b.get('stores') or '').split(',') if s.strip()]
        if not failed_map and req_stores:
            failed_map[platform if platform != '双平台' else '美团'] = req_stores
        h.require(bool(failed_map) or b.get('allowEmptyCheck'), f'今日{period}暂无可补跑的已确认失败门店（待核实保存项受保护不自动补跑）')
        params = {'period': period, 'platform': platform, 'failedMap': failed_map}
        before = {'period': period, 'failedStores': failed_map}
        after = {'period': period, 'action': '按当日原模板目标值补跑并逐店回读校验'}
        diff_summary = f"{period}推广预算失败补跑（{platform}：" + ('；'.join(f"{k} {','.join(v)}" for k, v in failed_map.items()) or '按当日失败清单') + '）'
        title = f"{platform} · {period}预算失败补跑"
        guardrails = [
            '仅补跑失败门店，按配置跳过与待核实保存项自动排除',
            '复用 scripts/rerun_failed_budget.zsh 时间窗、每日单次与回读锁',
            '预算是覆盖设定而非累加，不重复增加花费',
        ]
        rollback = {'supported': False, 'note': '补跑仅恢复当日既定模板预算，无需反向回滚'}

    elif kind == 'budget_adjust':
        period = h.field(b, 'period', 10)
        h.require(period in ('午餐', '晚餐'), '餐段必须为午餐或晚餐')
        try:
            target = int(b.get('targetBudget'))
        except (TypeError, ValueError):
            raise ValueError('目标预算必须为整数（元）')
        h.require(BUDGET_MIN_YUAN <= target <= BUDGET_MAX_YUAN,
                  f'单店目标预算须在 {BUDGET_MIN_YUAN}～{BUDGET_MAX_YUAN} 元硬红线内')
        h.require(not _is_paused_store(root, scope, platform),
                  f'{scope}{platform}当前为主动暂停推广状态，禁止直接调高或开启预算')
        detected_before = _current_budget_yuan(root, scope, platform, period)
        raw_before = b.get('beforeBudget')
        if raw_before not in (None, ''):
            try:
                before_val = int(raw_before)
            except (TypeError, ValueError):
                raise ValueError('当前预算须为整数（元）')
        else:
            before_val = detected_before
        if before_val is not None:
            h.require(before_val != target, '目标预算与当前预算一致，无需调整')
            delta = target - before_val
            h.require(abs(delta) <= BUDGET_MAX_DELTA_YUAN,
                      f'单次预算变动 {delta:+d} 元超过 ±{BUDGET_MAX_DELTA_YUAN} 元硬红线，请拆步调整或人工操作')
            if before_val > 0:
                ratio = abs(delta) / before_val
                h.require(ratio <= BUDGET_MAX_DELTA_RATIO,
                          f'单次预算变动幅度 {ratio:.0%} 超过 ±{int(BUDGET_MAX_DELTA_RATIO*100)}% 硬红线')
            guardrails.append(f'单次变动 {delta:+d} 元（{before_val} → {target} 元），在 ±{BUDGET_MAX_DELTA_YUAN} 元与 ±50% 硬红线内')
        else:
            guardrails.append(f'目标预算 {target} 元在 {BUDGET_MIN_YUAN}～{BUDGET_MAX_YUAN} 元硬红线内（执行前自动回读基线）')
        guardrails.append('确认非主动暂停门店，执行后自动 reload 回读确认金额一致')
        params = {'period': period, 'beforeBudget': before_val, 'targetBudget': target}
        before = {'period': period, 'budgetYuan': before_val}
        after = {'period': period, 'budgetYuan': target}
        diff_summary = f"{scope}{platform}{period}预算：{before_val if before_val is not None else '现值'} 元 → {target} 元"
        title = f"{platform} · {period}预算调至 {target} 元"
        rollback = {
            'supported': before_val is not None,
            'kind': 'budget_adjust',
            'params': {'period': period, 'beforeBudget': target, 'targetBudget': before_val} if before_val is not None else {},
            'note': f'可一键发起反向审批将{period}预算恢复至 {before_val} 元' if before_val is not None else '执行前采集到原预算后支持回滚',
        }

    elif kind == 'review_reply':
        review_day = h.field(b, 'reviewDay', 10)
        h.require(bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', review_day)), '评价日期格式应为 YYYY-MM-DD')
        date.fromisoformat(review_day)
        mode = (b.get('actionMode') or '回复差评').strip()
        h.require(mode in ('回复差评', '提交申诉'), '处理方式仅限回复差评或提交申诉')
        reply_text = h.field(b, 'replyText', 300)
        h.require(15 <= len(reply_text) <= 300, '回复/申诉正文须在 15～300 字之间')
        h.require(not PRIVATE_RE.search(reply_text), '正文包含手机号、链接或隐私凭据，已拦截')
        h.require(not UNSAFE_PROMISE_RE.search(reply_text), '正文包含私下加微信、转账或现金赔偿承诺，已拦截')
        review_summary = str(b.get('reviewSummary') or '').strip()[:200]
        h.require(not PRIVATE_RE.search(review_summary), '评价摘要不能包含顾客隐私信息')
        params = {'reviewDay': review_day, 'actionMode': mode, 'replyText': reply_text, 'reviewSummary': review_summary}
        before = {'reviewDay': review_day, 'status': '待回复/待申诉', 'summary': review_summary}
        after = {'actionMode': mode, 'replyText': reply_text}
        diff_summary = f"{scope}{platform}（{review_day}）{mode}：{reply_text[:48]}{'…' if len(reply_text) > 48 else ''}"
        title = f"{platform} · {review_day} {mode}"
        guardrails = [
            f'字数 {len(reply_text)} 字（15～300 字合规），零资金变动风险',
            '已通过隐私/电话/私下转账与现金赔偿承诺敏感词拦截',
            '提交后自动回读页面状态并同步写入已回复台账',
        ]
        rollback = {'supported': False, 'note': '平台评价回复/申诉提交后不可撤回，批准前请核对正文'}

    elif kind == 'activity_adjust':
        act_type = h.field(b, 'activityType', 20)
        h.require(act_type in ACTIVITY_LIMITS, f'活动类型仅支持：{"、".join(ACTIVITY_LIMITS)}')
        lim = ACTIVITY_LIMITS[act_type]
        try:
            before_val = round(float(b.get('beforeValue')), 2)
            after_val = round(float(b.get('afterValue')), 2)
        except (TypeError, ValueError):
            raise ValueError('变更前与变更后数值须为有效数字')
        h.require(lim['min'] <= after_val <= lim['max'],
                  f"{act_type}目标值须在 {lim['min']}～{lim['max']}{lim['unit']} 硬红线内")
        delta = round(after_val - before_val, 2)
        h.require(delta != 0, '变更前后数值相同，无需调整')
        h.require(abs(delta) <= lim['maxDelta'],
                  f"{act_type}单次变动 {delta:+.2f}{lim['unit']} 超过 ±{lim['maxDelta']}{lim['unit']} 硬红线，已拦截")
        act_note = str(b.get('activityNote') or '').strip()[:200]
        h.require(not PRIVATE_RE.search(act_note), '活动说明不能包含敏感信息')
        snap = _current_activity_snapshot(root, scope, platform)
        params = {
            'activityType': act_type, 'beforeValue': before_val, 'afterValue': after_val,
            'unit': lim['unit'], 'activityNote': act_note,
        }
        before = {'activityType': act_type, 'value': before_val, 'unit': lim['unit'], 'auditDate': snap['date'] if snap else ''}
        after = {'activityType': act_type, 'value': after_val, 'unit': lim['unit'], 'note': act_note}
        diff_summary = f"{scope}{platform} {act_type}：{before_val:g}{lim['unit']} → {after_val:g}{lim['unit']}（{delta:+.2f}{lim['unit']}）"
        title = f"{platform} · {act_type} {before_val:g}→{after_val:g}{lim['unit']}"
        guardrails = [
            f"{act_type}单次变动 {delta:+.2f}{lim['unit']}，在 ±{lim['maxDelta']}{lim['unit']} 补贴硬红线内",
            f"目标值 {after_val:g}{lim['unit']} 符合 {lim['min']}～{lim['max']}{lim['unit']} 安全区间",
            '留存变更前快照支持一键反向回滚，落地后自动开启 7 天监测观察',
        ]
        rollback = {
            'supported': True,
            'kind': 'activity_adjust',
            'params': {'activityType': act_type, 'beforeValue': after_val, 'afterValue': before_val, 'activityNote': '回滚至调整前配置'},
            'note': f"可一键发起反向审批将{act_type}恢复至 {before_val:g}{lim['unit']}",
        }

    return dict(
        kind=kind,
        kindLabel=meta['label'],
        riskLevel=meta['risk'],
        scope=scope,
        platform=platform,
        title=title,
        reason=reason,
        params=params,
        before=before,
        after=after,
        diffSummary=diff_summary,
        guardrails=guardrails,
        rollbackPlan=rollback,
        watchDays=meta['watchDays'],
        watchCategory=meta['category'],
    )


def _record_review_reply_ledger(root, item, stamp, note):
    """Append a verified review reply entry to data/review_reply_records.json so it deducts from pending reviews."""
    try:
        path = root / 'data/review_reply_records.json'
        payload = ix.load(path) if path.is_file() else {}
        if not isinstance(payload, dict):
            payload = {}
        recs = payload.get('records')
        if not isinstance(recs, list):
            recs = []
        params = item.get('params') or {}
        rec = {
            'recorded_at': stamp[:19].replace('T', ' '),
            'status': 'replied',
            'store': item['scope'],
            'date': params.get('reviewDay', stamp[:10]),
            'platform': item['platform'],
            'negative_count': 1,
            'operator': '老板（审批执行 ' + item['id'] + '）',
            'note': (params.get('actionMode', '回复差评') + '：' + note)[:200],
            'evidence_url': '',
            'evidence_path': '',
        }
        recs.append(rec)
        payload['updated_at'] = rec['recorded_at']
        payload['records'] = recs
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except OSError:
        pass


def _attach_to_watch(db, h, root, item, stamp):
    """Link a verified execution to an active watch (adding an action marker) or create a new watch."""
    if item.get('watchId') or item['scope'] not in ix.STORES:
        return item.get('watchId')
    today = stamp[:10]
    wlist = watches.load(db)
    target_w = next(
        (w for w in wlist
         if w.get('status') != '已结束' and w.get('scope') == item['scope']
         and (w.get('platform') == item['platform'] or w.get('platform') == '双平台')),
        None,
    )
    action_note = f"[受控执行 {item['id']}] {item['diffSummary']}"
    if target_w:
        target_w.setdefault('actions', []).append({'date': today, 'note': action_note[:400], 'at': stamp, 'approvalId': item['id']})
        target_w['actions'].sort(key=lambda x: (x['date'], x['at']))
        target_w['updated'] = stamp
        watches.save(db, wlist)
        item['watchId'] = target_w['id']
        item.setdefault('auditLog', []).append({'at': stamp, 'actor': '系统', 'event': f"已自动在监测观察 {target_w['id']} 标出动作生效锚点"})
        return target_w['id']

    # Create a fresh watch automatically for post-execution tracking
    days = int(item.get('watchDays') or 7)
    cat = item.get('watchCategory') or 'orders_conv'
    if cat not in watches.CATEGORIES:
        cat = 'orders_conv'
    created = watches.action(db, {
        'action': '创建监测',
        'kind': 'scheduled' if days == 1 else 'observe',
        'scope': item['scope'],
        'platform': item['platform'] if item['platform'] in (*ix.PLATFORMS, '双平台') else '双平台',
        'category': cat,
        'title': f"执行跟踪 · {item['title']}"[:95],
        'question': f"跟踪受控执行 {item['id']}（{item['diffSummary']}）落地后的实际经营变化。原因：{item['reason'][:200]}",
        'condition': item['rollbackPlan'].get('note', ''),
        'start': today,
        'days': days,
        'sourceTask': item.get('sourceTask', ''),
        'closeSource': False,
    }, h, root)
    # Stamp the initial action marker onto the new watch
    wlist2 = watches.load(db)
    nw = next((w for w in wlist2 if w['id'] == created['id']), None)
    if nw:
        nw.setdefault('actions', []).append({'date': today, 'note': action_note[:400], 'at': stamp, 'approvalId': item['id']})
        watches.save(db, wlist2)
    item['watchId'] = created['id']
    item.setdefault('auditLog', []).append({'at': stamp, 'actor': '系统', 'event': f"已自动创建 {days} 天监测观察 {created['id']} 跟踪执行效果"})
    return created['id']


def action(db, b, h, owner, root):
    """Handle approval queue operations inside a BEGIN IMMEDIATE transaction."""
    op = b['action']
    stamp = h.now()
    today = stamp[:10]
    items = load(db)
    expire_stale(items, stamp)

    if op == '审批列表':
        return view(db, stamp)

    if op == '提交审批':
        proposal = _validate_proposal(root, b, h, today)
        proposer = '老板' if owner else h.field(b, 'actor', 60)
        source_task = str(b.get('sourceTask') or '').strip()[:24]
        fp_core = {
            'kind': proposal['kind'], 'scope': proposal['scope'], 'platform': proposal['platform'],
            'params': proposal['params'], 'before': proposal['before'],
        }
        fp = _digest(fp_core)
        for old in items:
            if old.get('status') in ('待审批', '已批准待执行', '执行中') and old.get('fingerprint') == fp:
                save(db, items)
                return old
        expires = (datetime.fromisoformat(stamp) + timedelta(hours=EXPIRE_HOURS)).isoformat(timespec='seconds')
        item = dict(
            id='A' + secrets.token_hex(5).upper(),
            status='待审批',
            created=stamp,
            updated=stamp,
            expiresAt=expires,
            proposer=proposer,
            sourceTask=source_task,
            fingerprint=fp,
            approvedAt='',
            approvedBy='',
            executedAt='',
            readback={},
            watchId='',
            rollbackOf=str(b.get('rollbackOf') or '').strip()[:24],
            auditLog=[{'at': stamp, 'actor': proposer, 'event': f"发起审批：{proposal['diffSummary']}"}],
            **proposal,
        )
        items.insert(0, item)
        save(db, items)
        center.write(db, 'director-dirty', True)
        return item

    # Every state transition below is strictly owner-only on the authenticated web workbench.
    h.require(owner, '仅限老板在网页工作台操作审批单')
    aid = h.field(b, 'id', 24)
    item = next((x for x in items if x['id'] == aid), None)
    h.require(item is not None, '找不到对应的审批单')

    if op == '批准执行':
        h.require(item['status'] == '待审批', f"当前状态为「{item['status']}」，无法批准")
        h.require(not item.get('expiresAt') or stamp <= item['expiresAt'], '该审批单已超过 24 小时过期，请重新发起')
        h.require(b.get('fingerprint') == item['fingerprint'], '审批单内容已变更，请刷新后核对再批准')
        if item['kind'] == 'review_reply' and b.get('replyText') and b['replyText'].strip() != item['params'].get('replyText'):
            new_text = h.field(b, 'replyText', 300)
            h.require(15 <= len(new_text) <= 300, '回复/申诉正文须在 15～300 字之间')
            h.require(not PRIVATE_RE.search(new_text), '正文包含隐私凭据，已拦截')
            h.require(not UNSAFE_PROMISE_RE.search(new_text), '正文包含不安全承诺，已拦截')
            item['params']['replyText'] = new_text
            item['after']['replyText'] = new_text
            item['diffSummary'] = f"{item['scope']}{item['platform']}（{item['params']['reviewDay']}）{item['params']['actionMode']}：{new_text[:48]}{'…' if len(new_text) > 48 else ''}"
            item['fingerprint'] = _digest({
                'kind': item['kind'], 'scope': item['scope'], 'platform': item['platform'],
                'params': item['params'], 'before': item['before'],
            })
        note = str(b.get('note') or '').strip()[:300]
        item['status'] = '已批准待执行'
        item['approvedAt'] = stamp
        item['approvedBy'] = '老板'
        item['updated'] = stamp
        item.setdefault('auditLog', []).append({'at': stamp, 'actor': '老板', 'event': '网页工作台批准执行' + (f'（{note}）' if note else '')})
        save(db, items)
        center.write(db, 'director-dirty', True)
        return item

    if op == '驳回审批':
        h.require(item['status'] in ('待审批', '已批准待执行'), f"当前状态为「{item['status']}」，无法驳回")
        note = str(b.get('note') or '暂不执行').strip()[:300]
        item['status'] = '已驳回'
        item['updated'] = stamp
        item.setdefault('auditLog', []).append({'at': stamp, 'actor': '老板', 'event': f'驳回：{note}'})
        save(db, items)
        center.write(db, 'director-dirty', True)
        return item

    if op == '确认已落地':
        h.require(item['status'] in ('待人工核实', '已批准·待受控落位', '执行失败'), f"当前状态为「{item['status']}」，无需人工确认落地")
        note = str(b.get('note') or '老板已在平台完成并确认生效').strip()[:300]
        item['status'] = '已核实生效'
        item['executedAt'] = item.get('executedAt') or stamp
        item['updated'] = stamp
        item['readback'] = dict(item.get('readback') or {}, verified=True, method='老板确认落地', detail=note, verifiedAt=stamp)
        if item.get('kind') == 'review_reply':
            _record_review_reply_ledger(root, item, stamp, note)
        item.setdefault('auditLog', []).append({'at': stamp, 'actor': '老板', 'event': f'确认已落地生效：{note}'})
        _attach_to_watch(db, h, root, item, stamp)
        save(db, items)
        center.write(db, 'director-dirty', True)
        return item

    if op == '发起回滚':
        h.require(item['status'] == '已核实生效', '仅已核实生效的审批单可发起回滚')
        rb = item.get('rollbackPlan') or {}
        h.require(rb.get('supported') and rb.get('kind') and rb.get('params'), '该动作不支持自动反向回滚，请在平台手动核对')
        req = {
            'action': '提交审批',
            'kind': rb['kind'],
            'scope': item['scope'],
            'platform': item['platform'],
            'reason': f"回滚审批单 {item['id']}（{item['diffSummary']}）",
            'sourceTask': item.get('sourceTask', ''),
            'rollbackOf': item['id'],
            **rb['params'],
        }
        rb_item = action(db, req, h, owner=True, root=root)
        # Reload items after recursive insert and log linkage on original
        fresh = load(db)
        orig = next((x for x in fresh if x['id'] == aid), None)
        if orig:
            orig.setdefault('auditLog', []).append({'at': stamp, 'actor': '老板', 'event': f"已发起回滚审批单 {rb_item['id']}"})
            orig['rollbackId'] = rb_item['id']
            orig['updated'] = stamp
            save(db, fresh)
        return rb_item

    raise ValueError('未知审批操作')


def process_queue(db, h, root, runner=None):
    """Consume approved actions serially in hub-worker, execute via controlled runner, verify readback and link watches."""
    stamp = h.now()
    with db:
        db.execute('BEGIN IMMEDIATE')
        items = load(db)
        changed = expire_stale(items, stamp)
        target = next((x for x in reversed(items) if x.get('status') == '已批准待执行'), None)
        if target:
            target['status'] = '执行中'
            target['updated'] = stamp
            target.setdefault('auditLog', []).append({'at': stamp, 'actor': '受控执行器', 'event': '开始受控执行与回读校验'})
            changed = True
        if changed:
            save(db, items)
    if not target:
        return 0

    exec_script = Path(__file__).resolve().parents[2] / 'scripts/execute_approved_action.py'
    try:
        if runner is not None:
            res = runner(target, root)
        else:
            proc = subprocess.run(
                [sys.executable, str(exec_script), '--runtime-root', str(root)],
                input=json.dumps(target, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=240,
            )
            raw_out = (proc.stdout or '').strip()
            res = json.loads(raw_out.splitlines()[-1]) if raw_out else {'state': 'failed', 'detail': (proc.stderr or '执行器无返回')[:300]}
    except Exception as exc:
        res = {'state': 'failed', 'detail': f'执行异常：{str(exc)[:240]}'}

    done_at = h.now()
    state = res.get('state') or 'failed'
    detail = str(res.get('detail') or '')[:500]
    with db:
        db.execute('BEGIN IMMEDIATE')
        fresh = load(db)
        cur = next((x for x in fresh if x['id'] == target['id']), None)
        if not cur:
            return 0
        cur['executedAt'] = done_at
        cur['updated'] = done_at
        cur['readback'] = {
            'verified': state == 'verified',
            'state': state,
            'detail': detail,
            'method': res.get('method', ''),
            'beforeObserved': res.get('beforeObserved'),
            'afterObserved': res.get('afterObserved'),
            'verifiedAt': done_at,
        }
        if state == 'verified':
            cur['status'] = '已核实生效'
            cur.setdefault('auditLog', []).append({'at': done_at, 'actor': '受控执行器', 'event': f'执行并回读确认生效：{detail}'})
            if cur.get('kind') == 'budget_adjust' and res.get('beforeObserved') is not None and not cur.get('rollbackPlan', {}).get('supported'):
                cur['rollbackPlan'] = {
                    'supported': True,
                    'kind': 'budget_adjust',
                    'params': {'period': cur['params']['period'], 'beforeBudget': cur['params']['targetBudget'], 'targetBudget': res['beforeObserved']},
                    'note': f"可一键发起反向审批恢复至执行前预算 {res['beforeObserved']} 元",
                }
            _attach_to_watch(db, h, root, cur, done_at)
        elif state in ('manual_confirm_ready', 'manual_required'):
            cur['status'] = '已批准·待受控落位' if state == 'manual_confirm_ready' else '待人工核实'
            cur.setdefault('auditLog', []).append({'at': done_at, 'actor': '受控执行器', 'event': f'需人工核实/落位：{detail}'})
        else:
            cur['status'] = '执行失败'
            cur.setdefault('auditLog', []).append({'at': done_at, 'actor': '受控执行器', 'event': f'执行未通过：{detail}'})
        save(db, fresh)
        center.write(db, 'director-dirty', True)
    return 1


def view(db, stamp):
    items = load(db)
    pending = sum(1 for x in items if x.get('status') == '待审批' and (not x.get('expiresAt') or stamp <= x['expiresAt']))
    running = sum(1 for x in items if x.get('status') in ('已批准待执行', '执行中'))
    verified = sum(1 for x in items if x.get('status') == '已核实生效')
    manual = sum(1 for x in items if x.get('status') in ('待人工核实', '已批准·待受控落位'))
    return dict(
        items=items,
        pending=pending,
        running=running,
        verified=verified,
        manual=manual,
        limits=dict(
            budgetMin=BUDGET_MIN_YUAN,
            budgetMax=BUDGET_MAX_YUAN,
            budgetMaxDelta=BUDGET_MAX_DELTA_YUAN,
            activity=ACTIVITY_LIMITS,
        ),
    )
