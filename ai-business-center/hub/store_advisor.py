"""Read-only 14-day joint store trend (orders x promo ROI x activity) & improvement plans.
Never modifies any platform ads, bids, or activities. All suggestions require owner confirmation.
"""
from collections import defaultdict
from datetime import date
import re

import activity_audit
import insights as ix

STAGES = ('常规经营', '新店爬坡', '冲量期')
STAGE_RULES = {
    '常规经营': '优先级：① 守住推广后净毛利底线 → ② 稳住/拉升订单量 → ③ 提升推广 ROI 与活动费效',
    '新店爬坡': '允许短期让利换单量 · 优先级：① 拉升新客进店与起量 → ② 稳住下单转化率 → ③ 控获客成本与补贴结构不失控',
    '冲量期': '允许短期让利换单量 · 优先级：① 放量冲单与转化效率 → ② 控单次进店成本与补贴边际 → ③ 守住阶段止损红线',
}


def _r(val, digits=2):
    return None if val is None else round(val, digits)


def _avg(vals, digits=4):
    clean = [v for v in vals if v is not None]
    return round(sum(clean) / len(clean), digits) if clean else None


def _sum(vals):
    clean = [v for v in vals if v is not None]
    return round(sum(clean), 2) if clean else None


def _weighted_roi(items):
    num = den = 0.0
    for it in items:
        s, r = it.get('spend'), it.get('roi')
        if s is not None and r is not None and s > 0:
            num += s * r
            den += s
    return round(num / den, 2) if den > 0 else None


def _clean_store(name):
    if not name:
        return ''
    name = name.strip()
    return '丽泽' if name == '丽泽门店' else name.removesuffix('店')


def detect_paused_from_memories(records, today=None):
    """Extract active owner-confirmed paused-promotion notes from hub memories."""
    paused = {}
    for m in records or []:
        if m.get('kind') != 'memory' or m.get('status') != '有效':
            continue
        if today and m.get('expires') and m['expires'] < today:
            continue
        text = f"{m.get('title', '')} {m.get('content', '')}"
        if not re.search(r'(主动暂停|暂停推广|人工暂停)', text):
            continue
        if '恢复' in text and '待老板通知恢复' not in text and '暂不' not in text and '暂停期间' not in text:
            # Skip memories that only announce restoration
            if not re.search(r'(主动暂停|暂停期间|跳过)', text):
                continue
        plats = []
        if '美团' in text and '仅限淘宝' not in text:
            plats.append('美团')
        if ('淘宝' in text or '闪购' in text or '饿了么' in text) and '仅限美团' not in text:
            plats.append('淘宝闪购')
        if not plats:
            plats = list(ix.PLATFORMS)
        scope_text = f"{m.get('scope', '')} {text}"
        matched_stores = [s for s in ix.STORES if s in scope_text]
        note = f"依据有效记忆 {m.get('id', '')}：老板主动暂停推广"
        for s in matched_stores:
            for p in plats:
                paused[(s, p)] = note
    return paused


def detect_closed_platforms(records, today=None):
    """Extract active owner-confirmed single-platform temporary closure notes for today."""
    closed = {}
    if not today:
        return closed
    y, m, d = [int(x) for x in today.split('-')]
    day_pats = [
        today,
        f'{m}月{d}日',
        f'{m}月{d:02d}日',
        f'{d}日',
    ]
    for rec in records or []:
        if rec.get('kind') != 'memory' or rec.get('status') != '有效':
            continue
        if rec.get('expires') and rec['expires'] < today:
            continue
        text = f"{rec.get('title', '')} {rec.get('content', '')}"
        if '停业' not in text and '休店' not in text and '关店' not in text:
            continue
        # Match today's date explicitly (e.g., "2026年12月15日、16日")
        if not any(pat in text for pat in day_pats):
            continue
        plats = []
        if '美团' in text and '仅限淘宝' not in text:
            plats.append('美团')
        if ('淘宝' in text or '闪购' in text or '饿了么' in text) and '仅限美团' not in text:
            plats.append('淘宝闪购')
        if not plats:
            plats = list(ix.PLATFORMS)
        scope_text = f"{rec.get('scope', '')} {text}"
        for s in ix.STORES:
            if s in scope_text:
                for p in plats:
                    closed[(s, p)] = f"依据记忆 {rec.get('id', '')}：当日停业"
    return closed


def _load_bid_reviews(root, day):
    """Load recent 14 days of bid_ai lunch/dinner reviews for per-meal pacing evidence."""
    by_day = defaultdict(list)  # (store, platform, day) -> [event strings]
    summary = defaultdict(lambda: {
        'lunch_days': 0, 'lunch_lag': 0, 'lunch_fast': 0, 'lunch_gaps': [],
        'dinner_days': 0, 'dinner_lag': 0, 'dinner_fast': 0, 'dinner_gaps': [],
        'exhausted': 0, 'capped_lag': 0, 'no_growth': 0, 'paused_days': 0, 'flags': defaultdict(int),
    })
    folder = root / 'outputs/bid_ai'
    if not folder.exists():
        return by_day, {}
    recent7 = set(ix.shift(day, -i) for i in range(7))
    for i in range(14):
        d = ix.shift(day, -i)
        lunch_doc = ix.load(folder / f'{d}-lunch-review.json')
        dinner_doc = ix.load(folder / f'{d}-dinner-review.json')
        lunch_rows = lunch_doc.get('rows') if isinstance(lunch_doc.get('rows'), dict) else {}
        dinner_rows = dinner_doc.get('rows') if isinstance(dinner_doc.get('rows'), dict) else {}
        for meal, rows_map, meal_cn in (('lunch', lunch_rows, '午餐'), ('dinner', dinner_rows, '晚餐')):
            for key, r in rows_map.items():
                if not isinstance(r, dict):
                    continue
                if key.startswith('mt:'):
                    p = '美团'
                elif key.startswith('el:'):
                    p = '淘宝闪购'
                else:
                    continue
                s = _clean_store(r.get('name', ''))
                if s not in ix.STORES:
                    continue
                snap = r.get('lastSnapshot')
                if not isinstance(snap, list) or len(snap) < 2:
                    continue
                spend, plan = ix.number(snap[0]), ix.number(snap[1])
                flags = [f for f in (r.get('flags') or []) if f in ('封顶落后', '连续读数不增', '多次反向', '加价后缺口扩大')]
                exhausted = bool(r.get('fundsExhausted'))
                paused = bool(r.get('paused'))
                gap_yuan = None
                if meal == 'dinner' and key in lunch_rows:
                    lsnap = lunch_rows[key].get('lastSnapshot')
                    if isinstance(lsnap, list) and len(lsnap) >= 2:
                        ls, lp = ix.number(lsnap[0]), ix.number(lsnap[1])
                        if None not in (spend, plan, ls, lp) and plan > lp:
                            gap_yuan = round(((spend - ls) - (plan - lp)) / 100.0, 2)
                elif meal == 'lunch' and None not in (spend, plan) and plan > 0:
                    gap_yuan = round((spend - plan) / 100.0, 2)

                if exhausted:
                    by_day[(s, p, d)].append(f'{meal_cn}推广余额耗尽')
                elif '封顶落后' in flags:
                    by_day[(s, p, d)].append(f'{meal_cn}推广封顶落后')
                elif '连续读数不增' in flags:
                    by_day[(s, p, d)].append(f'{meal_cn}推广读数停滞')
                elif gap_yuan is not None and gap_yuan <= -15:
                    by_day[(s, p, d)].append(f'{meal_cn}少花{abs(gap_yuan):.0f}元')
                elif gap_yuan is not None and gap_yuan >= 15:
                    by_day[(s, p, d)].append(f'{meal_cn}超花{gap_yuan:.0f}元')

                if d in recent7:
                    st = summary[(s, p)]
                    if paused:
                        st['paused_days'] += 1
                        continue
                    if exhausted:
                        st['exhausted'] += 1
                    for f in flags:
                        st['flags'][f] += 1
                        if f == '封顶落后':
                            st['capped_lag'] += 1
                        if f == '连续读数不增':
                            st['no_growth'] += 1
                    if gap_yuan is not None:
                        st[f'{meal}_days'] += 1
                        st[f'{meal}_gaps'].append(gap_yuan)
                        if gap_yuan <= -5:
                            st[f'{meal}_lag'] += 1
                        elif gap_yuan >= 5:
                            st[f'{meal}_fast'] += 1

    clean_summary = {}
    for k, st in summary.items():
        clean_summary[k] = {
            'lunchDays': st['lunch_days'],
            'lunchLag': st['lunch_lag'],
            'lunchFast': st['lunch_fast'],
            'lunchGapAvg': _avg(st['lunch_gaps'], 1),
            'dinnerDays': st['dinner_days'],
            'dinnerLag': st['dinner_lag'],
            'dinnerFast': st['dinner_fast'],
            'dinnerGapAvg': _avg(st['dinner_gaps'], 1),
            'exhausted': st['exhausted'],
            'cappedLag': st['capped_lag'],
            'noGrowth': st['no_growth'],
            'pausedDays': st['paused_days'],
            'flags': dict(st['flags']),
        }
    return by_day, clean_summary


def _load_activity_history(root, day):
    """Load up to 14 days of read-only activity snapshots and latest cross-store rankings."""
    daily = {}  # (store, platform, day) -> {cost, rate, avgCost, diffs}
    latest_doc = activity_audit.load_latest(root)
    latest_rows = {}
    for i in range(14):
        d = ix.shift(day, -i)
        doc = activity_audit.load_day(root, d)
        if not doc and latest_doc.get('date') == d:
            doc = latest_doc
        if not doc:
            continue
        for r in doc.get('rows', []):
            s, p = _clean_store(r.get('store', '')), r.get('platform')
            if s not in ix.STORES or p not in ix.PLATFORMS:
                continue
            perf = r.get('performance') if isinstance(r.get('performance'), dict) else {}
            diffs = [
                f"{x.get('activity')}({x.get('before')}→{x.get('after')})"
                for x in (r.get('diff') or []) if x.get('activity')
            ]
            daily[(s, p, d)] = {
                'cost': ix.number(perf.get('merchant_cost')),
                'rate': ix.number(perf.get('activity_rate')),
                'avgCost': ix.number(perf.get('avg_merchant_cost')),
                'diffs': diffs[:3],
            }

    # Cross-store context from latest snapshot
    mt_topups = []
    ele_extras = []
    for r in (latest_doc.get('rows') or []):
        s, p = _clean_store(r.get('store', '')), r.get('platform')
        if s not in ix.STORES or p not in ix.PLATFORMS:
            continue
        cfgs = r.get('configs') or {}
        perf = r.get('performance') if isinstance(r.get('performance'), dict) else None
        pv = cfgs.get('platform_voucher') if isinstance(cfgs.get('platform_voucher'), dict) else {}
        pve = cfgs.get('platform_voucher_extra') if isinstance(cfgs.get('platform_voucher_extra'), dict) else {}
        topup = ix.number(pv.get('topup'))
        new_topup = ix.number(pv.get('new_customer_topup'))
        ele_extra = ix.number(pve.get('max_total_amount'))
        ele_smart = ix.number(pve.get('smart_max'))
        ele_new = ix.number(pve.get('new_customer_extra'))
        if p == '美团' and topup is not None:
            mt_topups.append((topup, s))
        if p == '淘宝闪购' and ele_extra is not None:
            ele_extras.append((ele_extra, s))
        missing = []
        if not cfgs.get('manjian'):
            missing.append('满减')
        if not cfgs.get('delivery_discount'):
            missing.append('减配送费')
        latest_rows[(s, p)] = {
            'date': latest_doc.get('date'),
            'configDate': latest_doc.get('config_date'),
            'status': r.get('status'),
            'source': r.get('source'),
            'missing': missing,
            'expiring': [
                {
                    'level': e.get('level'),
                    'activity': e.get('activity'),
                    'endDate': e.get('end_date'),
                    'daysLeft': e.get('days_left'),
                }
                for e in (r.get('expiring_soon') or [])[:4]
            ],
            'diffs': [
                {'activity': x.get('activity'), 'before': x.get('before'), 'after': x.get('after')}
                for x in (r.get('diff') or [])[:4]
            ],
            'topup': topup,
            'newTopup': new_topup,
            'hasNewCustomer': bool(cfgs.get('new_customer')) or bool(new_topup) or bool(ele_new),
            'eleExtra': ele_extra,
            'eleSmartMax': ele_smart,
            'eleNewExtra': ele_new,
            'eleExtraSummary': pve.get('summary') or '',
            'deliverySummary': (cfgs.get('delivery_discount') or {}).get('summary') if isinstance(cfgs.get('delivery_discount'), dict) else '',
            'manjianSummary': (cfgs.get('manjian') or {}).get('summary') if isinstance(cfgs.get('manjian'), dict) else '',
            'voucherSummary': pv.get('summary') or '',
            'perf': {
                'cost': ix.number(perf.get('merchant_cost')),
                'rate': ix.number(perf.get('activity_rate')),
                'avgCost': ix.number(perf.get('avg_merchant_cost')),
                'orders': ix.number(perf.get('orders')),
                'topItems': [
                    {'name': b.get('name'), 'cost': ix.number(b.get('merchant_cost')), 'share': ix.number(b.get('cost_share'))}
                    for b in (perf.get('breakdown') or [])[:3] if b.get('name')
                ],
            } if perf else None,
        }

    # Compute dense rank (1 = highest subsidy) among stores with valid values
    mt_sorted = sorted({v for v, _ in mt_topups}, reverse=True)
    ele_sorted = sorted({v for v, _ in ele_extras}, reverse=True)
    mt_count = len(mt_topups)
    ele_count = len(ele_extras)
    for (s, p), info in latest_rows.items():
        if p == '美团' and info['topup'] is not None and mt_sorted:
            info['subsidyRank'] = mt_sorted.index(info['topup']) + 1
            info['subsidyTotal'] = mt_count
            info['subsidyHigh'] = info['topup'] >= 1.5 or (mt_count >= 4 and info['subsidyRank'] <= max(2, mt_count // 4))
        elif p == '淘宝闪购' and info['eleExtra'] is not None and ele_sorted:
            info['subsidyRank'] = ele_sorted.index(info['eleExtra']) + 1
            info['subsidyTotal'] = ele_count
            info['subsidyHigh'] = (
                (info['eleSmartMax'] or 0) >= 2.0
                or info['eleExtra'] >= 2.5
                or (ele_count >= 4 and info['subsidyRank'] <= max(2, ele_count // 4))
            )
        else:
            info['subsidyRank'] = None
            info['subsidyTotal'] = 0
            info['subsidyHigh'] = False

    return daily, latest_rows


def collect_store_series(root, rows, day, stores=ix.STORES):
    """Collect 14-day per-platform series, bid pacing stats, and activity snapshot metadata for board storage."""
    days = [ix.shift(day, -i) for i in reversed(range(14))]
    bid_events, bid_summary = _load_bid_reviews(root, day)
    act_daily, act_latest = _load_activity_history(root, day)

    series = {}
    for s in stores:
        per_plat = {}
        for p in ix.PLATFORMS:
            points = []
            for d in days:
                r = rows.get((s, p, d), {})
                orders = r.get('orders')
                income = r.get('income')
                profit = r.get('profit')
                spend = r.get('spend')
                roi = r.get('roi')
                p_visits = r.get('promo_visits')
                net_profit = round(profit - spend, 2) if (profit is not None and spend is not None) else None
                cpc = round(spend / p_visits, 2) if (spend is not None and p_visits is not None and p_visits > 0) else None
                promo_rate = round(spend / income, 4) if (spend is not None and income is not None and income > 0) else None
                avg_income = round(income / orders, 2) if (income is not None and orders is not None and orders > 0) else None
                act = act_daily.get((s, p, d), {})
                events = []
                if orders == 0:
                    events.append({'type': 'closed', 'text': '当日无有效订单/停业'})
                for diff_txt in act.get('diffs') or []:
                    events.append({'type': 'activity', 'text': '活动变动：' + diff_txt})
                for b_txt in bid_events.get((s, p, d)) or []:
                    events.append({'type': 'promo', 'text': b_txt})
                points.append({
                    'day': d,
                    'orders': orders,
                    'income': _r(income),
                    'profit': _r(profit),
                    'spend': _r(spend),
                    'netProfit': net_profit,
                    'roi': _r(roi),
                    'promoRate': promo_rate,
                    'promoVisits': p_visits,
                    'cpc': cpc,
                    'impressions': r.get('impressions'),
                    'visitConv': r.get('visit_conversion'),
                    'orderConv': r.get('order_conversion'),
                    'newConv': r.get('new_customer_order_conversion'),
                    'oldConv': r.get('old_customer_order_conversion'),
                    'newOrders': r.get('new_customer_orders'),
                    'oldOrders': r.get('old_customer_orders'),
                    'avgIncome': avg_income,
                    'actCost': _r(act.get('cost')),
                    'actRate': act.get('rate'),
                    'actAvgCost': _r(act.get('avgCost')),
                    'events': events,
                })
            per_plat[p] = {
                'trend': points,
                'bid7': bid_summary.get((s, p)),
                'activity': act_latest.get((s, p)),
            }
        series[s] = per_plat
    return series


def _combined_trend(mt_points, el_points):
    out = []
    for a, b in zip(mt_points, el_points):
        both_orders = None not in (a['orders'], b['orders'])
        both_income = None not in (a['income'], b['income'])
        both_profit = None not in (a['profit'], b['profit'])
        both_spend = None not in (a['spend'], b['spend'])
        orders = round(a['orders'] + b['orders'], 2) if both_orders else None
        income = round(a['income'] + b['income'], 2) if both_income else None
        profit = round(a['profit'] + b['profit'], 2) if both_profit else None
        spend = round(a['spend'] + b['spend'], 2) if both_spend else _sum([a['spend'], b['spend']])
        net_profit = round(profit - spend, 2) if (profit is not None and spend is not None and both_spend) else None
        roi = _weighted_roi([a, b])
        p_visits = _sum([a['promoVisits'], b['promoVisits']]) if (a['promoVisits'] is not None or b['promoVisits'] is not None) else None
        cpc = round(spend / p_visits, 2) if (spend is not None and p_visits and p_visits > 0 and both_spend) else None
        promo_rate = round(spend / income, 4) if (spend is not None and income and income > 0 and both_spend) else None
        avg_income = round(income / orders, 2) if (income is not None and orders and orders > 0) else None
        act_cost = _sum([a['actCost'], b['actCost']]) if (a['actCost'] is not None or b['actCost'] is not None) else None
        events = []
        for label, src in (('美团', a), ('淘宝闪购', b)):
            for ev in src.get('events') or []:
                events.append({'type': ev['type'], 'text': f"{label}·{ev['text']}"})
        out.append({
            'day': a['day'],
            'orders': orders,
            'income': income,
            'profit': profit,
            'spend': _r(spend),
            'netProfit': net_profit,
            'roi': roi,
            'promoRate': promo_rate,
            'promoVisits': p_visits,
            'cpc': cpc,
            'orderConv': _avg([a['orderConv'], b['orderConv']], 4),
            'avgIncome': avg_income,
            'actCost': act_cost,
            'actRate': None,
            'events': events[:6],
        })
    return out


def _effective_stage(stage_cfg, today):
    if not isinstance(stage_cfg, dict) or stage_cfg.get('stage') not in STAGES:
        return {
            'stage': '常规经营',
            'configured': '常规经营',
            'allowShortTermLoss': False,
            'until': '',
            'note': '',
            'expired': False,
            'rule': STAGE_RULES['常规经营'],
        }
    cfg_stage = stage_cfg['stage']
    until = stage_cfg.get('until') or ''
    expired = bool(until and today and today > until and cfg_stage != '常规经营')
    eff = '常规经营' if expired else cfg_stage
    return {
        'stage': eff,
        'configured': cfg_stage,
        'allowShortTermLoss': eff in ('新店爬坡', '冲量期'),
        'until': until,
        'note': stage_cfg.get('note') or '',
        'expired': expired,
        'rule': STAGE_RULES[eff],
    }


def _window_stats(points):
    """Compare recent 7 days vs previous 7 days using weekday-paired valid trading days."""
    prev7 = points[:7]
    curr7 = points[7:14]
    valid_curr = [x for x in curr7 if x.get('orders') is not None and x.get('orders') > 0]
    valid_prev = [x for x in prev7 if x.get('orders') is not None and x.get('orders') > 0]

    def paired_sum(key):
        pairs = [
            (a[key], b[key])
            for a, b in zip(prev7, curr7)
            if a.get(key) is not None and b.get(key) is not None
            and (a.get('orders') or 0) > 0 and (b.get('orders') or 0) > 0
        ]
        if not pairs:
            return None, None, 0
        return round(sum(x[0] for x in pairs), 2), round(sum(x[1] for x in pairs), 2), len(pairs)

    def paired_avg(key, digits=4):
        pairs = [
            (a[key], b[key])
            for a, b in zip(prev7, curr7)
            if a.get(key) is not None and b.get(key) is not None
            and (a.get('orders') or 0) > 0 and (b.get('orders') or 0) > 0
        ]
        if not pairs:
            return None, None, 0
        return round(sum(x[0] for x in pairs) / len(pairs), digits), round(sum(x[1] for x in pairs) / len(pairs), digits), len(pairs)

    o0, o1, o_n = paired_sum('orders')
    i0, i1, _ = paired_sum('income')
    p0, p1, p_n = paired_sum('profit')
    s0, s1, s_n = paired_sum('spend')
    np0, np1, np_n = paired_sum('netProfit')
    pv0, pv1, pv_n = paired_sum('promoVisits')
    conv0, conv1, conv_n = paired_avg('orderConv', 4)
    newc0, newc1, _ = paired_avg('newConv', 4)
    oldc0, oldc1, _ = paired_avg('oldConv', 4)
    vconv0, vconv1, _ = paired_avg('visitConv', 4)

    curr_orders = _sum([x['orders'] for x in valid_curr])
    curr_income = _sum([x['income'] for x in valid_curr])
    curr_profit = _sum([x['profit'] for x in valid_curr if x.get('profit') is not None])
    curr_spend = _sum([x['spend'] for x in valid_curr if x.get('spend') is not None])
    curr_net = _sum([x['netProfit'] for x in valid_curr if x.get('netProfit') is not None])
    curr_roi = _weighted_roi(valid_curr)
    prev_roi = _weighted_roi(valid_prev)
    curr_pv = _sum([x['promoVisits'] for x in valid_curr if x.get('promoVisits') is not None])
    curr_cpc = round(curr_spend / curr_pv, 2) if (curr_spend is not None and curr_pv and curr_pv > 0) else None
    prev_spend_v = _sum([x['spend'] for x in valid_prev if x.get('spend') is not None])
    prev_pv_v = _sum([x['promoVisits'] for x in valid_prev if x.get('promoVisits') is not None])
    prev_cpc = round(prev_spend_v / prev_pv_v, 2) if (prev_spend_v is not None and prev_pv_v and prev_pv_v > 0) else None

    curr_ticket = round(curr_income / curr_orders, 2) if (curr_income is not None and curr_orders and curr_orders > 0) else None
    prev_ticket = round(i0 / o0, 2) if (i0 is not None and o0 and o0 > 0) else None
    curr_promo_rate = round(curr_spend / curr_income, 4) if (curr_spend is not None and curr_income and curr_income > 0) else None
    curr_conv = _avg([x.get('orderConv') for x in valid_curr], 4)
    daily_orders = round(curr_orders / len(valid_curr), 1) if (curr_orders is not None and valid_curr) else None

    return {
        'days': len(valid_curr),
        'pairedDays': o_n,
        'orders': curr_orders,
        'dailyOrders': daily_orders,
        'ordersPct': ix.pct(o1, o0),
        'income': curr_income,
        'incomePct': ix.pct(i1, i0),
        'ticket': curr_ticket,
        'ticketPct': ix.pct(curr_ticket, prev_ticket),
        'profit': curr_profit,
        'profitDelta': round(p1 - p0, 2) if None not in (p0, p1) else None,
        'spend': curr_spend,
        'spendPct': ix.pct(s1, s0),
        'netProfit': curr_net,
        'netProfitDays': sum(1 for x in valid_curr if x.get('netProfit') is not None),
        'netProfitDelta': round(np1 - np0, 2) if None not in (np0, np1) else None,
        'roi': curr_roi,
        'prevRoi': prev_roi,
        'roiDelta': round(curr_roi - prev_roi, 2) if None not in (curr_roi, prev_roi) else None,
        'promoRate': curr_promo_rate,
        'promoVisits': curr_pv,
        'promoVisitsPct': ix.pct(pv1, pv0),
        'cpc': curr_cpc,
        'prevCpc': prev_cpc,
        'cpcPct': ix.pct(curr_cpc, prev_cpc),
        'orderConv': curr_conv,
        'orderConvDeltaPp': round((conv1 - conv0) * 100, 2) if None not in (conv0, conv1) else None,
        'visitConvDeltaPp': round((vconv1 - vconv0) * 100, 2) if None not in (vconv0, vconv1) else None,
        'newConvDeltaPp': round((newc1 - newc0) * 100, 2) if None not in (newc0, newc1) else None,
        'oldConvDeltaPp': round((oldc1 - oldc0) * 100, 2) if None not in (oldc0, oldc1) else None,
    }


def _fmt_pct(v):
    return '—' if v is None else f'{v:+.1f}%'


def _fmt_yuan(v):
    return '—' if v is None else f'{v:,.2f} 元'


def _build_channel_diagnosis(store, platform, channel_data, stage_info, paused_note, decisions):
    points = [dict(x, events=list(x.get('events') or [])) for x in channel_data.get('trend', [])]
    # Overlay owner decisions onto 14-day events
    day_index = {x['day']: x for x in points}
    for d in decisions or []:
        if d.get('scope') != store:
            continue
        if d.get('platform') not in ('双平台', platform):
            continue
        if d.get('start') in day_index:
            day_index[d['start']]['events'].append({'type': 'decision', 'text': '登记调整：' + d.get('title', '')[:24]})

    kpi = _window_stats(points)
    bid7 = channel_data.get('bid7') or {}
    act = channel_data.get('activity') or {}
    allow_loss = stage_info['allowShortTermLoss']
    stage_name = stage_info['stage']

    # Activity hazard checks
    missing_core = act.get('missing') or []
    p0_expiring = [e for e in (act.get('expiring') or []) if e.get('level') == 'P0' or (e.get('daysLeft') is not None and e['daysLeft'] <= 3)]
    p1_expiring = [e for e in (act.get('expiring') or []) if e not in p0_expiring]
    act_diffs = act.get('diffs') or []
    perf = act.get('perf') or {}

    orders_down = kpi['ordersPct'] is not None and kpi['ordersPct'] <= -10
    orders_up = kpi['ordersPct'] is not None and kpi['ordersPct'] >= 5
    conv_down = kpi['orderConvDeltaPp'] is not None and kpi['orderConvDeltaPp'] <= -1.5
    ticket_down = kpi['ticketPct'] is not None and kpi['ticketPct'] <= -6
    cpc_up = kpi['cpcPct'] is not None and kpi['cpcPct'] >= 12
    roi_low = kpi['roi'] is not None and kpi['roi'] < (4.5 if allow_loss else 6.0)
    roi_down = kpi['roiDelta'] is not None and kpi['roiDelta'] <= -0.8
    roi_good = kpi['roi'] is not None and kpi['roi'] >= (6.0 if allow_loss else 7.5)
    visits_down = kpi['promoVisitsPct'] is not None and kpi['promoVisitsPct'] <= -12
    spend_down = kpi['spendPct'] is not None and kpi['spendPct'] <= -12
    net_negative = kpi['netProfit'] is not None and kpi['netProfit'] < 0
    net_thin = (
        kpi['netProfit'] is not None
        and kpi['income'] is not None and kpi['income'] > 0
        and (kpi['netProfit'] / kpi['income']) < (0.05 if allow_loss else 0.15)
    )
    bid_lag_meals = []
    if bid7.get('lunchLag', 0) >= 2:
        bid_lag_meals.append(f"午餐近7天{bid7['lunchLag']}次偏慢(均差{bid7.get('lunchGapAvg') or 0:+.1f}元)")
    if bid7.get('dinnerLag', 0) >= 2:
        bid_lag_meals.append(f"晚餐近7天{bid7['dinnerLag']}次偏慢(均差{bid7.get('dinnerGapAvg') or 0:+.1f}元)")
    bid_fast_meals = []
    if bid7.get('lunchFast', 0) >= 2:
        bid_fast_meals.append(f"午餐近7天{bid7['lunchFast']}次超计划")
    if bid7.get('dinnerFast', 0) >= 2:
        bid_fast_meals.append(f"晚餐近7天{bid7['dinnerFast']}次超计划")

    # Classify quadrant
    if kpi['days'] == 0:
        q_code, q_level, q_label = 'no_data', 'info', '近 7 天暂无有效营业数据'
        q_summary = '最近 7 天缺少可比营业记录或处于停业，暂不输出调价/活动改动建议。'
        priority_note = '先核实营业状态和日报同步是否正常。'
    elif missing_core or p0_expiring:
        q_code, q_level, q_label = 'activity_hazard', 'danger', '活动断档隐患（优先保底）'
        hazards = []
        if missing_core:
            hazards.append('缺少' + '/'.join(missing_core))
        if p0_expiring:
            hazards.append('、'.join(f"{e['activity']}({e.get('endDate')}到期)" for e in p0_expiring[:2]))
        q_summary = f"检测到核心活动风险（{'；'.join(hazards)}），若断档会直接拖垮进店转化和推广 ROI。"
        priority_note = '先补齐/续期高危活动 → 观察 2 天转化稳定后再决定是否调推广。'
    elif paused_note:
        q_code, q_level, q_label = 'promo_paused', 'info', '推广主动暂停 · 聚焦自然承接'
        q_summary = f"{paused_note}。当前近 7 天订单 {kpi['orders'] or 0:g} 单（较前 7 天 {_fmt_pct(kpi['ordersPct'])}），先专注用活动和商品稳住自然流转化。"
        priority_note = '推广按老板要求保持暂停不纠偏；只围绕活动承接与单均收入优化。'
    elif (net_negative or (net_thin and (ticket_down or act.get('subsidyHigh') or (perf.get('rate') or 0) >= 0.34))) and (not allow_loss or orders_down or net_negative):
        q_code, q_level, q_label = 'margin_erosion', 'danger', '补贴/花费侵蚀毛利（先止损）'
        if allow_loss:
            q_summary = f"虽处于{stage_name}（允许短期让利），但近 7 天推广后净毛利为 {_fmt_yuan(kpi['netProfit'])} 且单量变化 {_fmt_pct(kpi['ordersPct'])}，让利效率偏低，需立刻收口止损。"
        else:
            q_summary = f"近 7 天推广后净毛利 {_fmt_yuan(kpi['netProfit'])}（推广费率 {(kpi['promoRate']*100 if kpi['promoRate'] is not None else 0):.1f}%），单均变化 {_fmt_pct(kpi['ticketPct'])}，补贴或买流成本正在吃掉利润。"
        priority_note = '优先收窄高商补活动（大券追补/低价折扣）→ 同步压低低效推广出价，先守住推广后净毛利底线。'
    elif conv_down and not visits_down and (orders_down or roi_down or roi_low):
        q_code, q_level, q_label = 'conversion_leak', 'danger', '进店承接漏桶（先修活动，暂不加投）'
        q_summary = f"推广进店并未明显减少（{_fmt_pct(kpi['promoVisitsPct'])}），但下单率下降 {abs(kpi['orderConvDeltaPp']):.2f} 个百分点，导致订单变化 {_fmt_pct(kpi['ordersPct'])}、估算 ROI 变化 {kpi['roiDelta'] or 0:+.2f}。"
        priority_note = '流量进来了但接不住：先暂停加投、稳住出价 → 优先排查并调整活动承接/主餐到手价 → 下单率回升后再扩量。'
    elif (visits_down or spend_down or bid7.get('exhausted', 0) >= 1 or bid7.get('cappedLag', 0) >= 2) and not conv_down and orders_down:
        q_code, q_level, q_label = 'traffic_shortage', 'warn', '承接正常但流量收窄（优先调推广）'
        q_summary = f"近 7 天下单率基本稳定（{kpi['orderConvDeltaPp'] or 0:+.2f} 个百分点），但推广进店变化 {_fmt_pct(kpi['promoVisitsPct'])}、花费变化 {_fmt_pct(kpi['spendPct'])}，订单随之下滑 {_fmt_pct(kpi['ordersPct'])}。"
        priority_note = '优先修复推广投放覆盖和对应餐段出价/预算 → 活动保持稳定，避免同时改动干扰判断。'
    elif (cpc_up or roi_low or roi_down) and not conv_down:
        q_code, q_level, q_label = 'expensive_traffic', 'warn', '买流偏贵 / ROI 偏低（优化出价结构）'
        q_summary = f"下单率未明显下滑，但单次推广进店成本 {kpi['cpc'] or 0:.2f} 元（{_fmt_pct(kpi['cpcPct'])}），近 7 天估算 ROI {kpi['roi'] or 0:.2f}（变化 {kpi['roiDelta'] or 0:+.2f}），买流边际偏贵。"
        priority_note = '优先优化推广分餐段出价与封顶价 → 同步检视活动首屏吸引力（减配/神券展示）以拉升进店率。'
    elif (roi_good or allow_loss) and not net_negative and not conv_down and (bid_lag_meals or orders_up):
        q_code, q_level, q_label = 'scale_up', 'good', '转化与 ROI 健康 · 具备放量空间'
        q_summary = f"近 7 天估算 ROI {kpi['roi'] or 0:.2f}、推广后净毛利 {_fmt_yuan(kpi['netProfit'])}，{'且处于' + stage_name + '，' if allow_loss else ''}承接力较好，可通过小步放量拿更多有效订单。"
        priority_note = '优先小幅放宽高效餐段推广预算/出价 → 活动维持现有竞争力即可，不轻易削弱转化抓手。'
    else:
        q_code, q_level, q_label = 'stable', 'good', '经营平稳 · 保持观察与微调'
        q_summary = f"近 7 天订单 {kpi['orders'] or 0:g} 单（{_fmt_pct(kpi['ordersPct'])}）、估算 ROI {kpi['roi'] if kpi['roi'] is not None else '—'}、推广后净毛利 {_fmt_yuan(kpi['netProfit'])}，未见明显失衡。"
        priority_note = '当前无需大动，按周跟踪新老客转化与即将到期活动即可。'

    # --- Build Promo Improvement Plan ---
    promo_basis_parts = []
    if kpi['spend'] is not None:
        promo_basis_parts.append(f"近7天花费 {kpi['spend']:,.2f} 元（{_fmt_pct(kpi['spendPct'])}）")
    if kpi['roi'] is not None:
        promo_basis_parts.append(f"估算 ROI {kpi['roi']:.2f}" + (f"（较前7天 {kpi['roiDelta']:+.2f}）" if kpi['roiDelta'] is not None else ''))
    if kpi['cpc'] is not None:
        promo_basis_parts.append(f"单次进店 {kpi['cpc']:.2f} 元（{_fmt_pct(kpi['cpcPct'])}）")
    if bid_lag_meals:
        promo_basis_parts.append('盘中复盘：' + '；'.join(bid_lag_meals))
    elif bid_fast_meals:
        promo_basis_parts.append('盘中复盘：' + '；'.join(bid_fast_meals))
    if bid7.get('exhausted', 0) > 0:
        promo_basis_parts.append(f"近7天出现 {bid7['exhausted']} 次余额耗尽")
    promo_basis = '；'.join(promo_basis_parts) if promo_basis_parts else '近 7 天缺少完整推广日报，以下仅作口径核查提示。'

    if paused_note:
        promo_plan = {
            'direction': '主动暂停 · 保持观察',
            'level': 'info',
            'basis': promo_basis + f"。{paused_note}。",
            'actions': [
                '保持当前暂停状态，不自动重启投放，也不计入推广异常。',
                '若后续计划恢复投放，建议先核对活动承接和基础单量，再以小额分餐段预算试跑 3 天。',
            ],
            'guardrail': '一切投放启停以老板指令为准；重启前先确认账号余额与分时预算配置。',
        }
    elif q_code == 'no_data':
        promo_plan = {
            'direction': '等待数据补齐',
            'level': 'info',
            'basis': promo_basis,
            'actions': ['先核实门店是否正常营业及昨日推广日报采集是否完整。'],
            'guardrail': '数据未齐前不做任何出价调整。',
        }
    elif q_code == 'conversion_leak':
        promo_plan = {
            'direction': '稳价控投 · 暂不加价',
            'level': 'danger',
            'basis': promo_basis,
            'actions': [
                '先停止继续提价抢流量：当前进店量没掉、问题在进店后不下单，继续加投只会拉高获客成本。',
                '若盘中出现超花餐段（' + ('、'.join(bid_fast_meals) if bid_fast_meals else '尤其低转化非高峰时段') + '），可小幅下调出价上限 5%~10% 止血。',
                '等活动/主餐问题核清、下单率回升 1~2 个百分点后，再恢复常规分餐段放量。',
            ],
            'guardrail': '观察 3 天：下单率未止跌前不加预算；单次进店成本不得再涨超 10%。',
        }
    elif q_code == 'margin_erosion':
        promo_plan = {
            'direction': '收缩低效投放 · 守净毛利',
            'level': 'danger',
            'basis': promo_basis + f"；近7天推广后净毛利 {_fmt_yuan(kpi['netProfit'])}。",
            'actions': [
                '优先压降非高峰及低 ROI 餐段的出价上限（建议先微调 10%~15%），把预算集中到高转化午/晚正餐峰值。',
                '结合盘中复盘核对是否存在「加价后缺口扩大」或盲目追消耗情况，避免为了花完预算而买贵流量。',
                '待活动追补收窄、单均收入回稳后，再根据推广后净毛利决定是否恢复预算。',
            ],
            'guardrail': '复查红线：调整 3 天后推广费率应回落，且推广后净毛利转正或显著改善。',
        }
    elif q_code == 'traffic_shortage':
        acts = []
        if bid7.get('exhausted', 0) > 0:
            acts.append(f"优先补足账户推广余额（近7天已出现 {bid7['exhausted']} 次余额耗尽），避免午/晚高峰提前断流。")
        if bid_lag_meals:
            acts.append(f"针对落后餐段（{'、'.join(bid_lag_meals)}），小幅放宽出价上限 0.05~0.10 元或微调分时目标 10%，观察进店量恢复情况。")
        else:
            acts.append('按午/晚高峰分段复核曝光与推广进店降幅，对出价偏低或提前封顶的餐段小步提价试跑。')
        acts.append('每次只调一个餐段参数，保持活动不变，方便 3 天后对比验证。')
        promo_plan = {
            'direction': '修复断流 · 分餐段补量',
            'level': 'warn',
            'basis': promo_basis,
            'actions': acts,
            'guardrail': '复查红线：3 天内观察推广进店与单量是否回升，单次进店成本涨幅控制在 15% 以内且推广后净毛利保持正向。',
        }
    elif q_code == 'expensive_traffic':
        promo_plan = {
            'direction': '优化出价结构 · 压降进店成本',
            'level': 'warn',
            'basis': promo_basis,
            'actions': [
                '压低低效/非高峰餐段出价与封顶价 5%~10%，减少高价低转化点击。',
                '对照午/晚餐复盘，把预算向转化更高、单次进店更便宜的餐段倾斜。',
                '检查店铺首图与入口到手价展示（与活动配合），提高自然点击率来摊薄单次进店成本。',
            ],
            'guardrail': '复查红线：观察 3~7 天，目标单次进店成本回落至前 7 天水平或估算 ROI 回到 6.0 以上。',
        }
    elif q_code == 'scale_up':
        target_meal = '、'.join(bid_lag_meals) if bid_lag_meals else '高转化午/晚正餐高峰'
        promo_plan = {
            'direction': '小步放量扩投' + (f'（{stage_name}）' if allow_loss else ''),
            'level': 'good',
            'basis': promo_basis,
            'actions': [
                f"当前转化与 ROI 承接健康，可围绕 {target_meal} 小幅提升日预算或分时目标 10%~15% 试跑 3 天。",
                '若出现封顶落后，可先将出价上限微调 0.05 元，避免一步提太高导致单次进店成本跳涨。',
                '放量期间每日盯紧单次进店成本和推广后净毛利，一旦边际 ROI 明显跌破阈值立刻回调。' if not allow_loss else f"处于{stage_name}，允许以单量与新客增长优先，但仍需盯紧单次进店成本不失控。",
            ],
            'guardrail': '3 天复查：有效订单应同步增长，且' + ('单次进店成本涨幅不超过 15%、毛利亏损控制在可接受区间内。' if allow_loss else '推广后净毛利不低于上周同期。'),
        }
    else:
        promo_plan = {
            'direction': '维持当前投放节奏',
            'level': 'good',
            'basis': promo_basis,
            'actions': [
                '保持现有分餐段预算与出价策略，不频繁改价扰动平台模型。',
                '持续关注午/晚餐推广复盘，仅在连续两天明显花得慢或花得快时再微调。',
            ],
            'guardrail': '按周对照估算 ROI、单次进店成本与推广后净毛利。',
        }

    # --- Build Activity Improvement Plan ---
    act_basis_parts = []
    if act:
        if platform == '美团' and act.get('topup') is not None:
            rank_txt = f"（全品牌 {act['subsidyTotal']} 店中排第 {act['subsidyRank']} 高）" if act.get('subsidyRank') else ''
            act_basis_parts.append(f"美团神券全时段追补 +{act['topup']:g} 元 / 新客追补 +{act.get('newTopup') or 0:g} 元{rank_txt}")
        elif platform == '淘宝闪购':
            rank_txt = f"（全品牌 {act['subsidyTotal']} 店中排第 {act['subsidyRank']} 高）" if act.get('subsidyRank') else ''
            if act.get('eleExtraSummary'):
                act_basis_parts.append(f"淘宝爆单红包追加：{act['eleExtraSummary']}{rank_txt}")
            elif act.get('voucherSummary'):
                act_basis_parts.append(f"淘宝大券：{act['voucherSummary']}")
        if act.get('deliverySummary'):
            act_basis_parts.append(f"减配：{act['deliverySummary']}")
        if perf.get('cost') is not None:
            rate_txt = f"，活动力度 {perf['rate']*100:.1f}%" if perf.get('rate') is not None else ''
            avg_txt = f"，单均商补 {perf['avgCost']:.2f} 元" if perf.get('avgCost') is not None else ''
            act_basis_parts.append(f"单店实盘商补 {perf['cost']:,.2f} 元{avg_txt}{rate_txt}")
        if act_diffs:
            act_basis_parts.append('近期变动：' + '；'.join(f"{x['activity']}({x['before']}→{x['after']})" for x in act_diffs[:2]))
        if p0_expiring or p1_expiring:
            ex_all = (p0_expiring + p1_expiring)[:2]
            act_basis_parts.append('即将到期：' + '；'.join(f"{e['activity']}({e.get('endDate')}，剩{e.get('daysLeft')}天)" for e in ex_all))
    else:
        act_basis_parts.append('暂无该店最新活动巡检快照（历史活动记录随每日 08:30 巡检持续积累）')
    if kpi['newConvDeltaPp'] is not None or kpi['oldConvDeltaPp'] is not None:
        act_basis_parts.append(f"近7天新客下单率变化 {kpi['newConvDeltaPp'] or 0:+.2f}pp，老客 {kpi['oldConvDeltaPp'] or 0:+.2f}pp")
    if kpi['ticket'] is not None:
        act_basis_parts.append(f"单均收入 {kpi['ticket']:.2f} 元（{_fmt_pct(kpi['ticketPct'])}）")
    act_basis = '；'.join(act_basis_parts)

    if q_code == 'activity_hazard':
        acts = []
        if missing_core:
            acts.append(f"立即补齐缺失的核心必配活动：{'、'.join(missing_core)}，防止店铺失去基础下单门槛竞争力。")
        if p0_expiring:
            acts.append('优先续期即将到期且未开自动延期的活动：' + '、'.join(f"{e['activity']}(剩{e.get('daysLeft')}天)" for e in p0_expiring[:3]) + '，建议评估开启自动延期。')
        acts.append('补齐/续期后保持其他活动与推广稳定 2~3 天，确认转化平稳。')
        activity_plan = {
            'direction': '立即补齐 / 续期防断档',
            'level': 'danger',
            'basis': act_basis,
            'actions': acts,
            'guardrail': '仅作只读提醒，须老板在平台确认续期/配置；处理完可在下方点「记录一项调整」追踪效果。',
        }
    elif q_code == 'margin_erosion':
        acts = []
        if platform == '美团' and act.get('topup') is not None and act['topup'] >= 1.5:
            next_val = max(0.5, round(act['topup'] - 0.5, 1))
            acts.append(f"美团神券全时段追补当前 +{act['topup']:g} 元偏高，建议先试收窄至 +{next_val:g} 元（或保留新客追补、仅缩减老客/全时段追补）。")
        elif platform == '淘宝闪购' and act.get('subsidyHigh'):
            acts.append(f"淘宝爆单红包追加偏高（{act.get('eleExtraSummary') or '高追加'}），建议先小幅下调智能/固定追加上限 0.5~1 元，避免低客单过度让利。")
        else:
            acts.append('复核大券追补、满减与折扣菜叠加逻辑，收紧商补占比最高的前两项活动（尤其是神券/神抢手/特价菜）。')
        top_items = perf.get('topItems') or []
        if top_items:
            top_txt = '、'.join(f"{x['name']}({x['share']*100:.0f}%)" for x in top_items[:2] if x.get('share') is not None)
            if top_txt:
                acts.append(f"实盘商补主要集中在 {top_txt}，优先检查一口价/折扣商品占比是否偏高导致单均收入下滑。")
        else:
            acts.append('排查高折扣/一口价菜品销量占比是否抬升，必要时调整主推组合门槛拉升客单价。')
        acts.append('单次只调 1 项核心补贴参数，观察 3~7 天单量与推广后净毛利的平衡。')
        activity_plan = {
            'direction': '止损收窄补贴 · 修复单均毛利',
            'level': 'danger',
            'basis': act_basis,
            'actions': acts,
            'guardrail': '控制变量：收窄补贴时先稳住推广，避免同时大调；观察 3 天若订单跌幅超过 10% 再回调半档。',
        }
    elif q_code == 'conversion_leak':
        acts = []
        if act_diffs:
            acts.append('优先回看近期活动配置变动（' + '、'.join(f"{x['activity']} {x['before']}→{x['after']}" for x in act_diffs[:2]) + '），判断是否是减配缩水或门槛抬高直接拉低下单率。')
        new_drop = kpi['newConvDeltaPp'] is not None and kpi['newConvDeltaPp'] <= -1.5
        if new_drop and not act.get('hasNewCustomer'):
            acts.append('新客下单率走弱且当前未见门店新客立减/新客追补，建议补充定向新客抓手（如小额新客立减或新客神券追补），比全时段普补更省钱。')
        elif new_drop:
            acts.append('新客下单率降幅明显，对照同商圈竞品检查减配送费、大券门槛与首屏主餐到手价是否失去优势。')
        else:
            acts.append('重点核对满减阶梯、大券门槛、减配送费及主力套餐可售库存，排查结算页阻力。')
        if allow_loss:
            acts.append(f"当前为{stage_name}（允许短期让利），可优先把补贴精准加在「新客立减 / 热门单人主餐到手价」上拉转化，避免无差别大额普补。")
        activity_plan = {
            'direction': '补强活动承接 · 拉升下单率',
            'level': 'danger',
            'basis': act_basis,
            'actions': acts,
            'guardrail': '先修承接再动推广；线上改完后点「记录一项调整」，3 天重点看下单率与新客成交是否回升。',
        }
    elif allow_loss and q_code in ('scale_up', 'stable', 'traffic_shortage'):
        acts = []
        if not act.get('hasNewCustomer'):
            acts.append(f"门店处于{stage_name}，当前未配置门店新客立减/新客追补，建议优先补上定向新客抓手以加速首单起量。")
        else:
            acts.append(f"门店处于{stage_name}，保持现有核心活动竞争力（减配、满减、大券），重点盯住新客下单率与复购承接。")
        if p1_expiring:
            acts.append('提前处理 7 天内到期的活动（' + '、'.join(f"{e['activity']}({e.get('endDate')})" for e in p1_expiring[:2]) + '），防止起量期突然掉活动。')
        acts.append('给让利设好周期截止日与单均商补上限，起量稳住后逐步切换回常规利润导向。')
        activity_plan = {
            'direction': f'{stage_name} · 定向让利促起量',
            'level': 'good' if q_code != 'traffic_shortage' else 'warn',
            'basis': act_basis,
            'actions': acts,
            'guardrail': '只读建议，修改须老板确认；建议优先做定向新客/高复购主餐补贴，不盲目全店打折。',
        }
    else:
        acts = []
        if p1_expiring:
            acts.append('留意 7 天内即将到期的活动（' + '、'.join(f"{e['activity']}({e.get('endDate')})" for e in p1_expiring[:2]) + '），提前安排续期。')
        if act.get('subsidyHigh') and not allow_loss:
            acts.append('当前大券追补在全品牌偏高，若单量已连续稳定 1~2 周，可考虑小步测试回收 0.5 元全时段追补、换取更高单均毛利。')
        else:
            acts.append('当前活动配置与转化表现匹配，建议维持稳定，不频繁变动满减和减配规则。')
        if not act.get('hasNewCustomer') and kpi['newConvDeltaPp'] is not None and kpi['newConvDeltaPp'] < 0:
            acts.append('新客转化略有走弱，可保留「定向新客抓手」作为后续备选动作。')
        activity_plan = {
            'direction': '维持稳定 · 做好到期衔接' if not (act.get('subsidyHigh') and not allow_loss) else '稳中试探提效',
            'level': 'good' if not p1_expiring else 'warn',
            'basis': act_basis,
            'actions': acts,
            'guardrail': '仅作分析参考，不自动改动线上活动；如有微调请登记到「看效果」观察 7 天。',
        }

    return {
        'platform': platform,
        'trend': points,
        'kpi': kpi,
        'bid7': bid7,
        'activity': act,
        'paused': paused_note or '',
        'quadrant': {
            'code': q_code,
            'level': q_level,
            'label': q_label,
            'summary': q_summary,
            'priorityNote': priority_note,
        },
        'promoPlan': promo_plan,
        'activityPlan': activity_plan,
    }


def build_view(board, stages=None, decisions=None, paused_map=None, today=None):
    """Build real-time joint advisor output for all stores in memory (fast, zero disk I/O)."""
    series_map = board.get('storeSeries') or {}
    stages = stages or {}
    paused_map = paused_map or {}
    out = {}
    for prof in board.get('profiles') or []:
        s = prof['store']
        s_data = series_map.get(s)
        if not s_data:
            continue
        stage_info = _effective_stage(stages.get(s), today or board.get('today', ''))
        channels = {}
        for p in ix.PLATFORMS:
            ch = s_data.get(p) or {'trend': []}
            channels[p] = _build_channel_diagnosis(s, p, ch, stage_info, paused_map.get((s, p)), decisions)

        # Combined view for 14-day overview
        mt_trend = channels['美团']['trend']
        el_trend = channels['淘宝闪购']['trend']
        both_trend = _combined_trend(mt_trend, el_trend)
        both_kpi = _window_stats(both_trend)

        # Pick default platform: alert/danger first, then non-paused Meituan
        def _rank(p):
            lvl = channels[p]['quadrant']['level']
            return ({'danger': 0, 'warn': 1, 'good': 2, 'info': 3}.get(lvl, 4), 0 if p == '美团' else 1)

        default_plat = min(ix.PLATFORMS, key=_rank)
        out[s] = {
            'store': s,
            'stage': stage_info,
            'defaultPlatform': default_plat,
            'channels': channels,
            'combined': {
                'platform': '双平台',
                'trend': both_trend,
                'kpi': both_kpi,
            },
        }
    return out


def attach_activity_metrics(audit_overview, board):
    """Enrich activityAudit cross-store comparison rows with recent 7-day orders, orderConv, ROI, and ticket."""
    if not isinstance(audit_overview, dict) or not isinstance(board, dict):
        return audit_overview
    series_map = board.get('storeSeries') or {}
    if not series_map:
        return audit_overview

    perf_map = {}
    for s, per_plat in series_map.items():
        perf_map[s] = {}
        for p in ix.PLATFORMS:
            k = _window_stats((per_plat.get(p) or {}).get('trend') or [])
            perf_map[s][p] = {
                'dailyOrders': k['dailyOrders'],
                'ordersPct': k['ordersPct'],
                'orderConv': k['orderConv'],
                'roi': k['roi'],
                'ticket': k['ticket'],
                'netProfit': k['netProfit'],
            }

    def _brief(m):
        if not m or m.get('dailyOrders') is None:
            return '—'
        parts = [f"日均{m['dailyOrders']:g}单"]
        if m.get('ordersPct') is not None:
            parts[-1] += f"({m['ordersPct']:+.0f}%)"
        if m.get('orderConv') is not None:
            parts.append(f"下单{m['orderConv']*100:.1f}%")
        if m.get('roi') is not None:
            parts.append(f"ROI {m['roi']:.1f}")
        if m.get('ticket') is not None:
            parts.append(f"单均¥{m['ticket']:.1f}")
        return ' · '.join(parts)

    compare = audit_overview.get('compare') or {}
    for key in ('voucher', 'delivery', 'manjian'):
        for row in compare.get(key) or []:
            s = row.get('store')
            m = perf_map.get(s) or {}
            row['mtPerf7'] = _brief(m.get('美团'))
            row['elePerf7'] = _brief(m.get('淘宝闪购'))
    for row in audit_overview.get('matrix') or []:
        s = row.get('store')
        m = perf_map.get(s) or {}
        row['mtPerf7'] = _brief(m.get('美团'))
        row['elePerf7'] = _brief(m.get('淘宝闪购'))
    return audit_overview


def deep_case_plans(root, rows, store, platform, day, stage_cfg=None, paused_note='', dish_note='', review_note=''):
    """Generate deep promo + activity improvement plans for multi-role store investigation (team.py)."""
    series = collect_store_series(root, rows, day, [store])
    stage_info = _effective_stage(stage_cfg, ix.shift(day, 1))
    ch_data = (series.get(store) or {}).get(platform) or {'trend': []}
    diag = _build_channel_diagnosis(store, platform, ch_data, stage_info, paused_note, decisions=[])

    # Deepen with single-day investigation context (dish / review)
    promo = dict(diag['promoPlan'], actions=list(diag['promoPlan']['actions']))
    activity = dict(diag['activityPlan'], actions=list(diag['activityPlan']['actions']))
    if dish_note and '下降最多' in dish_note:
        activity['actions'].append(f"结合主餐变动（{dish_note[:80]}），核对主力菜的折扣/一口价与套餐门槛是否影响下单转化。")
    if review_note:
        activity['actions'].append(f"评价侧线索：{review_note}；履约或餐品问题未解决前，勿靠硬加补贴冲单。")
    if stage_info['expired']:
        activity['actions'].append(f"提醒：{stage_info['configured']}已过原定截止日 {stage_info['until']}，本次深度方案已按常规经营利润优先口径输出。")

    return {
        'stage': stage_info,
        'quadrant': diag['quadrant'],
        'kpi': diag['kpi'],
        'promoPlan': promo,
        'activityPlan': activity,
    }


def format_plans_text(deep):
    """Render deep promo & activity improvement plans into concise Chinese delivery text."""
    if not deep:
        return ''
    q = deep['quadrant']
    st = deep['stage']
    pp = deep['promoPlan']
    ap = deep['activityPlan']
    lines = [
        f"【联合趋势与策略定位】{q['label']}（阶段：{st['stage']}）",
        f"核心判断：{q['summary']}",
        f"协同顺序：{q['priorityNote']}",
        '',
        f"【推广改进方案】方向：{pp['direction']}",
        f"数据依据：{pp['basis']}",
        *[f"{i + 1}. {a}" for i, a in enumerate(pp['actions'])],
        f"复查红线：{pp['guardrail']}",
        '',
        f"【门店活动改进方案】方向：{ap['direction']}",
        f"数据依据：{ap['basis']}",
        *[f"{i + 1}. {a}" for i, a in enumerate(ap['actions'])],
        f"执行提醒：{ap['guardrail']}",
    ]
    return '\n'.join(lines)
