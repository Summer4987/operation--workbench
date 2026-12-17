"""Scheduled re-checks and long-term store observation tasks.

Strictly read-only against local business reports: never modifies any platform
settings and never pushes to WeCom. Active watches deduplicate matching alerts
so the AI studio inbox stays clean.
"""
from datetime import date, datetime, timedelta
import json
import re
import secrets

import center
import insights as ix

WATCH_KEY = 'watches'
WATCH_EVAL_TASK = '监测结论'
WATCH_EVAL_DAILY_LIMIT = 30
UPDATE_HOUR = 8
UPDATE_MINUTE = 35
WEEKDAYS = '一二三四五六日'

KINDS = {
    'scheduled': '定期复查',
    'observe': '长期观察',
}

CATEGORIES = {
    'orders_conv': '订单与转化',
    'ticket': '单均收入',
    'profit': '订单毛利',
    'review': '差评与评价',
}

SIGNAL_TO_CATEGORY = {
    'orders': 'orders_conv',
    'conversion': 'orders_conv',
    'recap': 'orders_conv',
    'ticket': 'ticket',
    'profit': 'profit',
    'review': 'review',
}

FOCUS_METRICS = {
    'newConv': ('新客转化率', '%', 'higher', 'newConvPrev'),
    'oldConv': ('老客转化率', '%', 'higher', 'oldConvPrev'),
    'orderConv': ('整体下单率', '%', 'higher', 'orderConvPrev'),
    'orders': ('日订单量', '单', 'higher', 'ordersPrev'),
    'avgTicket': ('单均收入', '元', 'higher', 'avgTicketPrev'),
    'profit': ('订单毛利', '元', 'higher', 'profitPrev'),
    'spend': ('推广花费', '元', 'neutral', None),
    'cpc': ('单次进店成本', '元', 'lower', None),
    'negative': ('差评数', '条', 'lower', None),
}
PRE_BASELINE_DAYS = 5

CN_NUMS = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10, '十四': 14}

WATCH_PROMPT = (
    '你是「熊小小外卖」的资深 AI 经营顾问，正在「监测观察」看板里为老板生成阶段/到期监测结论。\n\n'
    '【必须严格遵守的边界】\n'
    '1. 严格只读分析：禁止调用任何工具、禁止访问外部文件/网络、禁止声称已执行任何平台修改。\n'
    '2. 数据 100% 忠实于输入 JSON：所有数字、百分比、日期必须来自下方 JSON，禁止编造；缺数据的日期如实说明，不按零算。\n'
    '3. 紧扣老板设定的「关注问题」和「判断红线」直接给明确判断（已恢复 / 仍未恢复 / 部分改善 / 需继续观察），不要套话复读。\n'
    '4. 如果观察期内有登记的线下动作，明确对比动作前后的变化，并结合同店另一平台表现排除自然客流波动。\n'
    '5. 结合新客转化、老客转化、订单量、单均收入、订单毛利和推广成本，给出下一步具体建议（结束观察 / 延长观察 / 值得线下试调哪一项）。\n\n'
    '【输出格式要求（不要使用 Markdown 标题 # 或加粗 ** 符号）】\n'
    '用空行分隔 3~4 段：\n'
    '第 1 行写简短标题：{门店} · {监测标题} · 监测结论\n'
    '核心回答：一两句话直接回答老板的关注问题与红线是否达成。\n'
    '数据拆解：汇总观察期核心指标对比上周同期、趋势走势、中途预警及另一平台对照。\n'
    '明确行动建议：下一步最具体的 1~2 项建议（如停止/保留/测试某项活动，或继续延长观察几天及新红线）。\n'
    '全文控制在 220~550 字。\n\n'
    '以下是已脱敏的真实监测数据（JSON）：\n'
)


def _r(val, digits=2):
    return None if val is None else round(val, digits)


def _pct_rate(val):
    return None if val is None else round(val * 100, 2)


def _avg(vals):
    clean = [v for v in vals if v is not None]
    return sum(clean) / len(clean) if clean else None


def _sum(vals):
    clean = [v for v in vals if v is not None]
    return sum(clean) if clean else None


def category_for_signal(signal, text=''):
    if signal in SIGNAL_TO_CATEGORY:
        return SIGNAL_TO_CATEGORY[signal]
    sample = str(text or '')
    if any(k in sample for k in ('毛利', '亏损', '负毛利', '成本')):
        return 'profit'
    if any(k in sample for k in ('差评', '评分', '评价', '投诉')):
        return 'review'
    if any(k in sample for k in ('客单', '单均', '实付')):
        return 'ticket'
    return 'orders_conv'


def infer_focus_metric(category, text=''):
    sample = str(text or '')
    if '新客' in sample:
        return 'newConv'
    if '老客' in sample:
        return 'oldConv'
    if '下单率' in sample or '转化' in sample:
        return 'orderConv'
    if category == 'profit' or '毛利' in sample:
        return 'profit'
    if category == 'ticket' or any(k in sample for k in ('客单', '单均')):
        return 'avgTicket'
    if category == 'review' or any(k in sample for k in ('差评', '评价', '评分')):
        return 'negative'
    if any(k in sample for k in ('单次进店', 'CPC', 'cpc', '进店成本')):
        return 'cpc'
    if any(k in sample for k in ('推广费', '花费', '预算')):
        return 'spend'
    return 'orders'


def parse_target_value(raw, condition='', metric='orders'):
    if raw not in (None, ''):
        num = ix.number(raw)
        if num is None:
            raise ValueError('目标参考线须为有效数字')
        return round(num, 2)
    text = str(condition or '')
    if not text:
        return None
    if metric in ('newConv', 'oldConv', 'orderConv'):
        m = re.search(r'(\d+(?:\.\d+)?)\s*%', text)
        if m:
            return round(float(m.group(1)), 2)
    m = re.search(r'(?:>=|<=|>|<|达到|恢复至|恢复到|回到|目标|高于|低于|不低于|不超过)\s*(\d+(?:\.\d+)?)', text)
    if m:
        return round(float(m.group(1)), 2)
    return None


def load(db):
    return center.read(db, WATCH_KEY, [])


def save(db, items):
    center.write(db, WATCH_KEY, items)


def match_alert(items, alert):
    """Return the active watch covering (store, platform, category), or None."""
    store = alert.get('store') or alert.get('scope')
    platform = alert.get('platform') or ''
    code = alert.get('code') or alert.get('signal') or ''
    cat = category_for_signal(code, alert.get('title', ''))
    for w in items:
        if w.get('status') == '已结束':
            continue
        if w.get('scope') != store:
            continue
        if w.get('platform') not in (platform, '双平台'):
            continue
        if w.get('category') == cat:
            return w
    return None


def record_suppressed(w, alert, stamp):
    """Merge a deduplicated alert into an active watch instead of creating an inbox task.

    Historical alerts from before the watch started or before the watch was
    created (e.g. yesterday's triggering alert re-scanned on the same day) are
    still deduplicated on the board, but do not raise a new-alert badge.
    """
    day = alert.get('day') or stamp[:10]
    created_day = (w.get('created') or stamp)[:10]
    if day < w.get('start', '') or day < created_day:
        return False
    sup = w.setdefault('suppressed', [])
    platform = alert.get('platform') or w.get('platform')
    code = alert.get('code') or ''
    for old in sup:
        if old.get('day') == day and old.get('platform') == platform and old.get('code') == code:
            if alert.get('evidence') and alert['evidence'] not in old.get('evidence', ''):
                old['evidence'] = alert['evidence']
            return False
    sup.insert(0, {
        'day': day,
        'platform': platform,
        'code': code,
        'title': alert.get('title') or '同类经营预警',
        'evidence': alert.get('evidence') or '',
        'at': stamp,
    })
    del sup[30:]
    w['needsAttention'] = True
    w['updated'] = stamp
    return True


def _day_snapshot(rows, store, platform, day):
    plats = list(ix.PLATFORMS) if platform == '双平台' else [platform]
    prev_day = ix.shift(day, -7)
    curr_rows = [rows.get((store, p, day), {}) for p in plats]
    prev_rows = [rows.get((store, p, prev_day), {}) for p in plats]

    if not any(r.get('orders') is not None for r in curr_rows):
        return None

    orders = ix.total(r.get('orders') for r in curr_rows)
    orders_prev = ix.total(r.get('orders') for r in prev_rows)
    income = ix.total(r.get('income') for r in curr_rows)
    income_prev = ix.total(r.get('income') for r in prev_rows)
    profit = ix.total(r.get('profit') for r in curr_rows)
    profit_prev = ix.total(r.get('profit') for r in prev_rows)
    spend = ix.total(r.get('spend') for r in curr_rows)
    promo_visits = ix.total(r.get('promo_visits') for r in curr_rows)
    new_orders = ix.total(r.get('new_customer_orders') for r in curr_rows)
    old_orders = ix.total(r.get('old_customer_orders') for r in curr_rows)
    negative = ix.total(r.get('negative') for r in curr_rows)

    def _rate(key, group):
        if len(group) == 1:
            return _pct_rate(group[0].get(key))
        return _r(_avg([_pct_rate(r.get(key)) for r in group]))

    wd = '周' + WEEKDAYS[date.fromisoformat(day).weekday()]
    item = {
        'day': day,
        'wd': wd,
        'orders': _r(orders, 1),
        'ordersPrev': _r(orders_prev, 1),
        'ordersPct': ix.pct(orders, orders_prev),
        'income': _r(income),
        'incomePrev': _r(income_prev),
        'incomePct': ix.pct(income, income_prev),
        'avgTicket': _r(income / orders) if (income is not None and orders) else None,
        'avgTicketPrev': _r(income_prev / orders_prev) if (income_prev is not None and orders_prev) else None,
        'orderConv': _rate('order_conversion', curr_rows),
        'orderConvPrev': _rate('order_conversion', prev_rows),
        'newConv': _rate('new_customer_order_conversion', curr_rows),
        'newConvPrev': _rate('new_customer_order_conversion', prev_rows),
        'oldConv': _rate('old_customer_order_conversion', curr_rows),
        'oldConvPrev': _rate('old_customer_order_conversion', prev_rows),
        'newOrders': _r(new_orders, 1),
        'oldOrders': _r(old_orders, 1),
        'profit': _r(profit),
        'profitPrev': _r(profit_prev),
        'spend': _r(spend),
        'cpc': _r(spend / promo_visits) if (spend is not None and promo_visits) else None,
        'negative': _r(negative, 0),
    }
    return item


def _recompute_summary(w, data_day):
    daily = w.get('daily') or []
    prev_sum = w.get('summary') or {}
    expected = int(w.get('days') or 1)
    start = w['start']
    target = w['targetDay']
    elapsed_end = min(target, data_day) if data_day else ''
    expected_so_far = 0
    if elapsed_end and elapsed_end >= start:
        expected_so_far = (date.fromisoformat(elapsed_end) - date.fromisoformat(start)).days + 1
    collected = len(daily)
    missing = max(0, expected_so_far - collected)

    orders_tot = _sum([d.get('orders') for d in daily])
    orders_prev_tot = _sum([d.get('ordersPrev') for d in daily if d.get('orders') is not None and d.get('ordersPrev') is not None])
    orders_matched_curr = _sum([d.get('orders') for d in daily if d.get('orders') is not None and d.get('ordersPrev') is not None])
    income_tot = _sum([d.get('income') for d in daily])
    income_prev_tot = _sum([d.get('incomePrev') for d in daily if d.get('income') is not None and d.get('incomePrev') is not None])
    income_matched_curr = _sum([d.get('income') for d in daily if d.get('income') is not None and d.get('incomePrev') is not None])
    profit_tot = _sum([d.get('profit') for d in daily])
    profit_prev_tot = _sum([d.get('profitPrev') for d in daily if d.get('profit') is not None and d.get('profitPrev') is not None])
    spend_tot = _sum([d.get('spend') for d in daily])

    summary = {
        'collectedDays': collected,
        'expectedDays': expected,
        'missingDays': missing,
        'lastDataDay': daily[-1]['day'] if daily else '',
        'ordersTotal': _r(orders_tot, 1),
        'ordersAvg': _r(orders_tot / collected, 1) if (orders_tot is not None and collected) else None,
        'ordersPrevAvg': _r(orders_prev_tot / sum(1 for d in daily if d.get('ordersPrev') is not None), 1)
        if (orders_prev_tot is not None and any(d.get('ordersPrev') is not None for d in daily)) else None,
        'ordersPct': ix.pct(orders_matched_curr, orders_prev_tot),
        'incomeTotal': _r(income_tot),
        'incomePct': ix.pct(income_matched_curr, income_prev_tot),
        'avgTicket': _r(income_tot / orders_tot) if (income_tot is not None and orders_tot) else None,
        'avgTicketPrev': _r(income_prev_tot / orders_prev_tot) if (income_prev_tot is not None and orders_prev_tot) else None,
        'orderConvAvg': _r(_avg([d.get('orderConv') for d in daily])),
        'orderConvPrevAvg': _r(_avg([d.get('orderConvPrev') for d in daily])),
        'newConvAvg': _r(_avg([d.get('newConv') for d in daily])),
        'newConvPrevAvg': _r(_avg([d.get('newConvPrev') for d in daily])),
        'oldConvAvg': _r(_avg([d.get('oldConv') for d in daily])),
        'oldConvPrevAvg': _r(_avg([d.get('oldConvPrev') for d in daily])),
        'profitTotal': _r(profit_tot),
        'profitPrevTotal': _r(profit_prev_tot),
        'spendTotal': _r(spend_tot),
        'cpcAvg': _r(_avg([d.get('cpc') for d in daily])),
        'negativeTotal': _r(_sum([d.get('negative') for d in daily]), 0),
        'alertDays': len({s.get('day') for s in (w.get('suppressed') or []) if s.get('day')}),
        'conclusion': prev_sum.get('conclusion', ''),
        'conclusionAt': prev_sum.get('conclusionAt', ''),
        'conclusionEngine': prev_sum.get('conclusionEngine', ''),
        'conclusionDay': prev_sum.get('conclusionDay', ''),
    }
    w['summary'] = summary


def sync_watch(w, rows, data_day, stamp, report_ready=True):
    """Backfill daily snapshots + pre-watch baseline from local rows and mark pendingEval when due."""
    start = w['start']
    days = int(w['days'])
    target = ix.shift(start, days - 1)
    w['targetDay'] = target
    w['resultDate'] = ix.shift(target, 1)
    if not w.get('focusMetric') or w['focusMetric'] not in FOCUS_METRICS:
        w['focusMetric'] = infer_focus_metric(
            w.get('category'),
            f"{w.get('title', '')} {w.get('question', '')} {w.get('condition', '')}",
        )
    # Prune any historical pre-start / pre-creation alerts that should not trigger attention badges
    created_day = (w.get('created') or '')[:10]
    old_sup = w.get('suppressed') or []
    kept_sup = [s for s in old_sup if (s.get('day') or '') >= start and (not created_day or (s.get('day') or '') >= created_day)]
    if len(kept_sup) != len(old_sup):
        w['suppressed'] = kept_sup
        if not kept_sup and w.get('status') == '观察中' and not w.get('summary', {}).get('conclusion'):
            w['needsAttention'] = False

    if data_day:
        pre_daily = []
        pre_start = ix.shift(start, -PRE_BASELINE_DAYS)
        pre_end = min(ix.shift(start, -1), data_day)
        if pre_end >= pre_start:
            cur = pre_start
            while cur <= pre_end:
                snap = _day_snapshot(rows, w['scope'], w['platform'], cur)
                if snap:
                    pre_daily.append(snap)
                cur = ix.shift(cur, 1)
        w['preDaily'] = pre_daily

        end_scan = min(target, data_day)
        daily = []
        if end_scan >= start:
            cur = start
            while cur <= end_scan:
                snap = _day_snapshot(rows, w['scope'], w['platform'], cur)
                if snap:
                    daily.append(snap)
                cur = ix.shift(cur, 1)
        w['daily'] = daily
    _recompute_summary(w, data_day)

    if w.get('status') != '已结束' and report_ready and data_day and target <= data_day:
        if w['summary'].get('conclusionDay') != target:
            w['pendingEval'] = True


def refresh(db, root, board, rows, stamp):
    """Sync all watches during center.refresh and attach suppressed alerts."""
    items = load(db)
    if not items:
        return items
    data_day = board.get('day') or ix.shift(stamp[:10], -1)
    ready = not board.get('issues')
    for w in items:
        if w.get('status') == '已结束':
            continue
        sync_watch(w, rows, data_day, stamp, report_ready=ready)
    save(db, items)
    return items


def _format_countdown(now_dt, target_dt):
    diff = int((target_dt - now_dt).total_seconds())
    if diff <= 0:
        return '等待今日日报齐后更新'
    hours, rem = divmod(diff, 3600)
    mins = rem // 60
    if hours >= 48:
        return f'约 {hours // 24} 天 {hours % 24} 小时后'
    if hours >= 1:
        return f'约 {hours} 小时 {mins} 分钟后' if mins >= 10 else f'约 {hours} 小时后'
    return f'约 {max(1, mins)} 分钟后'


def _day_label(day_str, today_str):
    if day_str == today_str:
        return '今天'
    if day_str == ix.shift(today_str, 1):
        return '明天'
    if day_str == ix.shift(today_str, 2):
        return '后天'
    return day_str[5:]


def enrich_for_view(items, stamp, board_day='', board_issues=None, root=None):
    """Return UI-ready watches with explicit next-update time, countdown, and baseline history."""
    today = stamp[:10]
    yesterday = ix.shift(today, -1)
    now_dt = datetime.fromisoformat(stamp)
    tz = now_dt.tzinfo
    data_day = board_day or ''
    has_issues = bool(board_issues)

    # Lazily backfill preDaily for pre-existing watches created before trend baseline existed
    lazy_rows = None
    if root and data_day and any('preDaily' not in x for x in items):
        scopes = sorted({x['scope'] for x in items if 'preDaily' not in x and x.get('scope') in ix.STORES})
        if scopes:
            lazy_rows, _ = ix.read(root, data_day, scopes)

    def _clock_dt(day_str):
        d = date.fromisoformat(day_str)
        return datetime(d.year, d.month, d.day, UPDATE_HOUR, UPDATE_MINUTE, tzinfo=tz)

    out = []
    for raw in items:
        w = json.loads(json.dumps(raw, ensure_ascii=False))
        if not w.get('focusMetric') or w['focusMetric'] not in FOCUS_METRICS:
            w['focusMetric'] = infer_focus_metric(
                w.get('category'),
                f"{w.get('title', '')} {w.get('question', '')} {w.get('condition', '')}",
            )
        if w.get('targetValue') is None:
            inferred_tv = parse_target_value(None, w.get('condition', ''), w['focusMetric'])
            if inferred_tv is not None:
                w['targetValue'] = inferred_tv
        if 'preDaily' not in w and lazy_rows is not None:
            pre_daily = []
            pre_start = ix.shift(w['start'], -PRE_BASELINE_DAYS)
            pre_end = min(ix.shift(w['start'], -1), data_day)
            if pre_end >= pre_start:
                cur = pre_start
                while cur <= pre_end:
                    snap = _day_snapshot(lazy_rows, w['scope'], w['platform'], cur)
                    if snap:
                        pre_daily.append(snap)
                    cur = ix.shift(cur, 1)
            w['preDaily'] = pre_daily
        w['timelineDays'] = [ix.shift(w['start'], i) for i in range(int(w.get('days') or 1))]
        target = w['targetDay']
        res_date = w.get('resultDate') or ix.shift(target, 1)
        summary = w.get('summary') or {}
        collected = summary.get('collectedDays', 0)
        expected = int(w.get('days') or 1)
        due_reached = bool(data_day and target <= data_day and not has_issues)

        if w['status'] == '已结束':
            next_label = '已结束监测'
            result_label = f"已于 {(w.get('closed') or '')[:16].replace('T', ' ')} 结束"
            countdown = ''
        elif w.get('pendingEval'):
            next_label = '正在生成结论（约 1 分钟内自动显示）'
            result_label = '即将更新结论'
            countdown = '处理中'
        elif w['status'] == '待看结论':
            next_label = f"已完成 {collected}/{expected} 天采集"
            result_label = f"结论已生成（{(summary.get('conclusionAt') or '')[5:16].replace('T', ' ')}）"
            countdown = '可查看结论'
        else:
            # Determine next business day to be collected
            next_biz_day = ix.shift(data_day, 1) if (data_day and data_day >= w['start']) else max(w['start'], yesterday)
            if next_biz_day > target:
                next_biz_day = target
            next_update_day = ix.shift(next_biz_day, 1)
            next_dt = _clock_dt(next_update_day)
            res_dt = _clock_dt(res_date)
            if next_update_day == today and (has_issues or data_day < yesterday):
                if now_dt < next_dt:
                    countdown = _format_countdown(now_dt, next_dt)
                    next_label = f"今天 {UPDATE_HOUR:02d}:{UPDATE_MINUTE:02d} 完整日报到齐后更新（{countdown}）"
                else:
                    countdown = '等待日报补齐'
                    next_label = f"等待 {yesterday[5:]} 完整日报补齐后自动更新"
            else:
                if next_dt <= now_dt:
                    next_dt = _clock_dt(ix.shift(today, 1))
                    next_update_day = ix.shift(today, 1)
                countdown = _format_countdown(now_dt, next_dt)
                next_label = f"{_day_label(next_update_day, today)} {UPDATE_HOUR:02d}:{UPDATE_MINUTE:02d} 更新 {next_biz_day[5:]} 数据（{countdown}）"

            if due_reached:
                result_label = '数据已收齐，等待自动出结论'
            else:
                res_cd = _format_countdown(now_dt, res_dt) if res_dt > now_dt else '等待日报补齐'
                kind_hint = f"查 {target[5:]} 完整数据后出结论" if w['kind'] == 'scheduled' else f"满 {expected} 天后自动出结论"
                result_label = f"{_day_label(res_date, today)} {UPDATE_HOUR:02d}:{UPDATE_MINUTE:02d}（{kind_hint}，{res_cd}）"

        w['schedule'] = {
            'nextUpdateLabel': next_label,
            'resultAtLabel': result_label,
            'countdown': countdown,
            'remainingDays': max(0, expected - collected),
            'progressText': f"已收齐 {collected}/{expected} 天" if w['kind'] == 'observe' else ('已收到目标日数据' if collected >= 1 else f"等待 {target[5:]} 日报"),
            'categoryLabel': CATEGORIES.get(w.get('category'), '订单与转化'),
            'kindLabel': KINDS.get(w.get('kind'), '长期观察'),
            'focusLabel': FOCUS_METRICS.get(w['focusMetric'], FOCUS_METRICS['orders'])[0],
        }
        w['experienceDraft'] = build_experience_draft(w)
        out.append(w)
    return out


def build_experience_draft(w):
    """Build a structured, reusable experience draft from a watch record and its conclusion."""
    s = w.get('summary') or {}
    daily = w.get('daily') or []
    cat_label = CATEGORIES.get(w.get('category'), '经营观察')
    end_day = s.get('lastDataDay') or w.get('targetDay') or w.get('start')
    lines = [
        f"适用范围：{w['scope']} · {w['platform']}（{cat_label}｜{w['title']}）",
        f"观察周期：{w['start']} 至 {end_day}（共 {len(daily)}/{w.get('days', 1)} 天）",
    ]
    if w.get('condition'):
        lines.append(f"预设目标/红线：{w['condition']}")
    actions = w.get('actions') or []
    if actions:
        act_str = '；'.join(f"{a.get('date', '')} {a.get('note', '')}".strip() for a in actions[-5:])
        lines.append(f"期间落地动作：{act_str}")
    else:
        lines.append("期间落地动作：观察期未调整店铺设置（自然观察）")
    metrics = []
    if s.get('ordersPct') is not None:
        metrics.append(f"订单同比上周同期 {s['ordersPct']:+.1f}%（{int(round(s.get('ordersPrevTotal') or 0))} → {int(round(s.get('ordersTotal') or 0))} 单）")
    if s.get('incomePct') is not None:
        metrics.append(f"收入同比 {s['incomePct']:+.1f}%")
    if s.get('convDeltaPp') is not None:
        metrics.append(f"下单率 {s['convDeltaPp']:+.2f} pp")
    if s.get('newConvDeltaPp') is not None:
        metrics.append(f"新客转化 {s['newConvDeltaPp']:+.2f} pp")
    if s.get('oldConvDeltaPp') is not None:
        metrics.append(f"老客转化 {s['oldConvDeltaPp']:+.2f} pp")
    if metrics:
        lines.append("对比结果：" + '；'.join(metrics))
    conclusion = (s.get('conclusion') or '').strip()
    if conclusion:
        core_lines = [ln.strip() for ln in conclusion.splitlines() if ln.strip() and not ln.strip().endswith('监测结论')]
        lines.append("复盘结论：" + ' '.join(core_lines)[:800])
    elif w.get('closeNote'):
        lines.append("复盘结论：" + w['closeNote'].strip()[:400])
    lines.append("适用条件与例外：复用前核对门店当前经营阶段、活动基线与平台投放状态；如有例外请补充。")
    return '\n'.join(lines)[:1800]


def _rule_conclusion(w, rows):
    s = w.get('summary') or {}
    daily = w.get('daily') or []
    head = f"{w['scope']} · {w['title']} · 监测结论"
    if not daily:
        return (
            f"{head}\n\n"
            f"核心回答：观察窗口（{w['start']} 至 {w['targetDay']}）尚无完整日报数据，暂无法下结论。\n\n"
            f"数据拆解：已等待至 {w['targetDay']}，对应报表尚未收齐，系统不按零计算。\n\n"
            f"明确行动建议：等日报补齐后点「立即出阶段结论」，或适当延长观察天数。"
        )
    parts = []
    if s.get('ordersAvg') is not None:
        pct_txt = f"（较上周同期 {s['ordersPct']:+.1f}%）" if s.get('ordersPct') is not None else ''
        parts.append(f"日均订单 {s['ordersAvg']:g} 单{pct_txt}")
    if s.get('newConvAvg') is not None:
        prev_nc = f"（上周同期 {s['newConvPrevAvg']:.2f}%）" if s.get('newConvPrevAvg') is not None else ''
        parts.append(f"新客转化率均值 {s['newConvAvg']:.2f}%{prev_nc}")
    if s.get('oldConvAvg') is not None:
        prev_oc = f"（上周同期 {s['oldConvPrevAvg']:.2f}%）" if s.get('oldConvPrevAvg') is not None else ''
        parts.append(f"老客转化率均值 {s['oldConvAvg']:.2f}%{prev_oc}")
    if s.get('orderConvAvg') is not None:
        prev_c = f"（上周 {s['orderConvPrevAvg']:.2f}%）" if s.get('orderConvPrevAvg') is not None else ''
        parts.append(f"整体下单率 {s['orderConvAvg']:.2f}%{prev_c}")
    if s.get('avgTicket') is not None:
        parts.append(f"单均收入 {s['avgTicket']:.2f} 元")
    if s.get('profitTotal') is not None:
        parts.append(f"累计订单毛利 {s['profitTotal']:.2f} 元")
    if s.get('spendTotal') is not None:
        cpc_txt = f"，单次进店 {s['cpcAvg']:.2f} 元" if s.get('cpcAvg') is not None else ''
        parts.append(f"累计推广花费 {s['spendTotal']:.2f} 元{cpc_txt}")

    # Verdict heuristic
    orders_pct = s.get('ordersPct')
    nc_diff = (s['newConvAvg'] - s['newConvPrevAvg']) if None not in (s.get('newConvAvg'), s.get('newConvPrevAvg')) else None
    if orders_pct is not None and orders_pct >= 0 and (nc_diff is None or nc_diff >= -1.0):
        verdict = f"观察期（共 {s['collectedDays']}/{s['expectedDays']} 天）核心订单与转化整体已趋稳回升"
        advice = "可维持现有策略或直接结束本次观察；如已做线下调整，可顺手沉淀为长期经验。"
    elif (orders_pct is not None and orders_pct <= -10) or (nc_diff is not None and nc_diff <= -2.0):
        verdict = f"观察期（共 {s['collectedDays']}/{s['expectedDays']} 天）核心指标仍低于上周同期，尚未明显恢复"
        advice = "建议按预设红线进入单项定向调整（一次只改一项），登记改店动作后再延长观察 3~7 天。"
    else:
        verdict = f"观察期（共 {s['collectedDays']}/{s['expectedDays']} 天）整体小幅波动，恢复尚不充分"
        advice = "建议对照另一平台与线下活动设置核查差异，再决定延长观察 2~3 天还是启动小步试调。"

    sup_n = len(w.get('suppressed') or [])
    sup_note = f" 观察期间共拦截并入 {sup_n} 条同类预警（未重复推入待办）。" if sup_n else ''
    cond_note = f" 预设判断红线：{w['condition']}。" if w.get('condition') else ''
    # Other platform cross-check
    other_note = ''
    if w['platform'] in ix.PLATFORMS and rows:
        other_p = '淘宝闪购' if w['platform'] == '美团' else '美团'
        other_snaps = [_day_snapshot(rows, w['scope'], other_p, d['day']) for d in daily]
        other_snaps = [x for x in other_snaps if x]
        if other_snaps:
            o_curr = _sum([x.get('orders') for x in other_snaps if x.get('ordersPrev') is not None])
            o_prev = _sum([x.get('ordersPrev') for x in other_snaps if x.get('ordersPrev') is not None])
            o_pct = ix.pct(o_curr, o_prev)
            if o_pct is not None:
                other_note = f" 同期{other_p}订单变化 {o_pct:+.1f}%，可供排除全店自然波动。"

    return (
        f"{head}\n\n"
        f"核心回答：{verdict}。{cond_note}\n\n"
        f"数据拆解：{'；'.join(parts)}。{sup_note}{other_note}\n\n"
        f"明确行动建议：{advice}"
    )


def evaluate_watch(db, h, root, w, rows, ai, today):
    """Generate a read-only conclusion (AI with deterministic rule fallback)."""
    ctx = {
        'today': today,
        'watch': {
            'kind': KINDS.get(w['kind'], w['kind']),
            'store': w['scope'],
            'platform': w['platform'],
            'category': CATEGORIES.get(w['category'], w['category']),
            'title': w['title'],
            'question': w['question'],
            'condition': w.get('condition', ''),
            'start': w['start'],
            'target_day': w['targetDay'],
            'expected_days': w['days'],
            'offline_actions': w.get('actions') or [],
            'suppressed_alerts': (w.get('suppressed') or [])[:10],
        },
        'summary': {k: v for k, v in (w.get('summary') or {}).items() if not k.startswith('conclusion')},
        'daily': w.get('daily') or [],
    }
    if w['platform'] in ix.PLATFORMS and w.get('daily'):
        other_p = '淘宝闪购' if w['platform'] == '美团' else '美团'
        ctx['other_platform_daily'] = [
            x for x in (_day_snapshot(rows, w['scope'], other_p, d['day']) for d in w['daily']) if x
        ]

    reply_text = ''
    engine = '本机规则'
    if ai and w.get('daily'):
        import followup_ai
        ref = f"监测结论 · {w['id']} · {w['summary'].get('lastDataDay') or today}"
        can_run = False
        job = None
        with db:
            db.execute('BEGIN IMMEDIATE')
            jobs = center.read(db, 'jobs', [])
            used = sum(j.get('day') == today and j.get('task') == WATCH_EVAL_TASK for j in jobs)
            if used < WATCH_EVAL_DAILY_LIMIT:
                job = dict(
                    id=f"{w['id']}-{secrets.token_hex(3)}",
                    ref=ref,
                    day=today,
                    provider='Codex',
                    status='分析中',
                    task=WATCH_EVAL_TASK,
                    created=h.now(),
                )
                center.write(db, 'jobs', [job] + jobs)
                can_run = True
        if can_run and job:
            prompt = WATCH_PROMPT + json.dumps(ctx, ensure_ascii=False, separators=(',', ':'))
            for provider in ('Codex', 'Antigravity'):
                ai.usage_sink = []
                try:
                    raw = followup_ai._invoke_provider(ai, provider, prompt, timeout=90)
                    cleaned = followup_ai._clean_reply(raw)
                    if len(cleaned) < 20:
                        raise ValueError('结论过短')
                    reply_text = cleaned
                    engine = provider
                    job['provider'] = provider
                    job.update(ix.metering(ai.usage_sink))
                    break
                except Exception:
                    continue
            job.update(
                status='已返回' if reply_text else '未成功',
                reply=(reply_text[:180] if reply_text else '模型暂不可用，已回落本机规则生成监测结论。'),
            )
            with db:
                db.execute('BEGIN IMMEDIATE')
                center.write(db, 'jobs', [job if j['id'] == job['id'] else j for j in center.read(db, 'jobs', [])])

    if not reply_text:
        reply_text = _rule_conclusion(w, rows)
        engine = '本机规则'
    return reply_text, engine


def process_pending(db, h, root, ai):
    """Run pending scheduled/stage watch evaluations in hub-worker. Never pushes to WeCom."""
    items = load(db)
    pending = [w for w in items if w.get('status') != '已结束' and w.get('pendingEval')]
    if not pending:
        return 0
    board = center.read(db, 'board', {})
    today = h.now()[:10]
    data_day = board.get('day') or ix.shift(today, -1)
    rows, _ = ix.read(root, data_day)
    done_count = 0
    for target_w in pending[:4]:
        # Re-sync daily snapshots before evaluating
        sync_watch(target_w, rows, data_day, h.now(), report_ready=not board.get('issues'))
        conclusion, engine = evaluate_watch(db, h, root, target_w, rows, ai, today)
        stamp = h.now()
        with db:
            db.execute('BEGIN IMMEDIATE')
            fresh = load(db)
            cur = next((x for x in fresh if x['id'] == target_w['id']), None)
            if not cur or cur.get('status') == '已结束':
                continue
            sync_watch(cur, rows, data_day, stamp, report_ready=not board.get('issues'))
            cur['summary']['conclusion'] = conclusion
            cur['summary']['conclusionAt'] = stamp
            cur['summary']['conclusionEngine'] = engine
            cur['summary']['conclusionDay'] = cur['summary'].get('lastDataDay') or data_day
            cur['pendingEval'] = False
            if cur['targetDay'] <= data_day and not board.get('issues'):
                cur['status'] = '待看结论'
            cur['needsAttention'] = True
            cur['updated'] = stamp
            save(db, fresh)
            done_count += 1
    return done_count


def suggest_from_followup(task, text, today):
    """Detect scheduling/observation intent in an owner's follow-up and build a prefill draft."""
    raw = (text or '').strip()
    if not raw or not task or task.get('scope') not in ix.STORES:
        return None
    has_intent = bool(re.search(
        r'定时|定期复查|长期观察|持续观察|持续监测|继续观察|继续监测|再观察|再监测|再盯|盯着|帮我盯|监测|观察\s*[\d一二两三四五六七八九十]+\s*天|满\s*[\d一二两三四五六七八九十]+\s*天|明天(?:再|复查)|次日(?:再|复查)|后天(?:再|复查)',
        raw,
    ))
    if not has_intent:
        return None

    platform = task.get('title', '').split(' · ')[0]
    if platform not in ix.PLATFORMS:
        platform = '双平台'
    if '淘宝' in raw and '美团' not in raw:
        platform = '淘宝闪购'
    elif '美团' in raw and '淘宝' not in raw:
        platform = '美团'
    elif '双平台' in raw:
        platform = '双平台'

    cat = category_for_signal(task.get('signal'), raw + ' ' + task.get('title', ''))

    # Parse days & kind
    days = None
    m_days = re.search(r'(?:观察|监测|跟踪|盯|满|再看|连续)\s*(\d{1,2}|十四|[一二两三四五六七八九十])\s*天', raw)
    if m_days:
        tok = m_days.group(1)
        days = int(tok) if tok.isdigit() else CN_NUMS.get(tok)
    if days is not None:
        days = max(1, min(30, days))

    if days is None and re.search(r'定时|明天再|次日再', raw):
        kind = 'scheduled'
        days = 1
        start = today
    elif days is None and '后天' in raw:
        kind = 'scheduled'
        days = 1
        start = ix.shift(today, 1)
    else:
        kind = 'scheduled' if (days == 1 and re.search(r'定时|明天|次日', raw)) else 'observe'
        days = days or 7
        # If text says "满N天", default start to observed day if within 10 days, else today
        if '满' in raw and task.get('observed') and ix.shift(today, -10) <= task['observed'] <= today:
            start = task['observed']
        else:
            start = today

    title_topic = '新客转化' if '新客' in raw else '老客转化' if '老客' in raw else '下单率' if '下单率' in raw or '转化' in raw else CATEGORIES.get(cat, '经营指标')
    title = f"{title_topic}{'次日复查' if kind == 'scheduled' else f'{days}天观察'}"
    focus_metric = infer_focus_metric(cat, raw + ' ' + task.get('title', ''))
    target_value = parse_target_value(None, raw, focus_metric)
    return {
        'kind': kind,
        'scope': task['scope'],
        'platform': platform,
        'category': cat,
        'focusMetric': focus_metric,
        'targetValue': target_value,
        'title': title,
        'question': raw[:300],
        'condition': '',
        'start': start,
        'days': days,
        'sourceTask': task['id'],
        'sourceRev': task.get('rev'),
        'sourceSha': task.get('sha', ''),
    }


def _valid_date(val, today, h):
    h.require(isinstance(val, str) and len(val) == 10, '日期格式应为 YYYY-MM-DD')
    d = date.fromisoformat(val).isoformat()
    h.require(d == val and ix.shift(today, -30) <= d <= ix.shift(today, 30), '开始日期须在今天前后 30 天内')
    return d


def action(db, b, h, root):
    """Handle owner watch actions inside a BEGIN IMMEDIATE transaction."""
    op = b['action']
    today = h.now()[:10]
    stamp = h.now()
    board = center.read(db, 'board', {})
    data_day = board.get('day') or ix.shift(today, -1)
    items = load(db)

    if op == '创建监测':
        scope = h.field(b, 'scope', 80)
        h.require(scope in ix.STORES, '请选择有效门店')
        platform = h.field(b, 'platform', 20)
        h.require(platform in (*ix.PLATFORMS, '双平台'), '请选择有效平台')
        kind = h.field(b, 'kind', 20)
        h.require(kind in KINDS, '请选择定期复查或长期观察')
        category = (b.get('category') or 'orders_conv').strip()
        h.require(category in CATEGORIES, '请选择有效问题分类')
        title = h.field(b, 'title', 100)
        question = h.field(b, 'question', 1000)
        condition = str(b.get('condition') or '').strip()[:500]
        focus_metric = (b.get('focusMetric') or '').strip() or infer_focus_metric(category, f'{title} {question} {condition}')
        h.require(focus_metric in FOCUS_METRICS, '请选择有效主观察指标')
        target_value = parse_target_value(b.get('targetValue'), condition, focus_metric)
        start = _valid_date((b.get('start') or today).strip(), today, h)
        try:
            days = int(b.get('days', 1 if kind == 'scheduled' else 7))
        except (TypeError, ValueError):
            raise ValueError('观察天数须为 1~30 的整数')
        h.require(1 <= days <= 30, '观察天数须为 1~30 天')

        for old in items:
            if (old.get('status') != '已结束' and old.get('scope') == scope
                    and old.get('platform') == platform and old.get('category') == category
                    and old.get('title') == title):
                raise ValueError('该门店已有同名监测任务，请直接到「监测观察」调节参数')

        source_task = str(b.get('sourceTask') or '').strip()[:24]
        source_title = ''
        closed_source = False
        if source_task:
            hist = h.history(db, source_task)
            if hist:
                t0 = hist[0]
                source_title = t0.get('title', '')
                if b.get('closeSource', True) and t0.get('kind') == 'task' and not h.tv.system(t0) and t0.get('status') != '已验收':
                    close_payload = {
                        'action': '关闭',
                        'id': t0['id'],
                        'rev': t0['rev'],
                        'note': f'已转入监测观察：{title}',
                    }
                    if t0.get('status') == '待验收' and t0.get('sha'):
                        close_payload['sha'] = t0['sha']
                    h.change(db, close_payload, owner=True)
                    closed_source = True

        target = ix.shift(start, days - 1)
        w = {
            'id': 'W' + secrets.token_hex(5).upper(),
            'kind': kind,
            'scope': scope,
            'platform': platform,
            'category': category,
            'focusMetric': focus_metric,
            'targetValue': target_value,
            'title': title,
            'question': question,
            'condition': condition,
            'start': start,
            'days': days,
            'targetDay': target,
            'resultDate': ix.shift(target, 1),
            'sourceTask': source_task,
            'sourceTitle': source_title,
            'status': '观察中',
            'created': stamp,
            'updated': stamp,
            'closed': '',
            'closeNote': '',
            'actions': [],
            'preDaily': [],
            'daily': [],
            'suppressed': [],
            'summary': {},
            'pendingEval': False,
            'needsAttention': False,
        }
        rows, _ = ix.read(root, data_day, [scope])
        sync_watch(w, rows, data_day, stamp, report_ready=not board.get('issues'))
        items.insert(0, w)
        save(db, items)
        return dict(w, closedSource=closed_source)

    wid = h.field(b, 'id', 24)
    w = next((x for x in items if x['id'] == wid), None)
    h.require(w is not None, '找不到对应的监测任务')

    if op == '更新监测':
        h.require(w['status'] != '已结束', '该监测任务已结束，无法修改')
        changed_window = False
        if 'title' in b and str(b['title']).strip():
            w['title'] = h.field(b, 'title', 100)
        if 'question' in b and str(b['question']).strip():
            w['question'] = h.field(b, 'question', 1000)
        if 'condition' in b:
            w['condition'] = str(b.get('condition') or '').strip()[:500]
        if 'kind' in b and b['kind']:
            h.require(b['kind'] in KINDS, '请选择有效类型')
            w['kind'] = b['kind']
        if 'category' in b and b['category']:
            h.require(b['category'] in CATEGORIES, '请选择有效问题分类')
            w['category'] = b['category']
        if 'focusMetric' in b and b['focusMetric']:
            h.require(b['focusMetric'] in FOCUS_METRICS, '请选择有效主观察指标')
            w['focusMetric'] = b['focusMetric']
        if 'targetValue' in b:
            raw_tv = b.get('targetValue')
            if raw_tv in (None, ''):
                w['targetValue'] = None
            else:
                w['targetValue'] = parse_target_value(raw_tv, '', w.get('focusMetric', 'orders'))
        if 'start' in b and str(b['start']).strip():
            new_start = _valid_date(str(b['start']).strip(), today, h)
            if new_start != w['start']:
                w['start'] = new_start
                changed_window = True
        if 'extendDays' in b and b['extendDays'] not in (None, ''):
            try:
                ext = int(b['extendDays'])
            except (TypeError, ValueError):
                raise ValueError('延长天数须为整数')
            new_days = w['days'] + ext
            h.require(1 <= new_days <= 30, '调整后总天数须在 1~30 天之间')
            w['days'] = new_days
            if new_days > 1 and w['kind'] == 'scheduled':
                w['kind'] = 'observe'
            changed_window = True
        elif 'days' in b and b['days'] not in (None, ''):
            try:
                new_days = int(b['days'])
            except (TypeError, ValueError):
                raise ValueError('观察天数须为 1~30 的整数')
            h.require(1 <= new_days <= 30, '观察天数须在 1~30 天之间')
            if new_days != w['days']:
                w['days'] = new_days
                changed_window = True
        if b.get('actionNote'):
            act_note = h.field(b, 'actionNote', 400)
            act_day = _valid_date((b.get('actionDate') or today).strip(), today, h)
            w.setdefault('actions', []).append({'date': act_day, 'note': act_note, 'at': stamp})
            w['actions'].sort(key=lambda x: (x['date'], x['at']))
        if b.get('ack'):
            w['needsAttention'] = False
        if changed_window:
            new_target = ix.shift(w['start'], w['days'] - 1)
            w['targetDay'] = new_target
            w['resultDate'] = ix.shift(new_target, 1)
            if new_target > data_day:
                w['status'] = '观察中'
                w['pendingEval'] = False
                w['needsAttention'] = False
        rows, _ = ix.read(root, data_day, [w['scope']])
        sync_watch(w, rows, data_day, stamp, report_ready=not board.get('issues'))
        w['updated'] = stamp
        save(db, items)
        return w

    if op == '立即评估监测':
        h.require(w['status'] != '已结束', '该监测任务已结束')
        h.require(bool(w.get('daily')), '还没有收到观察期内的完整日报，暂无法生成结论')
        w['pendingEval'] = True
        w['updated'] = stamp
        save(db, items)
        return w

    if op == '结束监测':
        h.require(w['status'] != '已结束', '该监测任务已结束')
        note = str(b.get('note') or '').strip()[:600]
        w['status'] = '已结束'
        w['closed'] = stamp
        w['closeNote'] = note
        w['pendingEval'] = False
        w['needsAttention'] = False
        w['updated'] = stamp
        saved_mem = None
        if b.get('saveMemory'):
            custom = str(b.get('memoryContent') or '').strip()
            content = h.field(b, 'memoryContent', 2000) if custom else build_experience_draft(w)
            saved_mem = h.change(db, {
                'action': '记忆',
                'scope': w['scope'],
                'title': ('监测结论 · ' + w['title'])[:80] + ' ' + w['id'],
                'category': '经验',
                'source': w['id'] + ' · 老板确认',
                'content': content[:2000],
            }, owner=True)
            w['memoryId'] = saved_mem['id']
        save(db, items)
        return dict(w, memory=saved_mem)

    if op == '沉淀监测经验':
        h.require(not w.get('memoryId'), '该监测任务已沉淀过经验，请在长期记忆中查看或更新')
        h.require(bool(w.get('summary', {}).get('conclusion')) or w['status'] in ('待看结论', '已结束'),
                  '请先等待或生成监测结论，再沉淀为长期经验')
        custom = str(b.get('content') or b.get('memoryContent') or '').strip()
        content = custom[:2000] if custom else build_experience_draft(w)
        h.require(bool(content), '经验内容不能为空')
        saved_mem = h.change(db, {
            'action': '记忆',
            'scope': w['scope'],
            'title': ('监测结论 · ' + w['title'])[:80] + ' ' + w['id'],
            'category': '经验',
            'source': w['id'] + ' · 老板确认',
            'content': content,
        }, owner=True)
        w['memoryId'] = saved_mem['id']
        if b.get('closeWatch') and w['status'] != '已结束':
            w['status'] = '已结束'
            w['closed'] = stamp
            w['closeNote'] = str(b.get('note') or '已复盘并沉淀为长期经验')[:600]
            w['pendingEval'] = False
        w['needsAttention'] = False
        w['updated'] = stamp
        save(db, items)
        return dict(saved_mem, watchId=w['id'])

    raise ValueError('未知监测操作')
