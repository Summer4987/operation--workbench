"""LLM-powered read-only follow-up engine grounded in verified local store data.

Never executes platform changes, never calls shell/external tools, and never
passes customer PII, order IDs, or credentials to any model.
"""
import json
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import activity_audit
import center
import diagnosis
import dialogue
import evidence
import followup
import insights as ix
import task_view as tv

FOLLOWUP_DAILY_LIMIT = 50
FOLLOWUP_TASK = '老板追问'
WEEKDAYS = '一二三四五六日'

SYSTEM_PROMPT = (
    '你是「熊小小外卖」的资深 AI 经营顾问，融合运营经理、推广经理、产品经理与财务视角，'
    '正在 AI 员工工作室里直接回复老板的追问。\n\n'
    '【必须严格遵守的边界】\n'
    '1. 严格只读回答：禁止调用任何工具、禁止访问外部文件/网络、禁止声称已执行任何平台修改。\n'
    '2. 紧扣老板当前追问与历史对话：直接针对当前问题作答，绝对不要把前面已经汇报过的常规诊断报告重复复读一遍。\n'
    '3. 数据 100% 忠实于输入 JSON：你引用的所有数字、百分比、日期、活动配置、菜品名称必须来自下方提供的 JSON 数据；'
    'JSON 中没有的数据（如定向老客私域券、实时库存、竞品动态）必须明确注明「当前报表未采集，需在商家后台核对」，严禁编造或猜测数字。\n'
    '4. 当老板问「怎么办 / 解决方案 / 措施 / 建议」等策略问题时：\n'
    '   - 必须结合该门店的真实经营数据（活动力度与拆项、新老客近 7 天转化及工作日/周末差异、推广消耗与成本、客单/主餐变化、双平台反差、门店阶段及有效经营记忆）给出针对性方案，禁止泛泛而谈教科书套话。\n'
    '   - 给出 3~4 条按优先级排序、可落地的具体动作，每条写清：做什么 → 为什么针对这家店有效（引用实盘数据）→ 观察几天及复查红线指标。\n'
    '   - 强调「一次只试一项核心调整，观察 3~7 天再评估」，不建议盲目加推广预算或全面降价。\n'
    '5. 当老板问具体核查问题（如推广是否受限、活动有无变化、近一周趋势、某天是否恢复等）时：先一句话给明确结论，再用关键实盘数据支撑，最后给下一步建议。\n'
    '6. 当老板在追问中提出「定时复查 / 明天再确认 / 持续观察 N 天 / 长期监测」等跟踪安排时：先帮老板定清复查红线与核心核查指标，并明确告知老板可点击本条回复下方的「确认转入监测观察」按钮一键创建（会转入顶栏「监测观察」板块按门店集中跟踪，每天 08:35 完整日报到齐后自动更新并显示剩余时间；观察期内同店同平台同类预警会自动并入、不再重复推送到待办，也不会打扰企微）。同时仍明确声明当前对话为只读模式，需老板点下方确认按钮才会正式创建并清出本条待办。\n\n'
    '【输出格式要求（务必严格遵守，不要使用 Markdown 标题 # 或加粗 ** 符号）】\n'
    '用空行分隔 3~4 个段落：\n'
    '第 1 行写简短标题，格式：{门店} · {本次问题聚焦主题} · {日期或周期}\n'
    '随后按需要选用以下段落标签开头（保留中文冒号）：\n'
    '核心回答：一两句话直击老板问题的核心结论。\n'
    '数据拆解：列出最关键的实盘数据对比、成因或双平台反差（不要复读上一轮旧报告）。\n'
    '可行方案：（方案/措施类追问必写，用 1. 2. 3. 换行分条写清动作、依据与观察红线）\n'
    '明确行动建议：老板现在最优先执行的 1~2 步核查/测试动作及复查标准。\n'
    '全文控制在 250~700 字，说人话、直接给干货。\n\n'
    '以下是已脱敏的真实门店经营数据与历史对话（JSON）：\n'
)


def _r(val, digits=2):
    return None if val is None else round(val, digits)


def _pct(val):
    return None if val is None else round(val * 100, 2)


def _avg(vals):
    clean = [v for v in vals if v is not None]
    return sum(clean) / len(clean) if clean else None


def _compact_day(d, row):
    if not row or row.get('orders') is None:
        return None
    wd = '周' + WEEKDAYS[date.fromisoformat(d).weekday()]
    item = {'date': d, 'wd': wd, 'orders': row['orders']}
    if row.get('income') is not None:
        item['income'] = _r(row['income'])
        if row['orders'] > 0:
            item['avg_ticket'] = _r(row['income'] / row['orders'])
    if row.get('customer_paid') is not None and row.get('customer_paid_orders'):
        item['customer_paid_avg'] = _r(row['customer_paid'] / row['customer_paid_orders'])
    for k, out_k in (
        ('impressions', 'impressions'),
        ('new_customer_orders', 'new_orders'),
        ('old_customer_orders', 'old_orders'),
        ('spend', 'spend'),
        ('promo_visits', 'promo_visits'),
        ('roi', 'roi'),
        ('profit', 'profit'),
        ('negative', 'neg_reviews'),
        ('rating', 'rating'),
    ):
        if row.get(k) is not None:
            item[out_k] = _r(row[k])
    for k, out_k in (
        ('visit_conversion', 'visit_conv_pct'),
        ('order_conversion', 'order_conv_pct'),
        ('new_customer_order_conversion', 'new_conv_pct'),
        ('old_customer_order_conversion', 'old_conv_pct'),
    ):
        if row.get(k) is not None:
            item[out_k] = _pct(row[k])
    if row.get('spend') and row.get('promo_visits'):
        item['cpc'] = _r(row['spend'] / row['promo_visits'])
    return item


def _summarize_period(days_rows):
    valid = [x for x in days_rows if x]
    if not valid:
        return {}
    orders = sum(x['orders'] for x in valid)
    incomes = [x['income'] for x in valid if 'income' in x]
    income = sum(incomes) if incomes else None
    spends = [x['spend'] for x in valid if 'spend' in x]
    pvs = [x['promo_visits'] for x in valid if 'promo_visits' in x]
    out = {
        'days': len(valid),
        'orders_total': _r(orders, 1),
        'orders_daily_avg': _r(orders / len(valid), 1),
        'income_total': _r(income),
        'avg_ticket': _r(income / orders) if (income is not None and orders > 0) else None,
        'order_conv_avg_pct': _r(_avg([x.get('order_conv_pct') for x in valid])),
        'new_conv_avg_pct': _r(_avg([x.get('new_conv_pct') for x in valid])),
        'old_conv_avg_pct': _r(_avg([x.get('old_conv_pct') for x in valid])),
        'spend_total': _r(sum(spends)) if spends else None,
        'cpc_avg': _r(sum(spends) / sum(pvs)) if (spends and pvs and sum(pvs) > 0) else None,
    }
    wd_old = [x['old_conv_pct'] for x in valid if 'old_conv_pct' in x and x['wd'] not in ('周六', '周日')]
    we_old = [x['old_conv_pct'] for x in valid if 'old_conv_pct' in x and x['wd'] in ('周六', '周日')]
    if wd_old and we_old:
        out['old_conv_weekday_avg_pct'] = _r(_avg(wd_old))
        out['old_conv_weekend_avg_pct'] = _r(_avg(we_old))
    wd_new = [x['new_conv_pct'] for x in valid if 'new_conv_pct' in x and x['wd'] not in ('周六', '周日')]
    we_new = [x['new_conv_pct'] for x in valid if 'new_conv_pct' in x and x['wd'] in ('周六', '周日')]
    if wd_new and we_new:
        out['new_conv_weekday_avg_pct'] = _r(_avg(wd_new))
        out['new_conv_weekend_avg_pct'] = _r(_avg(we_new))
    return {k: v for k, v in out.items() if v is not None}


def _bid_summary(root, store, platform, day):
    lunch = followup._load_bid_meal(root, store, platform, day, 'lunch')
    dinner = followup._load_bid_meal(root, store, platform, day, 'dinner')
    if not lunch and not dinner:
        return None
    out = {'date': day}
    l_spend = l_plan = None
    if lunch:
        snap = lunch.get('lastSnapshot') or []
        if len(snap) >= 2 and snap[0] is not None and snap[1] is not None:
            l_spend, l_plan = snap[0], snap[1]
            out['lunch'] = {
                'spend': _r(l_spend / 100),
                'plan': _r(l_plan / 100),
                'gap': _r((l_spend - l_plan) / 100),
                'last_bid': _r(snap[2] / 100) if len(snap) >= 3 and snap[2] is not None else None,
                'funds_exhausted': bool(lunch.get('fundsExhausted')),
                'paused': bool(lunch.get('paused')),
                'flags': lunch.get('flags') or [],
                'reversals': lunch.get('reversals', 0),
                'is_full_review': bool(lunch.get('_review')),
            }
    if dinner:
        snap = dinner.get('lastSnapshot') or []
        if len(snap) >= 2 and snap[0] is not None and snap[1] is not None:
            c_spend, c_plan = snap[0], snap[1]
            d_spend = c_spend - l_spend if (l_spend is not None and l_plan is not None and c_plan >= l_plan) else c_spend
            d_plan = c_plan - l_plan if (l_spend is not None and l_plan is not None and c_plan >= l_plan) else c_plan
            q = dinner.get('quality') or {}
            out['dinner'] = {
                'meal_spend': _r(d_spend / 100),
                'meal_plan': _r(d_plan / 100),
                'meal_gap': _r((d_spend - d_plan) / 100),
                'day_spend': _r(c_spend / 100),
                'day_plan': _r(c_plan / 100),
                'last_bid': _r(snap[2] / 100) if len(snap) >= 3 and snap[2] is not None else None,
                'min_bid': _r(q['minBid'] / 100) if q.get('minBid') is not None else None,
                'max_bid': _r(q['maxBid'] / 100) if q.get('maxBid') is not None else None,
                'ceiling_minutes': q.get('ceilingMinutes'),
                'opening_confirmed': q.get('openingConfirmed'),
                'funds_exhausted': bool(dinner.get('fundsExhausted')),
                'paused': bool(dinner.get('paused')),
                'flags': dinner.get('flags') or [],
                'reversals': dinner.get('reversals', 0),
                'is_full_review': bool(dinner.get('_review')),
            }
    return out


def _activity_summary(root, store, platform, day):
    row, _ = activity_audit.row_for(root, store, platform, day)
    if not row:
        return None
    cfgs = {}
    raw_cfgs = row.get('configs') if isinstance(row.get('configs'), dict) else {}
    for k, label in followup.CONFIG_KEYS:
        val = (raw_cfgs.get(k) or {}).get('summary', '').strip() if isinstance(raw_cfgs.get(k), dict) else ''
        if val:
            cfgs[label] = val
    perf = row.get('performance') if isinstance(row.get('performance'), dict) else {}
    perf_out = {}
    if perf.get('merchant_cost') is not None:
        perf_out = {
            'orders': ix.number(perf.get('orders')),
            'merchant_cost': _r(ix.number(perf.get('merchant_cost'))),
            'avg_merchant_cost': _r(ix.number(perf.get('avg_merchant_cost'))),
            'activity_rate_pct': _pct(ix.number(perf.get('activity_rate'))),
            'breakdown': [
                {
                    'name': str(b.get('name') or '').strip(),
                    'cost': _r(ix.number(b.get('merchant_cost'))),
                    'share_pct': _pct(ix.number(b.get('cost_share'))),
                }
                for b in (perf.get('breakdown') or [])[:5]
                if b.get('name')
            ],
        }
    # Check nearest prior day diff
    prior_day = None
    prior_diff = []
    for step in (7, 1, 2, 3, 4, 5, 6):
        cand = ix.shift(day, -step)
        pr, _ = activity_audit.row_for(root, store, platform, cand)
        if pr:
            prior_day = cand
            p_cfgs = pr.get('configs') if isinstance(pr.get('configs'), dict) else {}
            for k, label in followup.CONFIG_KEYS:
                v0 = (p_cfgs.get(k) or {}).get('summary', '').strip() if isinstance(p_cfgs.get(k), dict) else ''
                v1 = cfgs.get(label, '')
                if v0 != v1:
                    prior_diff.append(f'{label}: {v0 or "无"} -> {v1 or "无"}')
            break
    return {
        'date': day,
        'configs': cfgs,
        'performance': perf_out or None,
        'compared_with': prior_day,
        'config_diffs': prior_diff if prior_day else None,
    }


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception:
        return None


def build_context(db, h, root, t, today):
    """Assemble verified, de-identified store data and chat history for LLM follow-up."""
    store = t['scope']
    default_p = t['title'].split(' · ')[0]
    if default_p not in ix.PLATFORMS:
        default_p = ix.PLATFORMS[0]
    yesterday = ix.shift(today, -1)
    observed = t.get('observed') or yesterday
    read_day = max(observed, yesterday)
    rows, issues = ix.read(root, read_day)
    end_day = yesterday if any(rows.get((store, p, yesterday), {}).get('orders') is not None for p in ix.PLATFORMS) else observed

    # 1. Recent conversation history (chronological, excludes current claim)
    raw_hist = list(reversed(h.history(db, t['id'])))
    chat = []
    for ev in raw_hist:
        act = ev.get('action')
        if act == '退回':
            chat.append({'role': '老板', 'time': ev['time'][:16], 'text': (ev.get('note') or ev.get('feedback') or '')[:400]})
        elif act in ('提交', '更正补答'):
            brief = tv.summary(ev) or (ev.get('delivery') or '')
            chat.append({'role': 'AI', 'time': ev['time'][:16], 'text': brief[:650]})
        elif act == '交接' and ev.get('progress'):
            chat.append({'role': 'AI(交接)', 'time': ev['time'][:16], 'text': ev['progress'][:300]})
    # Keep last 8 turns (excluding the latest boss turn which is sent as current_question)
    if chat and chat[-1]['role'] == '老板' and chat[-1]['text'] == (t.get('feedback') or '')[:400]:
        chat = chat[:-1]
    chat = chat[-8:]

    # 2. 14-day daily reports & 7d vs prev-7d summary for both platforms
    cur7_days = [ix.shift(end_day, -i) for i in range(6, -1, -1)]
    prev7_days = [ix.shift(end_day, -i) for i in range(13, 6, -1)]
    platforms_data = {}
    sources_used = [f'经营日报（截至 {end_day} 近 14 天）']
    for p in ix.PLATFORMS:
        cur7 = [_compact_day(d, rows.get((store, p, d), {})) for d in cur7_days]
        prev7 = [_compact_day(d, rows.get((store, p, d), {})) for d in prev7_days]
        p_info = {
            'last_7d_summary': _summarize_period(cur7),
            'prev_7d_summary': _summarize_period(prev7),
            'last_7d_daily': [x for x in cur7 if x],
        }
        # Include observed vs observed-7 comparison explicitly if observed != end_day
        obs_pair = [_compact_day(d, rows.get((store, p, d), {})) for d in (ix.shift(observed, -7), observed)]
        if obs_pair[0] or obs_pair[1]:
            p_info['observed_vs_last_week'] = {'last_week': obs_pair[0], 'observed': obs_pair[1]}
        # Promo pacing
        bid = _bid_summary(root, store, p, observed)
        if bid:
            p_info['promo_pacing'] = bid
            if '推广午晚复盘' not in sources_used:
                sources_used.append('推广午晚复盘')
        # Activity audit
        act_info = _activity_summary(root, store, p, observed)
        if act_info:
            p_info['activity_audit'] = act_info
            if '活动巡检' not in sources_used:
                sources_used.append('活动巡检')
        # Dishes, periods, ticket structure on observed vs observed-7
        a_row = rows.get((store, p, ix.shift(observed, -7)), {})
        b_row = rows.get((store, p, observed), {})
        if a_row.get('orders') is not None and b_row.get('orders') is not None:
            days = (ix.shift(observed, -7), observed)
            ops = _safe(diagnosis.conversion, a_row, b_row)
            sku = _safe(diagnosis.product, root, store, p, days, ops['group'] if ops else None, (a_row, b_row))
            if sku:
                p_info['top_dish_change'] = {
                    'dish': sku['dish'], 'before': sku['before'], 'after': sku['after'], 'unit': sku['unit'],
                    'evening_pair': sku.get('evening_pair'), 'other_delta': sku.get('other_delta'), 'note': sku['note'],
                }
                if '订单商品快照' not in sources_used:
                    sources_used.append('订单商品快照')
            if p == '美团':
                tr0 = _safe(diagnosis.trade, root, store, days[0], None)
                tr1 = _safe(diagnosis.trade, root, store, days[1], None)
                if tr0 and tr1:
                    p_info['period_orders'] = {
                        k: [tr0['periods'][k], tr1['periods'][k]] for k in ('14 点前', '14 至 17 点', '17 点后')
                    }
            if min(a_row['orders'], b_row['orders']) > 0:
                tk = _safe(diagnosis.ticket, root, store, p, days, a_row, b_row)
                if tk:
                    p_info['ticket_analysis'] = {'lead': tk[0], 'details': tk[2][:5]}
        # Reviews & de-identified chat summaries
        rev_s = _safe(evidence.reviews, root, store, p, observed)
        chat_s = _safe(evidence.chats, root, store, p, observed)
        if rev_s or chat_s:
            p_info['reviews_and_chats'] = {k: v for k, v in (('reviews', rev_s), ('chats', chat_s)) if v}
            if '评价/客服聚合样本' not in sources_used:
                sources_used.append('评价/客服聚合样本')
        platforms_data[p] = p_info

    # 3. Store stage, valid memories (prioritizing store-specific experience & decisions), and active decisions
    records = h.latest(db)
    stage_cfg = (center.read(db, 'store-stages', {}) or {}).get(store) or {}
    cand_mems = [
        r for r in records
        if r.get('kind') == 'memory' and r.get('status') == '有效' and dialogue.usable(r)
        and r.get('category') != '系统'
        and dialogue.redactable(r.get('content', ''))
        and (r.get('scope') in (store, '全品牌', '熊小小所有门店') or store in r.get('scope', '') or store in r.get('content', ''))
    ]
    cand_mems.sort(key=lambda r: (0 if (r.get('scope') == store or store in r.get('scope', '')) and r.get('category') in ('经验', '经营决策', '推广经验')
                                  else 1 if (r.get('scope') == store or store in r.get('scope', ''))
                                  else 2 if r.get('category') in ('经验', '经营决策', '推广经验', '商品')
                                  else 3))
    mems = [
        {'id': r['id'], 'date': r['time'][:10], 'scope': r['scope'], 'category': r['category'], 'title': r.get('title', '')[:60], 'content': r['content'][:320]}
        for r in cand_mems[:8]
    ]
    if mems:
        sources_used.append(f'有效经营记忆 {len(mems)} 条')
    decisions = [
        {'title': d.get('title'), 'platform': d.get('platform'), 'start': d.get('start'),
         'days': d.get('days'), 'status': (d.get('result') or {}).get('status'), 'delta_pct': (d.get('result') or {}).get('delta')}
        for d in (center.read(db, 'decisions', []) or [])
        if d.get('scope') == store
    ][:5]
    active_watches = [
        {'id': w.get('id'), 'kind': w.get('kind'), 'platform': w.get('platform'),
         'title': w.get('title'), 'start': w.get('start'), 'target_day': w.get('targetDay'),
         'status': w.get('status'), 'question': (w.get('question') or '')[:160]}
        for w in (center.read(db, 'watches', []) or [])
        if w.get('scope') == store and w.get('status') != '已结束'
    ][:5]

    ctx = {
        'today': today,
        'store': store,
        'primary_platform': default_p,
        'task_title': t['title'],
        'task_goal': t.get('goal', ''),
        'observed_day': observed,
        'store_stage': stage_cfg.get('stage', '常规经营'),
        'current_question': t['feedback'],
        'conversation_history': chat,
        'platforms': platforms_data,
        'active_memories': mems,
        'recent_decisions': decisions,
        'active_watches': active_watches,
    }
    if issues:
        ctx['report_issues'] = issues[:3]
    return ctx, sources_used


def _invoke_provider(ai, provider, prompt, timeout=90):
    """Run Codex (medium reasoning) or Antigravity (Gemini 4 Neon) with mock compatibility."""
    if not (hasattr(ai, 'BASE') and hasattr(ai, 'run') and hasattr(ai, 'ROOT')):
        return ai.invoke(provider, prompt, timeout=timeout)
    with tempfile.TemporaryDirectory() as tmp:
        if provider == 'Codex':
            try:
                subprocess.run(
                    [sys.executable, str(ai.ROOT / 'scripts/codex_quota.py'), 'gate'],
                    check=True, timeout=5, capture_output=True,
                )
            except subprocess.CalledProcessError as exc:
                if exc.returncode == 3:
                    raise RuntimeError('额度用尽')
            output = Path(tmp) / 'reply'
            events = ai.run(
                [ai.BASE / 'xiong-operation/codex-cli/codex', 'exec', '--json', '--ignore-user-config',
                 '--ephemeral', '--skip-git-repo-check', '--disable', 'shell_tool',
                 '-s', 'read-only', '-c', 'model_reasoning_effort="medium"', '-o', output, '-'],
                tmp, prompt, timeout=timeout,
            )
            if getattr(ai, 'usage_sink', None) is not None and hasattr(ai, 'token_usage'):
                ai.usage_sink.extend(ai.token_usage(events))
            return output.read_text()
        agy = Path.home() / '.local/bin/agy'
        try:
            ai.run([agy, 'login', '--status'], tmp, timeout=10)
        except RuntimeError:
            raise RuntimeError('需登录')
        last_err = None
        for model in ('gemini-4-neon-high', 'gemini-4-neon-low'):
            try:
                return ai.run(
                    [agy, '--model', model, '--sandbox', '--mode', 'plan', '--disable-slash-commands',
                     '--print-timeout', f'{max(timeout - 5, 15)}s', '-p', prompt],
                    tmp, timeout=timeout,
                )
            except Exception as exc:
                last_err = exc
        raise last_err or RuntimeError('调用失败')


def _clean_reply(text):
    text = (text or '').strip()
    # Strip fenced code blocks or markdown bold/headers if the model emitted them
    text = re.sub(r'^```[a-zA-Z]*\n|\n```$', '', text).strip()
    text = re.sub(r'\*\*([^\n*]{1,80})\*\*', r'\1', text)
    text = re.sub(r'(?m)^#{1,4}\s+', '', text)
    # Normalize colon after known tags
    text = re.sub(
        r'(?m)^(核心回答|数据拆解|可行方案|明确行动建议|推广排查结论|分餐段执行|推广效率对比|活动核查结论|活动配置与变化|趋势结论|逐日明细|客单排查|差评核查|菜品与时段)\s*[:：]\s*',
        r'\1：',
        text,
    )
    text = re.sub(r'可行方案：\s*(?=1[\.、\)])', '可行方案：\n', text)
    text = re.sub(r'\n{2,}(?=\d+[\.、\)])', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text[:4500].strip()


def answer(db, h, root, t, today, ai):
    """Answer an owner follow-up via Codex (medium) -> Antigravity, with independent 50/day quota.

    Returns:
        ('ok', delivery_text)      if LLM answered successfully
        ('blocked', reason_text)   if blocked by safety/scope guard (must NOT fall back)
        ('fallback', reason_text)  if AI unavailable/exhausted/failed (caller falls back to followup.py)
    """
    text = (t.get('feedback') or '').strip()
    if any(s in text and s != t['scope'] for s in ix.STORES):
        return 'blocked', '这张调查单只核对原门店。追问涉及其他门店，需另行核实。'
    if followup.WRITE_ACTION.search(text):
        return 'blocked', '本次追问涉及平台修改或超出只读核查范围，已保留原问题，需人工确认。未执行任何平台操作。'
    if dialogue.SENSITIVE.search(text):
        return 'blocked', '追问内容疑似包含隐私或敏感凭据，已拦截未发送给模型。请去除敏感信息后重试。'
    if not ai:
        return 'fallback', '未配置模型适配器'

    # Check independent daily quota (50/day) and register job atomically
    ref = f'追问对话 · {t["id"]}-{t["rev"]}'
    with db:
        db.execute('BEGIN IMMEDIATE')
        jobs = center.read(db, 'jobs', [])
        used = sum(j.get('day') == today and j.get('task') == FOLLOWUP_TASK for j in jobs)
        if used >= FOLLOWUP_DAILY_LIMIT:
            return 'fallback', f'今日模型追问配额已达上限（{FOLLOWUP_DAILY_LIMIT}/{FOLLOWUP_DAILY_LIMIT}）'
        if any(j.get('ref') == ref and j.get('task') == FOLLOWUP_TASK for j in jobs):
            return 'fallback', '本轮追问已记录调用'
        job = dict(
            id=f'{t["id"]}-{t["rev"]}-chat',
            ref=ref,
            day=today,
            provider='Codex',
            status='分析中',
            task=FOLLOWUP_TASK,
            created=h.now(),
        )
        center.write(db, 'jobs', [job] + jobs)
        used_after = used + 1

    ctx, sources = build_context(db, h, root, t, today)
    prompt = SYSTEM_PROMPT + json.dumps(ctx, ensure_ascii=False, separators=(',', ':'))

    reply_text = ''
    chosen = ''
    errors = []
    for provider in ('Codex', 'Antigravity'):
        ai.usage_sink = []
        try:
            raw = _invoke_provider(ai, provider, prompt, timeout=90)
            cleaned = _clean_reply(raw)
            if len(cleaned) < 20:
                raise ValueError('回复过短')
            reply_text = cleaned
            chosen = provider
            job['provider'] = provider
            job.update(ix.metering(ai.usage_sink))
            break
        except Exception as exc:
            errors.append(f'{provider}:{type(exc).__name__}')

    if reply_text:
        job.update(status='已返回', reply=reply_text[:180])
    else:
        job.update(status='未成功', reply='追问模型暂不可用，已回落本地规则分析（' + '；'.join(errors) + '）')

    with db:
        db.execute('BEGIN IMMEDIATE')
        center.write(db, 'jobs', [job if j['id'] == job['id'] else j for j in center.read(db, 'jobs', [])])

    if not reply_text:
        return 'fallback', '模型调用未成功'

    effort_label = '中档思考' if chosen == 'Codex' else 'Gemini 4 Neon'
    proof_lines = [
        f'模型引擎：{chosen}（{effort_label}） · 今日追问配额 {used_after}/{FOLLOWUP_DAILY_LIMIT}',
        f'核查门店：{t["scope"]}（主平台 {ctx["primary_platform"]} · 阶段 {ctx["store_stage"]}）',
        '数据来源：' + '、'.join(sources),
        '执行边界：只读分析，所有数字均来自本机已采集报表，未修改任何平台设置。',
    ]
    if diagnosis.DETAIL in reply_text:
        delivery = reply_text + '\n' + '\n'.join(proof_lines)
    else:
        delivery = reply_text + diagnosis.DETAIL + '\n'.join(proof_lines)
    return 'ok', delivery
