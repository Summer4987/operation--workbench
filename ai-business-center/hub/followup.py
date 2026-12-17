"""Read-only answers to owner follow-ups. Never treat free text as commands."""
import re
from datetime import date

import activity_audit
import diagnosis
import evidence
import insights as ix

DATE = re.compile(
    r'(?<!\d)(?:(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})(?:[日号])?'
    r'|(\d{1,2})[-月/](\d{1,2})(?:[日号])?'
    r'|(\d{1,2})[日号])'
)
WEEKDAYS = '一二三四五六日'

WRITE_ACTION = re.compile(
    r'帮我(?:改|调|充|发|退|下架|上架|暂停|关闭|开启)'
    r'|(?<!有没有)(?<!是否)(?<!有无)(?:改价|调整预算|调预算|加预算|减预算|充值|发布|退款|下架|上架)'
)
TREND_RE = re.compile(
    r'近一周|最近一周|过去一周|这一周|这周|本周|上周汇总|一周的数据|一周数据|一周.{0,8}(?:变化|趋势|数据|情况|表现|转化)'
    r'|近两周|近14天|近十四天|近7天|近七天|近5天|近五天|近3天|近三天|最近几天|近几天|连续几天|逐日|趋势'
)
PROMO_RE = re.compile(r'推广|投放|点金|出价|消耗|预算|受限|封顶|余额|花满|花完|竞价|ROI|roi')
ACTIVITY_RE = re.compile(r'活动|满减|减配|神券|神抢手|折扣|补贴|商补|优惠|一口价|复购券|首单券|满赠')
REVIEW_RE = re.compile(r'差评|评价|评分|客诉|投诉|负面反馈')
TICKET_RE = re.compile(r'客单|单均|实付|大单|客单价|人均|套餐结构')
DISH_PERIOD_RE = re.compile(r'菜品|主餐|单品|哪[些道个]?菜|卖得|销量|分时|时段|午餐|晚餐|午高峰|晚高峰|下午茶')
ALLOWED_FALLBACK = re.compile(
    r'新客|老客|新老|分析|文字|结论|原因|数据|淘宝|闪购|饿了么|美团|平台|两边|单量|订单|收入|下单|转化|进店|曝光|经营|客单|推广|投放|活动|毛利|有没有问题|正常|对比|昨日|昨天|前天|次日|第二天|恢复|差评|菜品|趋势'
)

CONFIG_KEYS = (
    ('manjian', '满减'),
    ('delivery_discount', '减配'),
    ('platform_voucher', '大券'),
    ('platform_voucher_extra', '追加大券'),
    ('product_discount', '折扣'),
    ('fixed_price', '一口价'),
    ('new_customer', '新客'),
    ('coupon', '券/收藏'),
    ('quick_delivery', '急送'),
)


def _clean_store(name):
    if not name:
        return ''
    name = str(name).strip()
    return '丽泽' if name == '丽泽门店' else name.removesuffix('店')


def requested_day(text, t):
    ref = date.fromisoformat(t['feedbackDay'])
    original = date.fromisoformat(t['observed'])
    days = []
    for m in DATE.finditer(text):
        if m[1]:
            year, month, day = int(m[1]), int(m[2]), int(m[3])
        elif m[4]:
            month, day = int(m[4]), int(m[5])
            year = ref.year - int(month > ref.month)
        else:
            year, month, day = original.year, original.month, int(m[6])
        days.append(date(year, month, day).isoformat())
    for word, n in [('昨天', 1), ('昨日', 1), ('前天', 2), ('前日', 2), ('今天', 0), ('今日', 0), ('次日', -1), ('第二天', -1)]:
        if word in text:
            days.append(ix.shift(t['observed'], 1) if n < 0 else ix.shift(ref.isoformat(), -n))
    if len(set(days)) > 1:
        raise ValueError()
    return days[0] if days else t['observed']


def _target_platforms(text, t):
    requested = [p for p, pat in zip(ix.PLATFORMS, ('美团', '淘宝|闪购|饿了么')) if re.search(pat, text)]
    default_p = t['title'].split(' · ')[0]
    if default_p not in ix.PLATFORMS:
        default_p = ix.PLATFORMS[0]
    focus = requested[0] if len(requested) == 1 else default_p
    other = next(k for k in ix.PLATFORMS if k != focus)
    return focus, other, len(requested) == 1


def _trend_window(text):
    if re.search(r'近两周|近14天|近十四天', text):
        return 14
    if re.search(r'近3天|近三天', text):
        return 3
    if re.search(r'近5天|近五天', text):
        return 5
    return 7


def _load_bid_meal(root, store, platform, day, meal):
    folder = root / 'outputs/bid_ai'
    tag = 'mt:' if platform == '美团' else 'el:'
    for suffix, is_review in (('review', True), ('exception', False)):
        doc = ix.load(folder / f'{day}-{meal}-{suffix}.json')
        rows = doc.get('rows')
        if not isinstance(rows, dict):
            continue
        for k, r in rows.items():
            if not k.startswith(tag) or not isinstance(r, dict):
                continue
            if _clean_store(r.get('name', '')) == store:
                return dict(r, _key=k, _review=is_review, _at=str(doc.get('at') or ''))
    return None


def _fmt_yuan(fen):
    return None if fen is None else round(fen / 100.0, 2)


def _promo_analysis(root, rows, store, platform, other, day, explicit_single):
    """Build focused promo pacing & restriction analysis for a single day."""
    lunch = _load_bid_meal(root, store, platform, day, 'lunch')
    dinner = _load_bid_meal(root, store, platform, day, 'dinner')
    prev_day = ix.shift(day, -7)
    a = rows.get((store, platform, prev_day), {})
    b = rows.get((store, platform, day), {})

    issues = []
    mild = []
    meal_lines = []
    proof = [f'{store} · {platform}推广排查 · {day}']

    lunch_spend = lunch_plan = None
    cum_spend = cum_plan = None

    if lunch:
        snap = lunch.get('lastSnapshot') or []
        if len(snap) >= 2 and snap[0] is not None and snap[1] is not None:
            lunch_spend, lunch_plan = snap[0], snap[1]
            gap = lunch_spend - lunch_plan
            bid_s = f'，末次出价 {snap[2]/100:.2f} 元' if len(snap) >= 3 and snap[2] is not None else ''
            flags = [f for f in (lunch.get('flags') or []) if f in ('封顶落后', '连续读数不增', '多次反向', '加价后缺口扩大')]
            severe = [f for f in flags if f != '多次反向']
            if lunch.get('paused'):
                issues.append('午餐处于暂停状态')
            if lunch.get('fundsExhausted'):
                issues.append('午餐余额耗尽')
            if severe:
                issues.append('午餐出现' + '、'.join(severe))
            elif gap <= -500:
                issues.append(f'午餐消耗落后计划 {abs(gap)/100:.2f} 元')
            if '多次反向' in flags:
                mild.append(f'午餐调价出现多次反向（反转 {lunch.get("reversals", 0)} 次）')
            flag_s = '，标记：' + '、'.join(flags) if flags else '，无异常标记'
            src_note = '' if lunch['_review'] else '（盘中异常快照）'
            status_s = '余额耗尽' if lunch.get('fundsExhausted') else ('已暂停' if lunch.get('paused') else '余额正常')
            meal_lines.append(
                f'午餐{src_note}：实际 {lunch_spend/100:.2f} / 计划 {lunch_plan/100:.2f} 元（差 {gap/100:+.2f} 元）{bid_s}，{status_s}{flag_s}。'
            )
            proof.append(
                f'午餐复盘　实耗 {lunch_spend/100:.2f} / 计划 {lunch_plan/100:.2f} 元，调价 {len(lunch.get("edits") or [])} 次、反转 {lunch.get("reversals", 0)} 次，记录点 {len(lunch.get("points") or [])} 个，flags={flags or "无"}。'
            )

    if dinner:
        snap = dinner.get('lastSnapshot') or []
        if len(snap) >= 2 and snap[0] is not None and snap[1] is not None:
            cum_spend, cum_plan = snap[0], snap[1]
            if lunch_spend is not None and lunch_plan is not None and cum_plan >= lunch_plan:
                d_spend = cum_spend - lunch_spend
                d_plan = cum_plan - lunch_plan
            else:
                d_spend, d_plan = cum_spend, cum_plan
            gap = d_spend - d_plan
            q = dinner.get('quality') or {}
            flags = [f for f in (dinner.get('flags') or []) if f in ('封顶落后', '连续读数不增', '多次反向', '加价后缺口扩大')]
            severe = [f for f in flags if f != '多次反向']
            ceil_min = q.get('ceilingMinutes') or 0
            if dinner.get('paused'):
                issues.append('晚餐处于暂停状态')
            if dinner.get('fundsExhausted'):
                issues.append('晚餐余额耗尽')
            if severe:
                issues.append('晚餐出现' + '、'.join(severe))
            elif gap <= -500:
                issues.append(f'晚餐消耗落后计划 {abs(gap)/100:.2f} 元')
            if ceil_min >= 30:
                issues.append(f'晚餐触顶 {ceil_min} 分钟')
            elif ceil_min > 0:
                mild.append(f'晚餐短暂触顶 {ceil_min} 分钟')
            if '多次反向' in flags:
                mild.append(f'晚餐调价出现多次反向（反转 {dinner.get("reversals", 0)} 次）')
            bid_range = ''
            if q.get('minBid') is not None and q.get('maxBid') is not None:
                bid_range = f'，出价区间 {q["minBid"]/100:.2f}~{q["maxBid"]/100:.2f} 元'
            if len(snap) >= 3 and snap[2] is not None:
                bid_range += f'（末次 {snap[2]/100:.2f} 元）'
            ceil_s = f'，触顶 {ceil_min} 分钟' if 'ceilingMinutes' in q else ''
            flag_s = '，标记：' + '、'.join(flags) if flags else '，无异常标记'
            src_note = '' if dinner['_review'] else '（盘中异常快照）'
            status_s = '余额耗尽' if dinner.get('fundsExhausted') else ('已暂停' if dinner.get('paused') else '余额正常')
            meal_lines.append(
                f'晚餐{src_note}：本餐 {d_spend/100:.2f} / 计划 {d_plan/100:.2f} 元（差 {gap/100:+.2f} 元；全天累计 {cum_spend/100:.2f} / {cum_plan/100:.2f} 元）{bid_range}{ceil_s}，{status_s}{flag_s}。'
            )
            proof.append(
                f'晚餐复盘　全天实耗 {cum_spend/100:.2f} / 计划 {cum_plan/100:.2f} 元，本餐 {d_spend/100:.2f} / {d_plan/100:.2f} 元，触顶 {ceil_min} 分钟，开场确认={q.get("openingConfirmed")}，调价 {len(dinner.get("edits") or [])} 次，flags={flags or "无"}。'
            )

    # Daily promo ROI metrics
    sp0, sp1 = a.get('spend'), b.get('spend')
    pv0, pv1 = a.get('promo_visits'), b.get('promo_visits')
    roi0, roi1 = a.get('roi'), b.get('roi')
    eff_bits = []
    if sp1 is not None:
        eff_bits.append(f'推广花费 {sp0:.2f} → {sp1:.2f} 元' if sp0 is not None else f'推广花费 {sp1:.2f} 元')
    if pv1 is not None:
        if pv0 is not None:
            eff_bits.append(f'推广进店 {pv0:g} → {pv1:g} 人（{pv1-pv0:+g}）')
        else:
            eff_bits.append(f'推广进店 {pv1:g} 人')
    if sp1 and pv1:
        c1 = sp1 / pv1
        if sp0 and pv0:
            c0 = sp0 / pv0
            eff_bits.append(f'单次进店成本 {c0:.2f} → {c1:.2f} 元（{(c1/c0-1)*100:+.1f}%）')
        else:
            eff_bits.append(f'单次进店成本 {c1:.2f} 元')
    if roi1 is not None:
        eff_bits.append(f'估算 ROI {roi0:.2f} → {roi1:.2f}' if roi0 is not None else f'估算 ROI {roi1:.2f}')
    eff_line = (f'对比上周同日（{prev_day[5:]}）：' + '，'.join(eff_bits) + '。') if eff_bits else ''
    if eff_line:
        proof.append('日报推广　' + eff_line)

    # Check other platform for notable restriction (concise side note)
    other_note = ''
    ol = _load_bid_meal(root, store, other, day, 'lunch')
    od = _load_bid_meal(root, store, other, day, 'dinner')
    other_issues = []
    for label_m, rec in (('午餐', ol), ('晚餐', od)):
        if not rec:
            continue
        f_list = [f for f in (rec.get('flags') or []) if f in ('封顶落后', '连续读数不增', '加价后缺口扩大')]
        if rec.get('fundsExhausted'):
            other_issues.append(f'{label_m}余额耗尽')
        if f_list:
            other_issues.append(f'{label_m}' + '、'.join(f_list))
        q = rec.get('quality') or {}
        if (q.get('ceilingMinutes') or 0) >= 20:
            other_issues.append(f'{label_m}触顶 {q["ceilingMinutes"]} 分钟')
    if other_issues:
        other_note = f'（另附参考：同日{other}出现' + '，'.join(other_issues) + '。）'
        proof.append(f'{other}同日参考　' + '；'.join(other_issues))

    if not meal_lines and not eff_bits:
        return None

    # Verdict
    if not meal_lines:
        verdict = f'{day[5:]} {store}{platform}缺少盘中调价复盘记录，无法直接判定是否触顶或限流；按日报数据看，{eff_line}'
        action = f'建议去{platform}点金/推广后台核对当日分时段消耗曲线、封顶价和余额记录。'
    elif issues:
        verdict = f'{day[5:]} {store}{platform}推广存在受限/执行异常：' + '；'.join(issues) + '。'
        if cum_spend is not None and cum_plan:
            verdict += f'全天实际消耗 {cum_spend/100:.2f} / 计划 {cum_plan/100:.2f} 元（完成率 {cum_spend/cum_plan:.0%}）。'
        action = f'先排查{platform}推广受限原因（封顶出价、定向范围或账户余额），恢复正常消耗后再看进店和下单变化。'
    else:
        ratio_s = f'全天预算基本花满（{cum_spend/100:.2f} / {cum_plan/100:.2f} 元，完成率 {cum_spend/cum_plan:.0%}）' if (cum_spend is not None and cum_plan) else '各餐段消耗接近计划'
        mild_s = ('仅出现轻度波动：' + '；'.join(mild) + '，不影响全天投放。') if mild else '午、晚餐均无异常标记。'
        verdict = f'{day[5:]} {store}{platform}推广未见受限，投放整体正常：{ratio_s}，余额未耗尽，未出现封顶落后或停投。{mild_s}'
        action = f'{platform}推广端本身正常，掉单/波动不是投放受限引起，暂无需加预算或抬封顶；重点转回排查进店后的转化（首屏展示、券后价与主力菜）。'

    if other_note:
        action += other_note

    sections = [('推广排查结论', verdict)]
    if meal_lines:
        sections.append(('分餐段执行', ' '.join(meal_lines)))
    if eff_line:
        sections.append(('推广效率对比', eff_line))
    return dict(sections=sections, action=action, proof=proof, restricted=bool(issues))


def _activity_analysis(root, store, platform, day):
    """Build focused activity config & subsidy audit for a single day."""
    row, doc = activity_audit.row_for(root, store, platform, day)
    if not row:
        return dict(
            sections=[('活动核查结论', f'{day[5:]} 尚未采集到 {store}{platform} 的活动巡检快照，暂时无法核对线上活动配置是否变化。')],
            action=f'请在{platform}商家后台核对满减、减配、神券和老客复购券配置，或等待活动巡检补采后重查。',
            proof=[f'活动巡检　{day} {store}{platform} 缺少活动快照。'],
        )

    # Find best comparison day: prefer day-7, else most recent earlier day within 1..6 days
    prev_day = ix.shift(day, -7)
    prev_row, _ = activity_audit.row_for(root, store, platform, prev_day)
    cmp_note = f'上周同日（{prev_day[5:]}）'
    if not prev_row:
        for step in range(1, 7):
            cand = ix.shift(day, -step)
            r_cand, _ = activity_audit.row_for(root, store, platform, cand)
            if r_cand:
                prev_day, prev_row = cand, r_cand
                cmp_note = f'最近可比日（{cand[5:]}，因缺少上周同日活动快照）'
                break

    cfgs = row.get('configs') if isinstance(row.get('configs'), dict) else {}
    prev_cfgs = prev_row.get('configs') if isinstance(prev_row, dict) and isinstance(prev_row.get('configs'), dict) else None

    current_items = []
    diffs = []
    for k, label in CONFIG_KEYS:
        cur_v = (cfgs.get(k) or {}).get('summary', '').strip() if isinstance(cfgs.get(k), dict) else ''
        if cur_v:
            current_items.append(f'{label}：{cur_v}')
        if prev_cfgs is not None:
            old_v = (prev_cfgs.get(k) or {}).get('summary', '').strip() if isinstance(prev_cfgs.get(k), dict) else ''
            if cur_v != old_v:
                diffs.append(f'{label}（{old_v or "无"} → {cur_v or "无"}）')

    perf = row.get('performance') if isinstance(row.get('performance'), dict) else {}
    perf_bits = []
    if perf.get('merchant_cost') is not None:
        orders = ix.number(perf.get('orders'))
        mc = ix.number(perf.get('merchant_cost'))
        avg = ix.number(perf.get('avg_merchant_cost'))
        rate = ix.number(perf.get('activity_rate'))
        head = []
        if orders is not None:
            head.append(f'活动单 {orders:g}')
        if mc is not None:
            head.append(f'商补 {mc:,.2f} 元')
        if avg is not None:
            head.append(f'单均商补 {avg:.2f} 元')
        if rate is not None:
            head.append(f'活动力度 {rate:.1%}')
        perf_bits.append('、'.join(head))
        prev_perf = prev_row.get('performance') if isinstance(prev_row, dict) and isinstance(prev_row.get('performance'), dict) else {}
        if prev_perf.get('activity_rate') is not None and rate is not None:
            old_r = float(prev_perf['activity_rate'])
            perf_bits.append(f'对比 {prev_day[5:]} 活动力度 {old_r:.1%} → {rate:.1%}（{(rate-old_r)*100:+.1f} 个百分点）')
        top_bd = []
        for b in (perf.get('breakdown') or [])[:4]:
            nm = str(b.get('name') or '').strip()
            cost = ix.number(b.get('merchant_cost'))
            sh = ix.number(b.get('cost_share'))
            if nm and cost is not None:
                top_bd.append(f'{nm} {cost:,.2f}元({sh:.1%})' if sh is not None else f'{nm} {cost:,.2f}元')
        if top_bd:
            perf_bits.append('主要拆项：' + '，'.join(top_bd))

    if prev_cfgs is None:
        verdict = f'{day[5:]} {store}{platform}已有当日活动快照，但缺少历史对照日，无法直接比对配置变动。'
    elif diffs:
        verdict = f'对比{cmp_note}，{store}{platform}活动配置有变化：' + '；'.join(diffs) + '。'
    else:
        verdict = f'对比{cmp_note}，{store}{platform}已采集的常规活动配置（满减、减配、折扣等）未见变化。'

    verdict += '（说明：活动巡检主要覆盖满减/减配/折扣/大券及商补拆项，不单独拆出老客定向复购券或私域领券门槛。）'

    detail_parts = []
    if current_items:
        detail_parts.append('当前配置：' + '；'.join(current_items) + '。')
    if perf_bits:
        detail_parts.append('单店实盘：' + '；'.join(perf_bits) + '。')

    action = (
        f'如重点关注老客复购转化，建议在{platform}商家后台补充核对老客专享券/复购券的发放门槛、到期状态及神券补贴档位。'
        if not diffs
        else f'优先复核发生变动的活动项（{"、".join(diffs)}）对到手价和客群转化的影响，确认后再决定是否回调。'
    )
    proof = [f'活动核查　{day} {store}{platform}：' + (activity_audit.summarize(root, store, platform, day) or '无摘要')]
    if prev_row:
        proof.append(f'对照日活动　{prev_day} {store}{platform}：' + (activity_audit.summarize(root, store, platform, prev_day) or '无摘要'))

    sections = [('活动核查结论', verdict)]
    if detail_parts:
        sections.append(('活动配置与变化', ' '.join(detail_parts)))
    return dict(sections=sections, action=action, proof=proof)


def _avg(vals):
    clean = [v for v in vals if v is not None]
    return sum(clean) / len(clean) if clean else None


def _answer_trend(root, rows, store, platform, other, end_day, days_n, text, explicit_single):
    """Build multi-day (3/5/7/14d) trend analysis from local daily reports."""
    cur_days = [ix.shift(end_day, -i) for i in range(days_n - 1, -1, -1)]
    prev_days = [ix.shift(end_day, -i) for i in range(days_n * 2 - 1, days_n - 1, -1)]

    def collect(p, dlist):
        return [(d, rows.get((store, p, d), {})) for d in dlist]

    cur = collect(platform, cur_days)
    prev = collect(platform, prev_days)
    valid_cur = [(d, r) for d, r in cur if r.get('orders') is not None]
    if not valid_cur:
        return None, f'{store}{platform} 缺少 {cur_days[0]} 至 {end_day} 的经营日报，暂时无法汇总近 {days_n} 天趋势。'

    ask_conv = bool(re.search(r'新客|老客|新老|转化|下单率|进店', text))
    ask_promo = bool(PROMO_RE.search(text))
    header = f'{store} · {platform}近 {days_n} 天趋势（{cur_days[0][5:]} 至 {end_day[5:]}）'
    proof = [header]

    # Build day-by-day rows for proof and brief
    daily_lines = []
    for d, r in cur:
        wd = WEEKDAYS[date.fromisoformat(d).weekday()]
        if r.get('orders') is None:
            daily_lines.append(f'{d[5:]}（周{wd}）缺日报')
            continue
        nc, oc, tc = r.get('new_customer_order_conversion'), r.get('old_customer_order_conversion'), r.get('order_conversion')
        bits = [f'{r["orders"]:g}单']
        if ask_conv or (nc is not None and oc is not None):
            if nc is not None:
                bits.append(f'新客 {nc:.2%}')
            if oc is not None:
                bits.append(f'老客 {oc:.2%}')
            if tc is not None:
                bits.append(f'整体 {tc:.2%}')
        elif ask_promo:
            if r.get('spend') is not None:
                bits.append(f'推广 {r["spend"]:.1f}元')
            if r.get('promo_visits') is not None:
                bits.append(f'进店 {r["promo_visits"]:g}')
            if r.get('roi') is not None:
                bits.append(f'ROI {r["roi"]:.2f}')
        else:
            if r.get('income') is not None:
                bits.append(f'收入 {r["income"]:,.0f}元')
            if tc is not None:
                bits.append(f'下单率 {tc:.2%}')
        daily_lines.append(f'{d[5:]}（周{wd}）' + ' · '.join(bits))

    proof.append(f'{platform} 近 {days_n} 天逐日明细：')
    proof.extend(daily_lines)

    # Compute conversion trend summary
    conclusions = []
    action = ''
    if ask_conv:
        new_vals = [(d, r['new_customer_order_conversion']) for d, r in cur if r.get('new_customer_order_conversion') is not None]
        old_vals = [(d, r['old_customer_order_conversion']) for d, r in cur if r.get('old_customer_order_conversion') is not None]
        tot_vals = [(d, r['order_conversion']) for d, r in cur if r.get('order_conversion') is not None]
        prev_new = _avg([r.get('new_customer_order_conversion') for _, r in prev])
        prev_old = _avg([r.get('old_customer_order_conversion') for _, r in prev])
        prev_tot = _avg([r.get('order_conversion') for _, r in prev])

        if not new_vals and not old_vals:
            return None, f'{store}{platform} 近 {days_n} 天缺少新客、老客下单率数据，无法分析客群转化率趋势。'

        def stat_text(label, pairs, prev_avg):
            vals = [v for _, v in pairs]
            avg_v = sum(vals) / len(vals)
            lo_d, lo_v = min(pairs, key=lambda x: x[1])
            hi_d, hi_v = max(pairs, key=lambda x: x[1])
            last_d, last_v = pairs[-1]
            diff_prev = f'（较前 {days_n} 天均值 {prev_avg:.2%} {(avg_v - prev_avg)*100:+.2f}pp）' if prev_avg is not None else ''
            # Split weekday vs weekend when enough days
            wd_vals = [v for d, v in pairs if date.fromisoformat(d).weekday() < 5]
            we_vals = [v for d, v in pairs if date.fromisoformat(d).weekday() >= 5]
            wd_note = ''
            if len(wd_vals) >= 3 and len(we_vals) >= 1:
                wd_avg, we_avg = sum(wd_vals) / len(wd_vals), sum(we_vals) / len(we_vals)
                if abs(wd_avg - we_avg) >= 0.03:
                    wd_note = f'，工作日均值 {wd_avg:.2%} vs 周末 {we_avg:.2%}'
            return (
                f'{label}下单率近 {len(pairs)} 天均值 {avg_v:.2%}{diff_prev}，'
                f'区间 {lo_v:.2%}（{lo_d[5:]}）~ {hi_v:.2%}（{hi_d[5:]}）{wd_note}，'
                f'末日 {last_d[5:]} 为 {last_v:.2%}（较近 {len(pairs)} 天均值 {(last_v - avg_v)*100:+.2f}pp）'
            ), avg_v, prev_avg, last_v

        new_delta_pp = old_delta_pp = None
        if new_vals:
            txt, avg_n, p_n, last_n = stat_text('新客', new_vals, prev_new)
            conclusions.append(txt + '。')
            if p_n is not None:
                new_delta_pp = (avg_n - p_n) * 100
        if old_vals:
            txt, avg_o, p_o, last_o = stat_text('老客', old_vals, prev_old)
            conclusions.append(txt + '。')
            if p_o is not None:
                old_delta_pp = (avg_o - p_o) * 100
        if tot_vals:
            avg_t = sum(v for _, v in tot_vals) / len(tot_vals)
            t_cmp = f'（较前 {days_n} 天均值 {prev_tot:.2%} {(avg_t - prev_tot)*100:+.2f}pp）' if prev_tot is not None else ''
            proof.append(f'{platform} 整体下单率近 {len(tot_vals)} 天均值 {avg_t:.2%}{t_cmp}。')

        # Judge sustained vs single-day fluctuation
        if new_delta_pp is not None and old_delta_pp is not None:
            if old_delta_pp <= -1.0 and new_delta_pp <= -1.0:
                conclusions.append(f'综合判断：{platform}近 {days_n} 天新老客转化率较前 {days_n} 天同步走弱（新客 {new_delta_pp:+.2f}pp，老客 {old_delta_pp:+.2f}pp），需关注趋势性下滑而非仅看单日。')
                action = f'优先按持续性转化下滑排查{platform}：同步核对新客首屏/首单券后价与老客复购入口/券门槛，一次只试一项调整并连续观察 3~7 天。'
            elif old_delta_pp <= -1.5:
                conclusions.append(f'综合判断：{platform}近 {days_n} 天主要是老客转化走弱（{old_delta_pp:+.2f}pp），新客相对稳定（{new_delta_pp:+.2f}pp）。')
                action = f'把排查重心放在{platform}老客侧：核对老客常点菜品价格、复购券和满减门槛，暂不用盲目加新客投放替代。'
            elif new_delta_pp <= -1.5:
                conclusions.append(f'综合判断：{platform}近 {days_n} 天主要是新客转化走弱（{new_delta_pp:+.2f}pp），老客相对稳健（{old_delta_pp:+.2f}pp）。')
                action = f'把排查重心放在{platform}新客首屏与首单券后价，检查新客进店承接和主力菜性价比。'
            elif old_delta_pp >= 1.0 and new_delta_pp >= 1.0:
                conclusions.append(f'综合判断：{platform}近 {days_n} 天新老客转化率较前 {days_n} 天同步改善（新客 {new_delta_pp:+.2f}pp，老客 {old_delta_pp:+.2f}pp）。')
                action = f'转化走势向好，建议保持当前活动与主推结构稳定，避免频繁变动。'
            else:
                conclusions.append(f'综合判断：{platform}近 {days_n} 天整体均值未出现明显趋势性塌陷（新客 {new_delta_pp:+.2f}pp，老客 {old_delta_pp:+.2f}pp），近期变动更偏向日间/周末节奏波动。')
                action = f'当前未见连续性转化崩塌，建议维持基础活动稳定，持续跟踪未来 2~3 个工作日的新老客下单率是否回稳。'
        else:
            action = f'结合逐日走势继续观察 2~3 个工作日，区分周末节奏波动与真实转化下滑后再做调整。'
    else:
        ord_cur = sum(r['orders'] for _, r in valid_cur)
        inc_cur = sum(r.get('income') or 0 for _, r in valid_cur)
        valid_prev = [(d, r) for d, r in prev if r.get('orders') is not None]
        ord_prev = sum(r['orders'] for _, r in valid_prev) if len(valid_prev) == len(valid_cur) else None
        inc_prev = sum(r.get('income') or 0 for _, r in valid_prev) if len(valid_prev) == len(valid_cur) else None
        cmp_s = ''
        if ord_prev:
            cmp_s = f'（较前 {len(valid_prev)} 天 {ord_prev:g} 单变化 {(ord_cur/ord_prev-1)*100:+.1f}%，收入 {inc_cur - inc_prev:+,.2f} 元）'
        conclusions.append(
            f'{platform}近 {len(valid_cur)} 天合计 {ord_cur:g} 单（日均 {ord_cur/len(valid_cur):.1f} 单），收入 {inc_cur:,.2f} 元{cmp_s}。'
        )
        if ask_promo:
            sp_cur = sum(r.get('spend') or 0 for _, r in valid_cur if r.get('spend') is not None)
            pv_cur = sum(r.get('promo_visits') or 0 for _, r in valid_cur if r.get('promo_visits') is not None)
            if sp_cur > 0 and pv_cur > 0:
                conclusions.append(f'同期推广累计花费 {sp_cur:,.2f} 元，推广进店 {pv_cur:g} 人，均次进店成本 {sp_cur/pv_cur:.2f} 元。')
        action = f'对照逐日波动（区分工作日与周末），锁定持续低于均值的日期进一步核对活动与主餐表现。'

    # Cross-platform contrast (unless user explicitly asked only one platform)
    if not explicit_single:
        o_cur = collect(other, cur_days)
        o_prev = collect(other, prev_days)
        o_valid = [(d, r) for d, r in o_cur if r.get('orders') is not None]
        if o_valid:
            if ask_conv:
                on_cur = _avg([r.get('new_customer_order_conversion') for _, r in o_valid])
                oo_cur = _avg([r.get('old_customer_order_conversion') for _, r in o_valid])
                on_prev = _avg([r.get('new_customer_order_conversion') for _, r in o_prev])
                oo_prev = _avg([r.get('old_customer_order_conversion') for _, r in o_prev])
                bits = []
                if on_cur is not None:
                    bits.append(f'新客均值 {on_cur:.2%}' + (f'（{(on_cur-on_prev)*100:+.2f}pp）' if on_prev is not None else ''))
                if oo_cur is not None:
                    bits.append(f'老客均值 {oo_cur:.2%}' + (f'（{(oo_cur-oo_prev)*100:+.2f}pp）' if oo_prev is not None else ''))
                if bits:
                    conclusions.append(f'双平台对照：{other}同期' + '，'.join(bits) + '。')
            else:
                o_ord = sum(r['orders'] for _, r in o_valid)
                conclusions.append(f'双平台对照：{other}同期合计 {o_ord:g} 单（日均 {o_ord/len(o_valid):.1f} 单）。')
            proof.append(f'{other} 近 {days_n} 天逐日明细：')
            for d, r in o_cur:
                if r.get('orders') is None:
                    continue
                nc, oc = r.get('new_customer_order_conversion'), r.get('old_customer_order_conversion')
                extra = f' · 新客 {nc:.2%} / 老客 {oc:.2%}' if nc is not None and oc is not None else ''
                proof.append(f'{d[5:]} {r["orders"]:g}单{extra}')

    parts = [
        '趋势结论：' + ' '.join(conclusions),
        '逐日明细：\n' + '\n'.join(daily_lines),
        '明确行动建议：' + action,
    ]
    return header + '\n\n' + '\n\n'.join(parts) + diagnosis.DETAIL + '\n'.join(proof), None


def _answer_ticket(root, rows, store, platform, day):
    prev_day = ix.shift(day, -7)
    a, b = rows.get((store, platform, prev_day), {}), rows.get((store, platform, day), {})
    if any(x.get(k) is None for x in (a, b) for k in ('orders', 'income')) or min(a['orders'], b['orders']) <= 0:
        return None, f'{store}{platform} 缺少 {day} 或 {prev_day} 的可比订单和收入数据，无法拆解客单变化。'
    lead, plan, details = diagnosis.ticket(root, store, platform, (prev_day, day), a, b)
    u0, u1 = a['income'] / a['orders'], b['income'] / b['orders']
    header = f'{store} · {platform}客单排查 · {day[5:]} 对比 {prev_day[5:]}'
    parts = [
        f'客单排查：单均收入 {u0:.2f} → {u1:.2f} 元（{u1 - u0:+.2f} 元，{(u1/u0 - 1)*100:+.1f}%）。{lead}',
        '明确行动建议：' + plan,
    ]
    proof = [header, f'{platform} {prev_day} 与 {day} 订单 {a["orders"]:g} → {b["orders"]:g} 单，收入 {a["income"]:.2f} → {b["income"]:.2f} 元。'] + details
    return header + '\n\n' + '\n\n'.join(parts) + diagnosis.DETAIL + '\n'.join(proof), None


def _answer_reviews(root, rows, store, platform, other, day, explicit_single):
    prev_day = ix.shift(day, -7)
    plats = [platform] if explicit_single else [platform, other]
    lines = []
    proof = [f'{store} · 评价与客诉核查 · {day}']
    for p in plats:
        rev_now = evidence.reviews(root, store, p, day)
        rev_old = evidence.reviews(root, store, p, prev_day)
        chat_now = evidence.chats(root, store, p, day)
        r = rows.get((store, p, day), {})
        if rev_now:
            rate_s = f'，均分 {r["rating"]:.2f}' if r.get('rating') is not None else ''
            lines.append(f'{p}：{rev_now}{rate_s}。')
            proof.append(f'{p} {day} 评价：{rev_now}')
        else:
            lines.append(f'{p}：当日暂无已采集的评价样本（未记录不按零差评算）。')
        if rev_old:
            proof.append(f'{p} {prev_day} 评价对照：{rev_old}')
        if chat_now:
            lines.append(f'{p}客服会话：{chat_now}。')
            proof.append(f'{p} {day} 客服：{chat_now}')
    header = f'{store} · 差评与客诉核查 · {day[5:]}'
    has_neg = any((rows.get((store, p, day), {}).get('negative') or 0) > 0 for p in plats)
    action = (
        '优先回看低分原评价中标注的商品和配送问题，核对是否已回复与售后处理，次日复查同类反馈是否减少。'
        if has_neg
        else '当日已采样本未发现新增差评聚集；如仍怀疑履约体验问题，可到商家后台核对最新实时评价与退款原因。'
    )
    parts = ['差评核查：' + ' '.join(lines), '明确行动建议：' + action]
    return header + '\n\n' + '\n\n'.join(parts) + diagnosis.DETAIL + '\n'.join(proof), None


def _answer_dishes_period(root, rows, store, platform, other, day):
    prev_day = ix.shift(day, -7)
    days = (prev_day, day)
    a, b = rows.get((store, platform, prev_day), {}), rows.get((store, platform, day), {})
    if any(x.get(k) is None for x in (a, b) for k in ('orders', 'income')):
        return None, f'{store}{platform} 缺少 {day} 或 {prev_day} 的经营日报，无法核对菜品与时段变化。'

    ops = diagnosis.conversion(a, b)
    group = ops['group'] if ops else None
    sku = diagnosis.product(root, store, platform, days, group, (a, b))
    full_t = [diagnosis.trade(root, store, d, None) for d in days] if platform == '美团' else [None, None]
    lines = []
    proof = [f'{store} · {platform}菜品与时段核查 · {day[5:]} 对比 {prev_day[5:]}']

    if full_t[0] and full_t[1]:
        p_bits = [f'{k} {full_t[0]["periods"][k]} → {full_t[1]["periods"][k]} 单' for k in ('14 点前', '14 至 17 点', '17 点后')]
        lines.append('全店分时段有效订单：' + '，'.join(p_bits) + '。')
        proof.append('分时段明细　' + '；'.join(p_bits) + f'（采集于 {full_t[0]["at"]}、{full_t[1]["at"]}）。')

    if sku:
        lines.append(sku['note'])
        proof.extend([sku['note']] + sku['detail'])
    else:
        ea, eb = [evidence.orders(root, store, platform, d) for d in days]
        if ea and eb:
            c_dish, c_price = evidence.compare(eb, ea)
            if c_dish:
                lines.append(c_dish + '。')
                proof.append(c_dish)
            if c_price:
                proof.append(c_price)
        else:
            lines.append(f'缺少 {platform} 两天可对照的订单商品快照，暂时无法定位到具体主餐和餐段。')

    header = f'{store} · {platform}菜品与时段排查 · {day[5:]} 对比 {prev_day[5:]}'
    action = (
        f'优先在{platform}核对变动最大主餐（{sku["dish"]}）在重点餐段的库存、展示位置和券后价，对比{other}同款表现。'
        if sku
        else f'待补齐{platform}两日订单商品明细后再定位具体流失主餐和餐段。'
    )
    parts = ['菜品与时段：' + ' '.join(lines), '明确行动建议：' + action]
    return header + '\n\n' + '\n\n'.join(parts) + diagnosis.DETAIL + '\n'.join(proof), None


def answer(root, t, today, review=None):
    text = t['feedback']
    if any(s in text and s != t['scope'] for s in ix.STORES):
        return None, '这张调查单只核对原门店。追问涉及其他门店，需另行核实。'
    if WRITE_ACTION.search(text):
        return None, '本次追问涉及平台修改或超出只读核查范围，已保留原问题，需人工确认。未执行任何平台操作。'

    is_trend = bool(TREND_RE.search(text))
    try:
        d = requested_day(text, t)
    except ValueError:
        return None, '无法确定唯一的经营日期，需核对追问中的日期或范围。'

    if is_trend:
        # For multi-day trends, cap end day at latest completed business day before today.
        end_day = ix.shift(today, -1) if d >= today else d
        rows, _ = ix.read(root, end_day)
        focus, other, explicit_single = _target_platforms(text, t)
        return _answer_trend(root, rows, t['scope'], focus, other, end_day, _trend_window(text), text, explicit_single)

    if d >= today:
        return None, f'{d} 的全天日报还未形成，暂时无法与上周同日比较。'

    if re.search(r'同比去年|上个月|本月|周报|库存|菜单', text) and not (PROMO_RE.search(text) or ACTIVITY_RE.search(text)):
        return None, '本次追问超出当前本地报表可核查范围，已保留原问题，需进一步核查。未执行任何平台操作。'

    focus, other, explicit_single = _target_platforms(text, t)
    ask_promo = bool(PROMO_RE.search(text))
    ask_activity = bool(ACTIVITY_RE.search(text))
    ask_review = bool(REVIEW_RE.search(text))
    ask_ticket = bool(TICKET_RE.search(text))
    ask_dish = bool(DISH_PERIOD_RE.search(text))

    # Targeted promo and/or activity checks (prevents repeating the generic 4-part diagnosis)
    if ask_promo or ask_activity:
        rows, _ = ix.read(root, d)
        sections = []
        actions = []
        proof = []
        if ask_promo:
            res = _promo_analysis(root, rows, t['scope'], focus, other, d, explicit_single)
            if res:
                sections.extend(res['sections'])
                actions.append(res['action'])
                proof.extend(res['proof'])
        if ask_activity:
            res = _activity_analysis(root, t['scope'], focus, d)
            if res:
                sections.extend(res['sections'])
                actions.append(res['action'])
                proof.extend(res['proof'])
        if sections:
            topic = '推广与活动排查' if (ask_promo and ask_activity) else ('推广排查' if ask_promo else '活动核查')
            header = f"{t['scope']} · {focus}{topic} · {d[5:]}"
            body = [f'{k}：{v}' for k, v in sections]
            body.append('明确行动建议：' + ' '.join(actions))
            return header + '\n\n' + '\n\n'.join(body) + diagnosis.DETAIL + '\n'.join(proof), None

    if ask_review:
        rows, _ = ix.read(root, d)
        return _answer_reviews(root, rows, t['scope'], focus, other, d, explicit_single)

    if ask_ticket and not re.search(r'新客|老客|下单率|转化', text):
        rows, _ = ix.read(root, d)
        return _answer_ticket(root, rows, t['scope'], focus, d)

    if ask_dish and not re.search(r'新客|老客|下单率|转化', text):
        rows, _ = ix.read(root, d)
        return _answer_dishes_period(root, rows, t['scope'], focus, other, d)

    if not DATE.search(text) and not ALLOWED_FALLBACK.search(text):
        return None, '本次追问超出单日双平台经营对比范围，已保留原问题，需进一步核查。未执行任何平台操作。'

    return diagnosis.build(root, ix.read(root, d)[0], t, d, review)
