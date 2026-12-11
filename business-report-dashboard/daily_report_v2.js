/* Single-day review. Kept separate from the weekly analysis and chart renderer. */
(function () {
  'use strict';
  const LIMIT = 0.10;
  const shift = (date, days) => {
    const d = new Date(date + 'T12:00:00Z');
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  };
  const numeric = v => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  const sum = (rows, key) => rows.reduce((n, r) => n + Number(r[key] || 0), 0);
  const pct = (a, b) => a !== null && b > 0 ? (a - b) / b : null;
  const reached = n => n !== null && Math.abs(n) >= LIMIT - 1e-10;
  const metrics = [
    ['income', '营业额', 'money'], ['orders', '订单量', 'int'],
    ['impressions', '曝光量', 'int'], ['visit_conversion', '进店转化率', 'rate'],
    ['order_conversion', '下单转化率', 'rate'], ['ticket', '收入单均价', 'money'],
  ];
  function aggregate(rows) {
    if (!rows.length) return Object.fromEntries(metrics.map(([key]) => [key, null]));
    const result = {};
    for (const key of ['income', 'orders', 'impressions']) {
      result[key] = rows.every(r => numeric(r[key])) ? sum(rows, key) : null;
    }
    result.ticket = result.orders > 0 && result.income !== null ? result.income / result.orders : null;
    // Weight report conversion rates by their funnel denominators, not by order count.
    const visitsKnown = rows.every(r => numeric(r.impressions) && numeric(r.visit_conversion));
    const visits = visitsKnown ? rows.reduce((n, r) => n + Number(r.impressions) * Number(r.visit_conversion), 0) : 0;
    result.visit_conversion = visitsKnown && result.impressions > 0 ? visits / result.impressions : null;
    result.order_conversion = visitsKnown && visits > 0 && rows.every(r => numeric(r.order_conversion))
      ? rows.reduce((n, r) => n + Number(r.impressions) * Number(r.visit_conversion) * Number(r.order_conversion), 0) / visits : null;
    return result;
  }
  function compare(all, date, ref, store) {
    const filter = d => all.filter(r => r.date === d && (!store || r.store === store));
    const current = filter(date), previous = filter(ref);
    const key = r => JSON.stringify([r.store, r.platform]);
    const before = new Map(previous.map(r => [key(r), r]));
    const a = current.filter(r => before.has(key(r))), b = a.map(r => before.get(key(r)));
    const complete = a.length > 0 && a.length === current.length && b.length === previous.length;
    const now = aggregate(a), then = aggregate(b);
    return {date: ref, complete, platforms: [...new Set(a.map(r => r.platform))], count: a.length,
      now, then, changes: Object.fromEntries(metrics.map(([k]) => [k, pct(now[k], then[k])]))};
  }
  function analyze(all, stores, date) {
    const day = shift(date, -1), week = shift(date, -7);
    return stores.map(store => {
      const current = all.filter(r => r.store === store && r.date === date);
      const expected = new Set(all.filter(r => r.store === store && r.date >= shift(date, -28) && r.date <= date).map(r => r.platform));
      const missing = [...expected].filter(p => !current.some(r => r.platform === p));
      const comparisons = [compare(all, date, day, store), compare(all, date, week, store)];
      const signals = comparisons.flatMap((c, i) => ['income', 'impressions', 'visit_conversion', 'order_conversion'].filter(k => reached(c.changes[k])).map(k => ({key: k, change: c.changes[k], point: k.endsWith('conversion') ? c.now[k] - c.then[k] : null, basis: i === 0 ? '较前一日' : '较上周同日', complete: c.complete, date: c.date, platforms: c.platforms})));
      const incomeSignals = signals.filter(s => s.key === 'income' && s.complete);
      const down = incomeSignals.some(s => s.change < 0), up = incomeSignals.some(s => s.change > 0);
      const bothKnown = comparisons.every(c => c.complete && c.changes.income !== null);
      const status = !current.length || missing.length ? 'pending' : down && up ? 'mixed' : down ? 'down' : up ? 'up' : bothKnown ? 'stable' : 'unknown';
      return {store, current: aggregate(current), comparisons, missing, signals, status, platforms: [...new Set(current.map(r => r.platform))]};
    });
  }
  const customerMetrics = [
    ['new_customer_order_conversion', '新客下单转化率'],
    ['old_customer_order_conversion', '老客下单转化率'],
    ['repurchase_rate_7d', '近7日复购率'],
    ['repurchase_rate_30d', '近30日复购率'],
  ];
  function customerDetails(all, date, store) {
    return all.filter(r => r.date === date && r.store === store).map(row => ({
      platform: row.platform,
      metrics: customerMetrics.filter(([key]) => key !== 'repurchase_rate_7d' || row.platform === '饿了么').map(([key, label]) => {
        const read = r => r && numeric(r[key]) ? Number(r[key]) : null;
        const current = read(row);
        return {key, label, current, comparisons: [-1, -7].map(days => {
          const ref = shift(date, days);
          const previous = read(all.find(r => r.store === store && r.platform === row.platform && r.date === ref));
          return {date: ref, previous, change: pct(current, previous), point: current !== null && previous !== null ? current - previous : null};
        })};
      })
    }));
  }
  const api = {LIMIT, shift, aggregate, compare, analyze, customerDetails};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof document === 'undefined' || typeof records === 'undefined') return;

  const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number = (v, digits = 0) => v === null ? '—' : Number(v).toLocaleString('zh-CN', {minimumFractionDigits: digits, maximumFractionDigits: digits});
  const percent = v => v === null ? '无可比基准' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(1)}%`;
  const points = v => `${v >= 0 ? '+' : ''}${(v * 100).toFixed(1)}个百分点`;
  const value = (v, type) => v === null ? '—' : type === 'rate' ? `${(v * 100).toFixed(1)}%` : type === 'money' ? `¥${number(v, 2)}` : number(v);
  const labels = {down:'异常下滑', up:'明显上涨', mixed:'涨跌分化', stable:'营业额稳定', pending:'数据待核实', unknown:'比较数据不足'};
  const metricLabel = key => metrics.find(m => m[0] === key)[1];
  const report = document.createElement('div'); report.id = 'dailyReview';
  document.querySelector('header').after(report);
  // Replace accumulated single-day blocks. Preserve weekly analysis and charts.
  for (const selector of ['.focus-panel', '.analysis-panel']) document.querySelector(selector)?.remove();
  for (const selector of ['.kpis', '.table-wrap']) {
    const el = document.querySelector(selector);
    if (el) { el.hidden = true; el.style.display = 'none'; }
  }
  document.getElementById('incomeChangeBars').parentElement.querySelector('h2').textContent = '门店营业额较前一日变化';
  const style = document.createElement('style');
  style.textContent = `
    body{background:#f3efe9 !important;color:#1c1917}
    main{max-width:1460px;margin:0 auto;padding:20px 24px 32px}
    #dailyReview{--dr-muted:#57534e;--dr-line:#d6cfc5;--dr-soft:#faf8f5;--dr-brand:#ea580c;color:#1c1917}
    .dr-anchor-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:14px;padding:8px 12px;background:#fff;border:1px solid var(--dr-line);border-radius:10px;box-shadow:0 1px 3px rgba(28,25,23,.05)}
    .dr-anchor-bar a{padding:5px 12px;border-radius:7px;font-size:12.5px;font-weight:700;color:#292524;text-decoration:none;transition:all 120ms ease}
    .dr-anchor-bar a:hover{background:#ea580c;color:#ffffff}
    .dr-summary{background:#fff;border:1px solid var(--dr-line);border-top:4px solid #ea580c;border-radius:12px;padding:20px 22px;margin-bottom:16px;box-shadow:0 2px 6px rgba(28,25,23,.06)}
    .dr-heading{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
    .dr-heading h2{margin:0;font-size:17px;font-weight:800;color:#1c1917}
    .dr-heading span,.dr-note{font-size:12px;color:var(--dr-muted);line-height:1.6}
    .dr-lead{font-size:16px;font-weight:700;line-height:1.6;margin:12px 0 14px;color:#1c1917}
    .dr-groups{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
    .dr-group{border:1px solid var(--dr-line);border-radius:10px;padding:12px 14px;background:var(--dr-soft)}
    .dr-group.down{background:#fee2e2;border-color:#dc2626;border-left:4px solid #dc2626}
    .dr-group.up{background:#d1fae5;border-color:#047857;border-left:4px solid #047857}
    .dr-group.stable{background:#faf8f5;border-color:#d6cfc5;border-left:4px solid #78716c}
    .dr-group h3{font-size:13px;font-weight:800;margin:0 0 6px}
    .dr-group p{font-size:12.5px;line-height:1.65;margin:0;color:#1c1917;font-weight:500}
    .dr-group.down h3{color:#991b1b}.dr-group.up h3{color:#065f46}.dr-group.stable h3{color:#44403c}
    .dr-alerts{margin-top:14px;border-top:1px solid #e7e2da;padding-top:12px}
    .dr-alerts h3{font-size:13.5px;font-weight:800;margin:0 0 8px;color:#9a3412}
    .dr-alerts ul{margin:0;padding-left:18px;font-size:12.5px;line-height:1.75;color:#292524}
    .dr-alerts li+li{margin-top:3px}
    .dr-note{margin:10px 0 0}
    .dr-rules{font-size:12px;color:var(--dr-muted);margin-top:12px}
    .dr-rules summary{cursor:pointer;font-weight:600;color:#44403c}
    .dr-rules p{line-height:1.7;margin:8px 0 0}
    .dr-section-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:20px 0 12px}
    .dr-section-title{font-size:17px;font-weight:800;margin:0;color:#1c1917}
    .dr-filter-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:14px;padding:9px 12px;background:#fff;border:1px solid var(--dr-line);border-radius:10px}
    .dr-pills{display:inline-flex;align-items:center;gap:5px;flex-wrap:wrap}
    .dr-pill-btn{border:1px solid #d6cfc5;background:#faf8f5;color:#292524;font:inherit;font-size:12.5px;font-weight:600;padding:5px 12px;border-radius:7px;cursor:pointer;transition:all 120ms ease}
    .dr-pill-btn:hover{background:#ebe5dc;color:#1c1917}
    .dr-pill-btn.active{background:#1c1917;color:#ffffff;border-color:#1c1917;font-weight:700}
    .dr-pill-btn.tone-down.active{background:#dc2626;color:#ffffff;border-color:#dc2626}
    .dr-pill-btn.tone-pending.active{background:#ea580c;color:#ffffff;border-color:#ea580c}
    .dr-pill-btn.tone-up.active{background:#047857;color:#ffffff;border-color:#047857}
    .dr-toggle-cust{border:1px solid var(--dr-line);background:#fff;color:#1c1917;font:inherit;font-size:12px;font-weight:700;padding:6px 12px;border-radius:8px;cursor:pointer}
    .dr-toggle-cust:hover{border-color:#ea580c;color:#ffffff;background:#ea580c}
    .dr-total{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:14px}
    .dr-total article{background:#fff;border:1px solid var(--dr-line);border-radius:12px;padding:15px 18px;box-shadow:0 1px 3px rgba(28,25,23,.06)}
    .dr-total article:first-child{background:linear-gradient(135deg,#292524 0%,#1c1917 100%);border-color:#1c1917;color:#ffffff}
    .dr-total article:first-child h3{color:#fed7aa}
    .dr-total article:first-child strong{color:#ffffff}
    .dr-total article:first-child small{color:#d6d3d1}
    .dr-total h3{font-size:12px;font-weight:700;color:var(--dr-muted);margin:0}
    .dr-total strong{font-size:26px;font-weight:800;display:block;margin:6px 0 6px;color:#1c1917;font-variant-numeric:tabular-nums}
    .dr-total small{font-size:12px;line-height:1.7;display:block;color:var(--dr-muted);font-weight:500}
    .dr-store{background:#fff;border:1px solid var(--dr-line);border-radius:12px;margin-bottom:12px;padding:16px 18px;box-shadow:0 1px 3px rgba(28,25,23,.06);transition:border-color 140ms ease}
    .dr-store:hover{border-color:#ea580c}
    .dr-store.status-down,.dr-store.status-mixed{border:2px solid #dc2626;border-left:5px solid #dc2626}
    .dr-store.status-pending,.dr-store.status-unknown{border-color:#ea580c;border-left:5px solid #ea580c}
    .dr-store.status-up{border-left:5px solid #047857}
    .dr-store-header{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px;padding-bottom:10px;border-bottom:1px solid #e7e2da}
    .dr-store-header a{color:#1c1917;font-size:16px;font-weight:800;text-decoration:none}
    .dr-store-header a:hover{color:#ea580c}
    .dr-store-header small{font-size:12px;color:var(--dr-muted);margin-left:10px;font-weight:600}
    .dr-badge{border-radius:6px;padding:3px 10px;font-size:12px;font-weight:700;background:#ebe5dc;color:#1c1917;white-space:nowrap}
    .dr-badge.down,.dr-badge.mixed{background:#dc2626;color:#ffffff}
    .dr-badge.up{background:#047857;color:#ffffff}
    .dr-badge.pending,.dr-badge.unknown{background:#ea580c;color:#ffffff}
    .dr-metrics{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px}
    .dr-metric{padding:10px 12px;border-radius:9px;background:#faf8f5;border:1px solid #e7e2da}
    .dr-metric.has-drop{background:#fee2e2;border-color:#dc2626}
    .dr-metric.has-up{background:#d1fae5;border-color:#047857}
    .dr-metric h4{font-size:11.5px;color:var(--dr-muted);font-weight:700;margin:0 0 4px}
    .dr-value{font-size:19px;font-weight:800;white-space:nowrap;color:#1c1917;font-variant-numeric:tabular-nums}
    .dr-comparison{font-size:11px;color:var(--dr-muted);line-height:1.65;margin-top:5px}
    .dr-change{display:block;font-size:12px;font-weight:600}
    .dr-change.alert{font-weight:800;color:#b91c1c}
    .dr-change.alert-up{font-weight:800;color:#065f46}
    .dr-base{font-size:10.5px;color:#78716c;display:block}
    .dr-store-note{margin:10px 0 0;padding:8px 11px;border-radius:7px;background:#ffedd5;border:1px solid #fdba74;font-size:12px;font-weight:600;color:#9a3412;line-height:1.55}
    .dr-customers{border-top:1px solid #e7e2da;margin-top:12px;padding-top:10px}
    .dr-customers > summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12.5px;font-weight:700;color:#292524;padding:4px 0}
    .dr-customers > summary::-webkit-details-marker{display:none}
    .dr-customers > summary:hover{color:#ea580c}
    .dr-cust-alert-pill{padding:2px 8px;border-radius:6px;background:#ea580c;color:#ffffff;font-size:11px;font-weight:700}
    .dr-customer-platform{margin-top:10px;padding:10px 12px;background:#faf8f5;border-radius:9px;border:1px solid #e7e2da}
    .dr-customer-platform h4{font-size:12px;font-weight:750;color:#1c1917;margin:0 0 8px}
    .dr-customer-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
    .dr-customer-grid .dr-value{font-size:17px}
    .dr-history{color:#ffffff;background:#ea580c;border-radius:8px;padding:8px 12px;font-size:12px;font-weight:700;margin-top:10px}
    @media(max-width:1080px){.dr-metrics{grid-template-columns:repeat(3,minmax(0,1fr))}.dr-groups{grid-template-columns:1fr}}
    @media(max-width:640px){main{padding:14px}.dr-summary{padding:16px}.dr-total{grid-template-columns:1fr}.dr-store{padding:14px}.dr-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.dr-store-header small{display:block;margin:3px 0 0}}
  `;
  document.head.append(style);
  let activeFilter = 'all';
  let expandAllCustomers = false;
  const statusRank = { down: 0, mixed: 1, pending: 2, unknown: 3, up: 4, stable: 5 };
  function renderCustomerDetails(store, date) {
    const platforms = customerDetails(records, date, store);
    const hasCustAlert = platforms.some(p => p.metrics.some(m => m.comparisons.some(c => reached(c.change))));
    return `<details class="dr-customers"${expandAllCustomers ? ' open' : ''}><summary><span>▸ 新老客转化与复购明细（按平台）</span><span>${hasCustAlert ? '<span class="dr-cust-alert-pill">有 ±10% 波动</span>' : '点击展开'}</span></summary><p class="dr-note">按平台展示；新老客转化指进店后下单，复购率使用平台近7日 / 近30日口径，缺少导出值显示“未采集”。</p>${platforms.map(p => `<div class="dr-customer-platform"><h4>${esc(p.platform)}</h4><div class="dr-customer-grid">${p.metrics.map(m => `<div><h4>${m.label}</h4><div class="dr-value">${m.current === null ? '未采集' : value(m.current, 'rate')}</div>${m.comparisons.map((c,i) => `<div class="dr-comparison">${i === 0 ? '较前一日' : '较上周同日'}<span class="dr-change ${reached(c.change) ? (c.change > 0 ? 'alert-up' : 'alert') : ''}">${c.point === null ? '无可比数据' : `${points(c.point)} / ${percent(c.change)}`}</span><span class="dr-base">${c.date.slice(5)}：${c.previous === null ? '未采集' : value(c.previous, 'rate')}</span></div>`).join('')}</div>`).join('')}</div></div>`).join('')}</details>`;
  }
  function update() {
    const date = dateSelect.value;
    if (!date) { report.innerHTML = '<p class="dr-note">暂无日报数据。</p>'; return; }
    const rows = analyze(records, targetStores, date).sort((a, b) => (statusRank[a.status] ?? 9) - (statusRank[b.status] ?? 9) || (b.current.income || 0) - (a.current.income || 0));
    const chinaToday = new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    const isYesterday = shift(chinaToday, -1) === date;
    const groups = [
      ['down', '异常下滑', rows.filter(r => r.status === 'down' || r.status === 'mixed')],
      ['up', '明显上涨', rows.filter(r => r.status === 'up' || r.status === 'mixed')],
      ['stable', '营业额稳定', rows.filter(r => r.status === 'stable')],
    ];
    const pending = rows.filter(r => r.status === 'pending' || r.status === 'unknown');
    const filteredRows = rows.filter(r => {
      if (activeFilter === 'down') return r.status === 'down' || r.status === 'mixed';
      if (activeFilter === 'pending') return r.status === 'pending' || r.status === 'unknown';
      if (activeFilter === 'up') return r.status === 'up' || r.status === 'mixed';
      if (activeFilter === 'stable') return r.status === 'stable';
      return true;
    });
    const groupHtml = groups.map(([key, label, list]) => `<div class="dr-group ${key}"><h3>${label} · ${list.length} 家</h3><p>${list.length ? list.map(r => `${esc(r.store)}${key === 'stable' ? '' : `（${r.signals.filter(s => s.key === 'income' && s.complete && (key === 'down' ? s.change < 0 : s.change > 0)).map(s => `${s.basis} ${percent(s.change)}`).join('；')}）`}`).join('<br>') : '暂无'}</p></div>`).join('');
    const alerts = rows.map(r => {
      const signals = r.signals.filter(s => s.key !== 'income' || !s.complete || r.status === 'pending');
      if (!signals.length) return '';
      return `<li><b>${esc(r.store)}</b>：${signals.map(s => `${metricLabel(s.key)}${s.basis} ${percent(s.change)}${s.point === null ? '' : `（${points(s.point)}）`}${s.complete ? '' : `〔仅${esc(s.platforms.join('、'))}可比〕`}`).join('；')}。</li>`;
    }).filter(Boolean);
    const totalNow = aggregate(records.filter(r => r.date === date));
    const totalCompare = [compare(records, date, shift(date,-1)), compare(records, date, shift(date,-7))];
    function comparison(c, key, type, i) {
      const change = c.changes[key];
      const delta = type === 'rate' && c.now[key] !== null && c.then[key] !== null ? `${points(c.now[key] - c.then[key])} / ${percent(change)}` : percent(change);
      const cls = reached(change) ? (change > 0 ? 'alert-up' : 'alert') : '';
      return `<div class="dr-comparison">${i === 0 ? '较前一日' : '较上周同日'}<span class="dr-change ${cls}">${delta}</span><span class="dr-base">${c.date.slice(5)}：${value(c.then[key],type)}${!c.complete && c.count ? ` · 仅${esc(c.platforms.join('、'))}；当日 ${value(c.now[key],type)}` : ''}</span></div>`;
    }
    const filterButtons = [
      ['all', `全部门店 (${rows.length})`, ''],
      ['down', `异常下滑 (${groups[0][2].length})`, 'tone-down'],
      ['pending', `待核实 (${pending.length})`, 'tone-pending'],
      ['up', `明显上涨 (${groups[1][2].length})`, 'tone-up'],
      ['stable', `稳定 (${groups[2][2].length})`, ''],
    ].map(([k, lbl, tone]) => `<button type="button" class="dr-pill-btn ${tone}${activeFilter === k ? ' active' : ''}" data-dr-filter="${k}">${lbl}</button>`).join('');
    report.innerHTML = `<nav class="dr-anchor-bar" aria-label="日报分区快速跳转"><a href="#drSummarySec">AI 日报概况</a><a href="#drStoresSec">门店经营详情（异常置顶）</a><a href="#aiWeekAnalysis">AI 周分析</a><a href="#incomeBars">横向对比图表</a></nav><section class="dr-summary" id="drSummarySec"><div class="dr-heading"><h2>AI 日报概况</h2><span>${date}${isYesterday ? ' · 昨日' : ''} · 对比 ${shift(date,-1)} / ${shift(date,-7)}</span></div><p class="dr-lead">${isYesterday ? '昨日' : '当日'}营业额 ¥${number(totalNow.income,2)}；${groups[0][2].length} 家下滑异常，${groups[1][2].length} 家明显上涨，${groups[2][2].length} 家保持稳定${pending.length ? `，${pending.length} 家比较数据待核实` : ''}。</p><div class="dr-groups">${groupHtml}</div>${pending.length ? `<p class="dr-note">待核实：${pending.map(r=>`${esc(r.store)}（${r.missing.length ? `当日缺少${esc(r.missing.join('、'))}` : '前一日或上周同日比较不完整 / 基数为零'}）`).join('；')}。</p>` : ''}${alerts.length ? `<div class="dr-alerts"><h3>曝光与转化提醒</h3><ul>${alerts.join('')}</ul></div>` : '<p class="dr-note">可比数据中，曝光和转化率未触发 ±10% 提醒。</p>'}${rows.some(r=>r.status==='mixed') ? '<p class="dr-note">涨跌分化门店同时列入上涨和下滑，具体方向以对应比较日期为准。</p>' : ''}${!isYesterday ? '<div class="dr-history">当前查看历史日报，并非昨日经营状态。</div>' : ''}<details class="dr-rules"><summary>判断口径 · 单日变化达到 ±10% 提醒</summary><p>营业额、曝光、进店转化率、下单转化率，只比较所选日期的前一个自然日和上周同日。变化率 =（当日值 − 对比值）÷ 对比值；达到 ±10% 即提醒，转化率同时显示百分点差。例如 10% → 9%，下降 1 个百分点，相对下降 10%。营业额两项比较均完整且未触发才标记稳定；零基数不计算涨跌幅。按同店同平台配对，缺失数据不按零补齐；当日缺报依据近 28 天出现过的平台识别，需要核实是否停业或退出。转化率按漏斗分母加权：进店率按曝光量，下单率按曝光量 × 进店率推算的进店人数；不同平台口径可能有差异。以上为规则自动归纳，不代表已确认原因。</p></details></section><div class="dr-section-head" id="drStoresSec"><h2 class="dr-section-title">${isYesterday ? '昨日' : '当日'}经营详情 <span class="dr-note">${date} · 已自动将异常下滑与待核实门店置顶</span></h2></div><div class="dr-total">${metrics.slice(0,3).map(([key,label,type])=>`<article><h3>总${label}</h3><strong>${value(totalNow[key],type)}</strong>${totalCompare.map((c,i)=>`<small>${i===0?'较前一日':'较上周同日'} ${percent(c.changes[key])}${!c.complete ? ' · 覆盖不完整' : ''}</small>`).join('')}</article>`).join('')}</div><div class="dr-filter-bar"><div class="dr-pills">${filterButtons}</div><button type="button" class="dr-toggle-cust" id="drToggleCust">${expandAllCustomers ? '收起全部新老客明细' : '展开全部新老客明细'}</button></div>${filteredRows.length ? filteredRows.map(r=>`<article class="dr-store status-${r.status}"><div class="dr-store-header"><div><a href="${esc(storeReportFiles[r.store]||'#')}">${esc(r.store)} ↗</a><small>${esc(r.platforms.join(' + ') || '当日无数据')}</small></div><span class="dr-badge ${r.status}">${labels[r.status]}</span></div><div class="dr-metrics">${metrics.map(([key,label,type])=>{const hasDrop = r.comparisons.some(c => reached(c.changes[key]) && c.changes[key] < 0); const hasUp = !hasDrop && r.comparisons.some(c => reached(c.changes[key]) && c.changes[key] > 0); return `<div class="dr-metric${hasDrop ? ' has-drop' : hasUp ? ' has-up' : ''}"><h4>${label}</h4><div class="dr-value">${value(r.current[key],type)}</div>${r.comparisons.map((c,i)=>comparison(c,key,type,i)).join('')}</div>`;}).join('')}</div>${renderCustomerDetails(r.store,date)}${r.missing.length || r.comparisons.some(c=>!c.complete) ? `<p class="dr-store-note">${r.missing.length ? `当日缺少 ${esc(r.missing.join('、'))}；` : ''}${r.comparisons.filter(c=>!c.complete).map(c=>`${c.date}：${c.count ? `仅 ${esc(c.platforms.join('、'))} 可比，涨跌幅按共同样本计算` : '无共同平台数据'}`).join('；')}。</p>` : ''}</article>`).join('') : '<div class="empty">当前筛选条件下暂无门店。</div>'}`;
    report.querySelectorAll('[data-dr-filter]').forEach(btn => btn.addEventListener('click', () => { activeFilter = btn.dataset.drFilter; update(); }));
    report.querySelector('#drToggleCust')?.addEventListener('click', () => { expandAllCustomers = !expandAllCustomers; update(); });
    // Existing change chart also uses the exact prior calendar day and paired samples.
    const chartRows = rows.map(r=>({store:r.store,income_change:r.comparisons[0].changes.income}));
    renderChangeBars('incomeChangeBars', chartRows, 'income_change');
    const conversionRows = rows.map(r => ({store:r.store,...r.current}));
    renderBars('visitBars', conversionRows.filter(r=>r.visit_conversion !== null), 'visit_conversion', v=>value(v,'rate'));
    renderBars('orderBars', conversionRows.filter(r=>r.order_conversion !== null), 'order_conversion', v=>value(v,'rate'));
    document.getElementById('previousDateLabel').textContent = `对比 ${shift(date,-1)}，按同店同平台；无可比数据不补零`;
  }
  dateSelect.addEventListener('change', update);
  update();
})();
