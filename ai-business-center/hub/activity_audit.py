"""Read-only activity audit loader for AI Operations Manager analysis. Never writes to any platform."""
from datetime import datetime
from pathlib import Path
import insights as ix

BASE = Path('outputs/activity_audit')


def load_day(root, day):
    doc = ix.load(root / BASE / 'days' / (day + '.json'))
    return doc if doc.get('date') == day and isinstance(doc.get('rows'), list) else {}


def load_latest(root):
    doc = ix.load(root / BASE / 'latest.json')
    return doc if isinstance(doc.get('rows'), list) and doc.get('date') else {}


def _find_row(doc, store, platform):
    if not doc:
        return None
    matches = [r for r in doc.get('rows', []) if r.get('store') == store and r.get('platform') == platform]
    return matches[0] if len(matches) == 1 else None


def row_for(root, store, platform, day):
    """Return (row, doc) for target day, falling back to latest if its business date matches."""
    doc = load_day(root, day)
    if not doc:
        latest = load_latest(root)
        if latest.get('date') == day:
            doc = latest
    return _find_row(doc, store, platform), doc


def _format_configs(cfgs):
    if not isinstance(cfgs, dict):
        return ''
    order = [
        ('manjian', '满减'),
        ('delivery_discount', '减配'),
        ('platform_voucher', '大券'),
        ('product_discount', '折扣'),
        ('fixed_price', '一口价'),
        ('new_customer', '新客'),
        ('coupon', '券/收藏'),
        ('quick_delivery', '急送'),
    ]
    parts = []
    for key, label in order:
        item = cfgs.get(key)
        if isinstance(item, dict) and item.get('summary'):
            parts.append(f"{label}：{item['summary']}")
    return '；'.join(parts)


def _format_breakdown(perf, top_n=4):
    if not isinstance(perf, dict):
        return ''
    parts = []
    cost = ix.number(perf.get('merchant_cost'))
    rate = ix.number(perf.get('activity_rate'))
    orders = ix.number(perf.get('orders'))
    avg = ix.number(perf.get('avg_merchant_cost'))
    head = []
    if orders is not None:
        head.append(f"活动单 {orders:g}")
    if cost is not None:
        head.append(f"商补 {cost:,.2f} 元")
    if avg is not None:
        head.append(f"单均 {avg:.2f} 元")
    if rate is not None:
        head.append(f"力度 {rate:.1%}")
    if head:
        parts.append('、'.join(head))
    items = []
    for b in (perf.get('breakdown') or [])[:top_n]:
        name = str(b.get('name') or '').strip()
        mc = ix.number(b.get('merchant_cost'))
        sh = ix.number(b.get('cost_share'))
        if name and mc is not None:
            piece = f"{name} {mc:,.2f}元"
            if sh is not None:
                piece += f"({sh:.1%})"
            items.append(piece)
    if items:
        parts.append('主要拆项：' + '，'.join(items))
    return '；'.join(parts)


def summarize(root, store, platform, day):
    """Build a concise, strictly read-only summary for a store-platform on a given business day."""
    row, doc = row_for(root, store, platform, day)
    if not row:
        return None
    past_row, _ = row_for(root, store, platform, ix.shift(day, -7))
    chunks = []
    cfg_text = _format_configs(row.get('configs'))
    if cfg_text:
        chunks.append('配置：' + cfg_text)

    perf = row.get('performance')
    if isinstance(perf, dict) and perf.get('merchant_cost') is not None:
        perf_text = _format_breakdown(perf)
        past_perf = past_row.get('performance') if isinstance(past_row, dict) else None
        if isinstance(past_perf, dict) and ix.number(past_perf.get('merchant_cost')) is not None:
            old_c = float(past_perf['merchant_cost'])
            new_c = float(perf['merchant_cost'])
            perf_text += f"（对比上周同日 {old_c:,.2f} → {new_c:,.2f} 元）"
        chunks.append('单店实盘：' + perf_text)
    else:
        # 总部/全国维度汇总仅作背景，明确区分范围，绝不冒充单店实盘
        ps = doc.get('platform_summary') or {}
        bg_key = '美团总部12店' if platform == '美团' else '淘宝闪购全国16店'
        bg = ps.get(bg_key)
        if isinstance(bg, dict) and bg.get('merchant_cost') is not None:
            chunks.append(f"{bg_key}背景（非单店口径）：{_format_breakdown(bg, top_n=3)}")

    diffs = row.get('diff') or []
    if diffs:
        d_txt = '；'.join(f"{d.get('activity')}({d.get('before')}→{d.get('after')})" for d in diffs[:3])
        chunks.append('近期配置变动：' + d_txt)

    exps = row.get('expiring_soon') or []
    if exps:
        e_txt = '；'.join(f"{e.get('activity')}将于{e.get('end_date')}到期(剩{e.get('days_left')}天)" for e in exps[:3])
        chunks.append('到期提醒：' + e_txt)

    if not chunks:
        return None
    return '。'.join(chunks) + '。仅作只读分析参考，改动须老板确认'


def advice_for(root, store, platform, day, order_conv_down=False, ticket_down=False):
    """Generate a read-only diagnostic clue for the AI Operations Manager based on activity snapshot."""
    row, _ = row_for(root, store, platform, day)
    if not row:
        return None
    hints = []
    exps = row.get('expiring_soon') or []
    if exps:
        hints.append('优先核对即将到期且未设自动延期的' + '、'.join(e.get('activity', '') for e in exps[:2]))
    diffs = row.get('diff') or []
    if diffs:
        hints.append('先核实近期活动配置变化（' + '、'.join(d.get('activity', '') for d in diffs[:2]) + '）对转化的影响')
    cfgs = row.get('configs') or {}
    pv = cfgs.get('platform_voucher') if isinstance(cfgs.get('platform_voucher'), dict) else {}
    topup = ix.number(pv.get('topup'))
    new_topup = ix.number(pv.get('new_customer_topup'))
    if ticket_down:
        if topup and topup >= 1.5:
            hints.append(f"当前神券全时段追补 {topup:g} 元偏高，可评估是否收窄追补或限定高客单门槛")
        else:
            hints.append('结合实盘活动拆项复核大券、一口价与折扣商品占比是否抬升')
    elif order_conv_down:
        if not cfgs.get('new_customer') and (not new_topup):
            hints.append('当前无门店新客立减或新客追补，若新客下单率偏低可作为排查方向')
        else:
            hints.append('对照减配送费、大券门槛与折扣展示是否具备商圈竞争力')
    if not hints:
        hints.append('核对在跑活动配置与实盘成本结构')
    return '；'.join(hints) + '（仅分析建议，不自动改动线上活动）'


def overview(root):
    """Build sanitized read-only overview of the latest activity audit for the owner workbench."""
    doc = load_latest(root)
    if not doc:
        return None
    stores = {}
    for r in doc.get('rows', []):
        s = r.get('store')
        p = r.get('platform')
        if not s or not p:
            continue
        stores.setdefault(s, {})[p] = {
            'status': r.get('status'),
            'configSummary': _format_configs(r.get('configs')),
            'perfSummary': _format_breakdown(r.get('performance')) if isinstance(r.get('performance'), dict) else '',
            'expiring': r.get('expiring_soon') or [],
            'diff': r.get('diff') or [],
        }
    summaries = []
    for label, perf in (doc.get('platform_summary') or {}).items():
        if isinstance(perf, dict) and perf.get('merchant_cost') is not None:
            summaries.append({'label': label, 'date': perf.get('date') or doc.get('date'), 'text': _format_breakdown(perf, top_n=5)})
    return {
        'date': doc.get('date'),
        'configDate': doc.get('config_date'),
        'capturedAt': str(doc.get('captured_at') or '')[:16].replace('T', ' '),
        'status': doc.get('status'),
        'coverage': doc.get('coverage') or {},
        'warnings': (doc.get('warnings') or [])[:20],
        'changes': (doc.get('changes') or [])[:20],
        'summaries': summaries,
        'stores': stores,
    }
