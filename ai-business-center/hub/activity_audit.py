"""Read-only activity audit loader for AI Operations Manager analysis. Never writes to any platform."""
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
    extra = cfgs.get('platform_voucher_extra')
    extra_sum = extra.get('summary') if isinstance(extra, dict) else ''
    parts = []
    for key, label in order:
        item = cfgs.get(key)
        if isinstance(item, dict) and item.get('summary'):
            val = item['summary']
            if key == 'platform_voucher' and extra_sum:
                val = f"{val} + 追加：{extra_sum}"
            parts.append(f"{label}：{val}")
    if extra_sum and not (isinstance(cfgs.get('platform_voucher'), dict) and cfgs['platform_voucher'].get('summary')):
        parts.append(f"大券：追加：{extra_sum}")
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
    pve = cfgs.get('platform_voucher_extra') if isinstance(cfgs.get('platform_voucher_extra'), dict) else {}
    topup = ix.number(pv.get('topup'))
    new_topup = ix.number(pv.get('new_customer_topup'))
    ele_extra_max = ix.number(pve.get('max_total_amount'))
    ele_smart_max = ix.number(pve.get('smart_max'))
    ele_new_extra = ix.number(pve.get('new_customer_extra'))
    if ticket_down:
        if topup and topup >= 1.5:
            hints.append(f"当前神券全时段追补 {topup:g} 元偏高，可评估是否收窄追补或限定高客单门槛")
        elif platform == '淘宝闪购' and ((ele_smart_max and ele_smart_max >= 2.0) or (ele_extra_max and ele_extra_max >= 2.5)):
            hints.append(f"当前淘宝爆单红包追加出资偏高（{pve.get('summary')}），可评估是否下调追加上限或出资比例")
        else:
            hints.append('结合实盘活动拆项复核大券、一口价与折扣商品占比是否抬升')
    elif order_conv_down:
        if not cfgs.get('new_customer') and (not new_topup) and (not ele_new_extra):
            hints.append('当前无门店新客立减或新客追补，若新客下单率偏低可作为排查方向')
        else:
            hints.append('对照减配送费、大券门槛与折扣展示是否具备商圈竞争力')
    if not hints:
        hints.append('核对在跑活动配置与实盘成本结构')
    return '；'.join(hints) + '（仅分析建议，不自动改动线上活动）'


def _fmt_expire(cfg):
    if not isinstance(cfg, dict):
        return '—'
    end_d = cfg.get('end_date')
    if cfg.get('auto_renew'):
        return (end_d + '（自动延期）') if end_d else '长期有效'
    return (end_d + '（未开自动延期）') if end_d else '—'


def _pair_health(row, store, platform):
    """Evaluate online status for a single (store, platform) pair."""
    if not row:
        return 'alert', [f'缺少{platform}活动快照']
    reasons = []
    level = 'online'
    if row.get('status') != 'ok':
        level = 'alert'
        reasons.append(f'{platform}采集不完整')
    cfgs = row.get('configs') or {}
    # 核心必配活动：满减、减配送费
    missing = []
    if not cfgs.get('manjian'):
        missing.append('满减')
    if not cfgs.get('delivery_discount'):
        missing.append('减配送费')
    if missing:
        level = 'alert'
        reasons.append(f"{platform}缺少{'/'.join(missing)}")
    for e in (row.get('expiring_soon') or []):
        msg = f"{platform}{e.get('activity')}将于{e.get('end_date')}到期(剩{e.get('days_left')}天)"
        reasons.append(msg)
        if e.get('level') == 'P0':
            level = 'alert'
        elif level == 'online':
            level = 'warn'
    for d in (row.get('diff') or []):
        reasons.append(f"{platform}{d.get('activity')}变动({d.get('before')}→{d.get('after')})")
        if level == 'online':
            level = 'warn'
    return level, reasons


def _extract_perf_item(perf, keyword):
    if not isinstance(perf, dict):
        return None
    for b in perf.get('breakdown') or []:
        if keyword in str(b.get('name') or ''):
            return b
    return None


def overview(root):
    """Build sanitized read-only overview & cross-store comparisons for the owner workbench."""
    doc = load_latest(root)
    if not doc:
        return None
    row_map = {}
    stores = {}
    for r in doc.get('rows', []):
        s = r.get('store')
        p = r.get('platform')
        if not s or not p:
            continue
        row_map[(s, p)] = r
        stores.setdefault(s, {})[p] = {
            'status': r.get('status'),
            'configSummary': _format_configs(r.get('configs')),
            'perfSummary': _format_breakdown(r.get('performance')) if isinstance(r.get('performance'), dict) else '',
            'expiring': r.get('expiring_soon') or [],
            'diff': r.get('diff') or [],
        }

    # 全品牌 16 店在线健康体检 + 按活动维度的跨门店横向对比表
    online_pairs = warn_pairs = alert_pairs = 0
    abnormal = []
    voucher_rows = []
    delivery_rows = []
    manjian_rows = []
    discount_rows = []
    other_rows = []
    store_matrix = []

    for s in ix.STORES:
        mt = row_map.get((s, '美团'))
        ele = row_map.get((s, '淘宝闪购'))
        mt_lvl, mt_reasons = _pair_health(mt, s, '美团')
        ele_lvl, ele_reasons = _pair_health(ele, s, '淘宝闪购')

        for plat, lvl, rs in (('美团', mt_lvl, mt_reasons), ('淘宝闪购', ele_lvl, ele_reasons)):
            if lvl == 'online':
                online_pairs += 1
            elif lvl == 'warn':
                warn_pairs += 1
            else:
                alert_pairs += 1
            if lvl in ('alert', 'warn') and rs:
                abnormal.append({'level': 'P0' if lvl == 'alert' else 'P1', 'store': s, 'platform': plat, 'reason': '；'.join(rs)})

        pair_state = '异常' if 'alert' in (mt_lvl, ele_lvl) else '关注' if 'warn' in (mt_lvl, ele_lvl) else '正常在线'
        all_notes = mt_reasons + ele_reasons

        mt_cfg = (mt or {}).get('configs') or {}
        ele_cfg = (ele or {}).get('configs') or {}
        mt_perf = (mt or {}).get('performance') if isinstance((mt or {}).get('performance'), dict) else None

        # 1. 神券（含特殊补贴/追补）跨门店对比
        mt_pv = mt_cfg.get('platform_voucher') if isinstance(mt_cfg.get('platform_voucher'), dict) else {}
        ele_pv = ele_cfg.get('platform_voucher') if isinstance(ele_cfg.get('platform_voucher'), dict) else {}
        ele_pve = ele_cfg.get('platform_voucher_extra') if isinstance(ele_cfg.get('platform_voucher_extra'), dict) else {}
        mt_topup = ix.number(mt_pv.get('topup'))
        mt_new_topup = ix.number(mt_pv.get('new_customer_topup'))
        ele_extra_amt = ix.number(ele_pve.get('max_total_amount')) or 0.0
        special_parts = []
        if mt_pv.get('supports_pickup'):
            special_parts.append('支持自取神券')
        if mt_pv.get('diff_topup'):
            special_parts.append(f"基础神券差异追补+{mt_pv['diff_topup']:g}元")
        sq_perf = _extract_perf_item(mt_perf, '神券')
        if sq_perf and ix.number(sq_perf.get('avg_cost')) is not None:
            special_parts.append(f"昨日实盘单均¥{sq_perf['avg_cost']:g}")
        elif (mt or {}).get('source') == 'meituan_direct' and not mt_pv:
            special_parts.append('独立账号实盘生效')
        mt_base = mt_pv.get('base_range') or ('独立账号(见实盘)' if (mt or {}).get('source') == 'meituan_direct' else '未采集')
        ele_expire = _fmt_expire(ele_pv)
        ele_extra_expire = _fmt_expire(ele_pve) if ele_pve else '—'
        if ele_pve and ele_pve.get('end_date') and ele_pv.get('end_date') and ele_pve.get('end_date') != ele_pv.get('end_date'):
            ele_expire_display = f"红包 {ele_pv['end_date']} / 追加 {ele_pve['end_date']}"
        else:
            ele_expire_display = ele_extra_expire if ele_pve else ele_expire
        voucher_rows.append({
            'store': s,
            'state': pair_state,
            'mtBase': mt_base,
            'mtTopup': mt_topup,
            'mtNewTopup': mt_new_topup,
            'mtSpecial': '；'.join(special_parts) or '—',
            'eleVoucher': ele_pv.get('summary') or '未采集',
            'eleExtra': ele_pve.get('summary') or '无追加',
            'eleExtraAmount': round(ele_extra_amt, 2),
            'eleExtraExpire': ele_extra_expire,
            'eleExpire': ele_expire_display,
            'note': '；'.join(all_notes[:2]) or '正常',
            'sortKey': (mt_topup or 0) + (mt_new_topup or 0) + ele_extra_amt,
        })

        # 2. 减配送费跨门店对比
        mt_dl = mt_cfg.get('delivery_discount') if isinstance(mt_cfg.get('delivery_discount'), dict) else {}
        ele_dl = ele_cfg.get('delivery_discount') if isinstance(ele_cfg.get('delivery_discount'), dict) else {}
        mt_mc = ix.number(mt_dl.get('merchant_cost'))
        mt_pc = ix.number(mt_dl.get('platform_cost'))
        mt_split = f"商¥{mt_mc:g} / 美¥{mt_pc:g}" if (mt_mc is not None and mt_pc is not None) else '全商补或未拆分'
        dl_alert = any(e.get('activity') == '减配送费' for e in ((mt or {}).get('expiring_soon') or []) + ((ele or {}).get('expiring_soon') or []))
        delivery_rows.append({
            'store': s,
            'state': '异常' if (not mt_dl or not ele_dl) else ('关注' if dl_alert else '正常在线'),
            'mtSummary': mt_dl.get('summary') or '缺失',
            'mtAmount': ix.number(mt_dl.get('discount_amount')) or 0,
            'mtSplit': mt_split if mt_dl else '—',
            'mtExpire': _fmt_expire(mt_dl),
            'eleSummary': ele_dl.get('summary') or '缺失',
            'eleExpire': _fmt_expire(ele_dl),
            'hasRisk': (not mt_dl or not ele_dl or dl_alert),
        })

        # 3. 店铺满减跨门店对比
        mt_mj = mt_cfg.get('manjian') if isinstance(mt_cfg.get('manjian'), dict) else {}
        ele_mj = ele_cfg.get('manjian') if isinstance(ele_cfg.get('manjian'), dict) else {}
        manjian_rows.append({
            'store': s,
            'state': '异常' if (not mt_mj or not ele_mj) else '正常在线',
            'mtSummary': mt_mj.get('summary') or '缺失',
            'mtExtra': ('流量助手已开' if mt_mj.get('flow_helper') else '流量助手关') if 'flow_helper' in mt_mj else '—',
            'mtExpire': _fmt_expire(mt_mj),
            'eleSummary': ele_mj.get('summary') or '缺失',
            'eleExpire': _fmt_expire(ele_mj),
        })

        # 4. 折扣商品 / 一口价跨门店对比
        mt_dc = mt_cfg.get('product_discount') if isinstance(mt_cfg.get('product_discount'), dict) else {}
        mt_fp = mt_cfg.get('fixed_price') if isinstance(mt_cfg.get('fixed_price'), dict) else {}
        sqs_perf = _extract_perf_item(mt_perf, '神抢手')
        dc_perf = _extract_perf_item(mt_perf, '折扣')
        mt_dc_str = mt_dc.get('summary') or ('全店生效' if mt else '—')
        if dc_perf and ix.number(dc_perf.get('merchant_cost')) is not None:
            mt_dc_str += f"（昨¥{dc_perf['merchant_cost']:g}）"
        mt_fp_str = mt_fp.get('summary') or (f"昨日实盘¥{sqs_perf['merchant_cost']:g}" if sqs_perf and ix.number(sqs_perf.get('merchant_cost')) is not None else '见总部/实盘')
        discount_rows.append({
            'store': s,
            'mtDiscount': mt_dc_str,
            'mtFixed': mt_fp_str,
            'eleDiscount': '全店特价菜生效（总部批次+单店）' if ele else '—',
            'eleFixed': '超抢手/全国商品兑换券' if ele else '—',
        })

        # 5. 新客 / 收藏 / 急送等长尾活动跨门店对比
        mt_others = []
        if isinstance(mt_cfg.get('new_customer'), dict):
            mt_others.append(mt_cfg['new_customer'].get('summary', '门店新客立减'))
        if isinstance(mt_cfg.get('coupon'), dict):
            mt_others.append('收藏/券：' + mt_cfg['coupon'].get('summary', ''))
        if isinstance(mt_cfg.get('quick_delivery'), dict):
            mt_others.append(mt_cfg['quick_delivery'].get('summary', '1对1急送'))
        ele_others = []
        if isinstance(ele_cfg.get('new_customer'), dict):
            ele_others.append(ele_cfg['new_customer'].get('summary', '门店新客立减'))
        if isinstance(ele_cfg.get('coupon'), dict):
            ele_others.append('关注有礼：' + ele_cfg['coupon'].get('summary', ''))
        other_rows.append({
            'store': s,
            'mtOther': '；'.join(mt_others) or '无',
            'eleOther': '；'.join(ele_others) or '无',
        })

        # 全门店汇总矩阵
        mt_sq_brief = (
            f"追补{mt_topup:g} / 新客{mt_new_topup:g}" if (mt_topup is not None and mt_new_topup is not None)
            else (f"单均¥{sq_perf['avg_cost']:g}" if sq_perf and ix.number(sq_perf.get('avg_cost')) is not None else mt_base)
        )
        ele_v_brief = (
            f"阶梯爆涨 + {ele_pve['summary']}" if ele_pve.get('summary')
            else ('阶梯爆涨(5-22元)' if ele_pv else '缺失')
        )
        store_matrix.append({
            'store': s,
            'state': pair_state,
            'mtVoucher': mt_sq_brief,
            'mtDelivery': mt_dl.get('summary') or '缺失',
            'eleVoucher': ele_v_brief,
            'eleDelivery': '0-4km减6 / 4-10km减4.5' if ele_dl else '缺失',
            'note': '；'.join(all_notes[:2]) or '全部正常在线',
        })

    # 神券对比默认按总追补额度降序；减配送费优先展示有风险的门店再按立减降序
    voucher_rows.sort(key=lambda r: (r['state'] == '异常', r['sortKey']), reverse=True)
    delivery_rows.sort(key=lambda r: (r['hasRisk'], r['mtAmount']), reverse=True)
    store_matrix.sort(key=lambda r: ({'异常': 0, '关注': 1, '正常在线': 2}[r['state']], r['store']))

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
        'health': {
            'onlinePairs': online_pairs,
            'warnPairs': warn_pairs,
            'alertPairs': alert_pairs,
            'expectedPairs': len(ix.STORES) * 2,
            'allOnline': alert_pairs == 0 and online_pairs + warn_pairs == len(ix.STORES) * 2,
            'abnormal': abnormal[:30],
        },
        'compare': {
            'voucher': voucher_rows,
            'delivery': delivery_rows,
            'manjian': manjian_rows,
            'discount': discount_rows,
            'other': other_rows,
        },
        'matrix': store_matrix,
        'warnings': (doc.get('warnings') or [])[:20],
        'changes': (doc.get('changes') or [])[:20],
        'errors': (doc.get('errors') or [])[:10],
        'summaries': summaries,
        'stores': stores,
    }
