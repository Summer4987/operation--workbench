/* Daily and weekly reviews share one revenue classification rule. */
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
  function analyze(all, stores, date, full = all) {
    const day = shift(date, -1), week = shift(date, -7);
    return stores.map(store => {
      const current = all.filter(r => r.store === store && r.date === date);
      const expected = new Set(all.filter(r => r.store === store && r.date >= shift(date, -28) && r.date <= date).map(r => r.platform));
      const missing = [...expected].filter(p => !current.some(r => r.platform === p));
      const comparisons = [compare(all, date, day, store), compare(all, date, week, store)];
      const dayRows = full.filter(r => r.store === store && r.date === date);
      const closed = dayRows.length === 2 && ['美团','饿了么'].every(p => dayRows.some(r => r.platform === p && r.orders === 0));
      const signals = closed ? [] : comparisons.flatMap((c, i) => ['income', 'impressions', 'visit_conversion', 'order_conversion'].filter(k => reached(c.changes[k])).map(k => ({key: k, change: c.changes[k], point: k.endsWith('conversion') ? c.now[k] - c.then[k] : null, basis: i === 0 ? '较前一日' : '较上周同日', complete: c.complete, date: c.date, platforms: c.platforms})));
      const reference = comparisons[1];
      const status = closed ? 'closed' : !current.length || missing.length ? 'pending'
        : classifyChange(reference.complete ? reference.changes.income : null);
      return {store, current: aggregate(current), comparisons, missing, signals, status,
        split: platformTotals(current), platforms: [...new Set(current.map(r => r.platform))]};
    });
  }

  function classifyChange(change) {
    if (!Number.isFinite(change)) return 'unknown';
    if (!reached(change)) return 'stable';
    return change > 0 ? 'up' : 'down';
  }

  function platformTotals(rows) {
    return ['美团', '饿了么'].map(platform => ({
      platform, ...aggregate(rows.filter(r => r.platform === platform))
    }));
  }

  function analyzeWeek(all, stores, date) {
    const start = shift(date, -13), middle = shift(date, -6);
    const period = all.filter(r => r.date >= start && r.date <= date);
    return stores.map(store => {
      const rows = period.filter(r => r.store === store);
      const expected = new Set(all.filter(r => r.store === store && r.date >= shift(date,-28) && r.date <= date).map(r => r.platform));
      const slots = new Set(rows.map(r => JSON.stringify([r.date,r.platform])));
      const complete = expected.size > 0 && slots.size === 14 * expected.size && slots.size === rows.length;
      const currentRows = rows.filter(r => r.date >= middle);
      const current = aggregate(currentRows);
      const previous = aggregate(rows.filter(r => r.date < middle));
      const change = complete ? pct(current.income, previous.income) : null;
      const status = complete ? classifyChange(change) : 'pending';
      return {store, current, previous, status, change, split:platformTotals(currentRows)};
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
  const api = {LIMIT, shift, aggregate, compare, analyze, analyzeWeek, customerDetails};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof document === 'undefined' || typeof records === 'undefined') return;

  const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number = (v, digits = 0) => v === null ? '—' : Number(v).toLocaleString('zh-CN', {minimumFractionDigits: digits, maximumFractionDigits: digits});
  const percent = v => v === null ? '无可比基准' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(1)}%`;
  const points = v => `${v >= 0 ? '+' : ''}${(v * 100).toFixed(1)}个百分点`;
  const value = (v, type) => v === null ? '—' : type === 'rate' ? `${(v * 100).toFixed(1)}%` : type === 'money' ? `¥${number(v, 2)}` : number(v);
  const labels = {closed:'暂停营业', down:'异常下滑', up:'明显上涨', stable:'营业额稳定', pending:'数据待核实', unknown:'比较数据不足'};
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
    body{background:#f5f7fa !important;color:#0f172a}
    main{max-width:1440px;margin:0 auto;padding:20px 24px 32px}
    #dailyReview{--dr-muted:#64748b;--dr-line:#dce3ec;--dr-soft:#f8fafc;--dr-brand:#2563eb;color:#0f172a}
    .compare-grid > .chart-box{min-width:0}
    .customer-chart{overflow-x:auto}
    main > .panel[hidden],main > .compare-grid[hidden],#fallbackNotice[hidden]{display:none!important}
    .dr-platforms{display:flex;gap:4px;padding:4px;background:#e9eef5;border-radius:10px;margin-bottom:14px;width:fit-content;max-width:100%}
    .dr-platforms button{appearance:none;background:none;border:1px solid transparent;color:#475569;font:inherit;font-size:13px;font-weight:650;cursor:pointer;padding:8px 14px;border-radius:7px}
    .dr-platforms button[aria-pressed=true]{background:white;color:#162336;box-shadow:0 1px 4px #0f172a12}
    .dr-platforms button[data-platform="美团"][aria-pressed=true]{background:#fff7ed;color:#b74409;border-color:#fdba74}
    .dr-platforms button[data-platform="饿了么"][aria-pressed=true]{background:#eff6ff;color:#1d4ed8;border-color:#93c5fd}
    @media(max-width:480px){.dr-platforms{width:100%}.dr-platforms button{flex:1;padding:8px 2px}}
    .dr-anchor-bar{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:14px;padding:7px 10px;background:#fff;border:1px solid var(--dr-line);border-radius:10px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
    .dr-anchor-bar a{padding:5px 11px;border-radius:7px;font-size:12.5px;font-weight:600;color:#475569;text-decoration:none;transition:all 120ms ease}
    .dr-anchor-bar a:hover{background:#eff6ff;color:#1d4ed8}
    .dr-summary{background:#fff;border:1px solid var(--dr-line);border-top:3px solid #2563eb;border-radius:12px;padding:20px 22px;margin-bottom:16px;box-shadow:0 1px 3px rgba(15,23,42,.05)}
    .dr-heading{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
    .dr-heading h2{margin:0;font-size:16.5px;font-weight:750;color:#0f172a;letter-spacing:-0.01em}
    .dr-heading span,.dr-note{font-size:12px;color:var(--dr-muted);line-height:1.6}
    .dr-lead{font-size:16px;font-weight:700;line-height:1.6;margin:12px 0 14px;color:#0f172a}
    .dr-groups{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
    .dr-group{border:1px solid var(--dr-line);border-left:3.5px solid #94a3b8;border-radius:10px;padding:12px 14px;background:#fff}
    .dr-group.down{background:#fffafa;border-color:#fecaca;border-left-color:#dc2626}
    .dr-group.up{background:#f7fdf9;border-color:#a7f3d0;border-left-color:#059669}
    .dr-group.stable{background:#f8fafc;border-color:#dce3ec;border-left-color:#94a3b8}
    .dr-group h3{font-size:12.5px;font-weight:700;margin:0 0 6px}
    .dr-group p{font-size:12.5px;line-height:1.65;margin:0;color:#334155}
    .dr-group.down h3{color:#b91c1c}.dr-group.up h3{color:#047857}.dr-group.stable h3{color:#475569}
    .dr-alerts{margin-top:14px;border-top:1px solid #eef2f6;padding-top:12px}
    .dr-alerts summary{cursor:pointer;font-size:13px;font-weight:700;margin:0 0 8px;color:#b45309}
    .dr-alerts ul{margin:0;padding-left:18px;font-size:12.5px;line-height:1.75;color:#334155}
    .dr-alerts li+li{margin-top:3px}
    .dr-note{margin:10px 0 0}
    .dr-rules{font-size:12px;color:var(--dr-muted);margin-top:12px}
    .dr-rules summary{cursor:pointer;font-weight:600;color:#475569}
    .dr-rules p{line-height:1.7;margin:8px 0 0}
    .dr-section-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:20px 0 12px}
    .dr-section-title{font-size:16.5px;font-weight:750;margin:0;color:#0f172a}
    .dr-filter-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:14px;padding:8px 12px;background:#fff;border:1px solid var(--dr-line);border-radius:10px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
    .dr-pills{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}
    .dr-pill-btn{border:1px solid transparent;background:#f1f5f9;color:#475569;font:inherit;font-size:12.5px;font-weight:600;padding:5px 12px;border-radius:7px;cursor:pointer;transition:all 120ms ease}
    .dr-pill-btn:hover{background:#e2e8f0;color:#0f172a}
    .dr-pill-btn.active{background:#2563eb;color:#ffffff;border-color:#2563eb;font-weight:650;box-shadow:0 1px 2px rgba(37,99,235,.22)}
    .dr-pill-btn.tone-down.active{background:#fef2f2;color:#b91c1c;border-color:#fca5a5;box-shadow:none}
    .dr-pill-btn.tone-pending.active{background:#fffbeb;color:#b45309;border-color:#fcd34d;box-shadow:none}
    .dr-pill-btn.tone-up.active{background:#ecfdf5;color:#047857;border-color:#6ee7b7;box-shadow:none}
    .dr-toggle-cust{border:1px solid var(--dr-line);background:#fff;color:#334155;font:inherit;font-size:12px;font-weight:600;padding:5px 11px;border-radius:8px;cursor:pointer;transition:all 120ms ease}
    .dr-toggle-cust:hover{background:#f8fafc;border-color:#94a3b8;color:#0f172a}
    .dr-total{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:14px}
    .dr-total article{background:#fff;border:1px solid var(--dr-line);border-radius:12px;padding:16px 20px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
    .dr-total article:first-child{background:linear-gradient(180deg,#f8fbff 0%,#ffffff 100%);border-color:#bfdbfe;border-top:3px solid #2563eb;box-shadow:0 2px 6px rgba(37,99,235,.06)}
    .dr-total h3{font-size:12px;font-weight:650;color:var(--dr-muted);margin:0}
    .dr-total article:first-child h3{color:#1d4ed8}
    .dr-total strong{font-size:30px;font-weight:800;display:block;margin:6px 0 6px;color:#0f172a;font-variant-numeric:tabular-nums;letter-spacing:-0.025em;line-height:1.1}
    .dr-total article:first-child strong{font-size:32px}
    .dr-total small{font-size:12px;line-height:1.7;display:block;color:var(--dr-muted)}
    .dr-store{background:#fff;border:1px solid var(--dr-line);border-radius:12px;margin-bottom:12px;padding:16px 18px;box-shadow:0 1px 2px rgba(15,23,42,.04);transition:border-color 140ms ease,box-shadow 140ms ease}
    .dr-store:hover{border-color:#cbd5e1;box-shadow:0 3px 10px rgba(15,23,42,.06)}
    .dr-store.status-down{border-color:#fecaca;border-left:3.5px solid #dc2626}
    .dr-store.status-pending,.dr-store.status-unknown{border-color:#fde68a;border-left:3.5px solid #d97706}
    .dr-store.status-up{border-left:3.5px solid #059669}
    .dr-store-header{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px;padding-bottom:10px;border-bottom:1px solid #eef2f6}
    .dr-store-header a{color:#0f172a;font-size:15.5px;font-weight:750;text-decoration:none}
    .dr-store-header a:hover{color:#2563eb;text-decoration:underline}
    .dr-store-header small{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12px;color:var(--dr-muted);margin-left:10px}
    .dr-plat-pill{display:inline-flex;align-items:center;gap:4px;padding:1px 7px;border-radius:5px;font-size:11px;font-weight:650;border:1px solid #e2e8f0;background:#f8fafc;color:#475569}
    .dr-plat-pill::before{content:"";width:6px;height:6px;border-radius:999px;background:#94a3b8}
    .dr-plat-pill.mt{background:#fff7ed;border-color:#fed7aa;color:#c2410c}
    .dr-plat-pill.mt::before{background:#f97316}
    .dr-plat-pill.el{background:#eff6ff;border-color:#bfdbfe;color:#1d4ed8}
    .dr-plat-pill.el::before{background:#2563eb}
    .dr-badge{border-radius:6px;padding:3px 9px;font-size:12px;font-weight:650;background:#f1f5f9;color:#475569;border:1px solid #e2e8f0;white-space:nowrap}
    .dr-badge.down{background:#fef2f2;color:#b91c1c;border-color:#fecaca}
    .dr-badge.up{background:#ecfdf5;color:#047857;border-color:#a7f3d0}
    .dr-badge.pending,.dr-badge.unknown{background:#fffbeb;color:#b45309;border-color:#fde68a}
    .dr-metrics{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px}
    .dr-metric{padding:10px 12px;border-radius:9px;background:#f8fafc;border:1px solid #eef2f6}
    .dr-metric.has-drop{background:#fffafa;border-color:#fecaca}
    .dr-metric.has-up{background:#f7fdf9;border-color:#a7f3d0}
    .dr-metric h4{font-size:11.5px;color:var(--dr-muted);font-weight:600;margin:0 0 4px}
    .dr-split{display:grid;gap:4px;padding:7px 0;border-bottom:1px solid #dfe6ee;font-variant-numeric:tabular-nums}
    .dr-split>div,.week-heading{display:flex;justify-content:space-between;align-items:center;gap:3px;flex-wrap:wrap}
    .dr-split span,.dr-split b,.week-store-card .dr-split b{font-size:11.5px;font-weight:600}
    .dr-split .mt{color:#a64e13}.dr-split .el{color:#225ea8}
    .dr-split b{color:#334155}
    .dr-metric{min-width:0}
    .dr-metric .dr-comparison:last-child{border-top:1px solid #e5eaf0;padding-top:3px}
    @media(max-width:1100px){.week-store-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
    @media(max-width:600px){.week-store-grid{grid-template-columns:1fr}.dr-metric .dr-value{font-size:16px;white-space:normal;overflow-wrap:anywhere}.dr-metric{padding:8px}}
    .dr-value{font-size:20px;font-weight:800;white-space:nowrap;color:#0f172a;font-variant-numeric:tabular-nums;letter-spacing:-0.02em}
    .dr-comparison{font-size:11px;color:var(--dr-muted);line-height:1.65;margin-top:5px}
    .dr-change{display:block;font-size:11.5px;font-weight:600;color:#475569}
    .dr-change.alert{font-weight:750;color:#dc2626}
    .dr-change.alert-up{font-weight:750;color:#059669}
    .dr-base{font-size:10.5px;color:#94a3b8;display:block}
    .dr-store-note{margin:10px 0 0;padding:8px 11px;border-radius:7px;background:#fffbeb;border:1px solid #fde68a;font-size:12px;color:#b45309;line-height:1.55}
    .dr-customers{border-top:1px solid #eef2f6;margin-top:12px;padding-top:10px}
    .dr-customers > summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12.5px;font-weight:600;color:#475569;padding:4px 0}
    .dr-customers > summary::-webkit-details-marker{display:none}
    .dr-customers > summary:hover{color:#2563eb}
    .dr-cust-alert-pill{padding:2px 8px;border-radius:6px;background:#fffbeb;border:1px solid #fde68a;color:#b45309;font-size:11px;font-weight:650}
    .dr-customer-platform{margin-top:10px;padding:10px 12px;background:#f8fafc;border-radius:9px;border:1px solid #eef2f6}
    .dr-customer-platform.is-mt{border-left:3px solid #ea580c;background:#fffcf8}
    .dr-customer-platform.is-mt h4{color:#c2410c}
    .dr-customer-platform.is-el{border-left:3px solid #2563eb;background:#f9fbff}
    .dr-customer-platform.is-el h4{color:#1d4ed8}
    .dr-customer-platform h4{font-size:12px;font-weight:700;color:#1e293b;margin:0 0 8px}
    .dr-customer-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
    .dr-customer-grid .dr-value{font-size:17px}
    .dr-history{color:#b45309;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:8px 12px;font-size:12px;font-weight:600;margin-top:10px}
    @media(max-width:1080px){.dr-metrics{grid-template-columns:repeat(3,minmax(0,1fr))}.dr-groups{grid-template-columns:1fr}}
    @media(max-width:640px){main{padding:14px}.dr-summary{padding:16px}.dr-total{grid-template-columns:1fr}.dr-store{padding:14px}.dr-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.dr-store-header small{display:block;margin:3px 0 0}}
  `;
  document.head.append(style);
  let selectedPlatform = '';
  const fullRecords = records;
  let activeFilter = 'all';
  if (typeof payload !== 'undefined' && payload.group?.key === 'direct') {
    const picker = document.createElement('div');
    picker.className = 'dr-platforms';
    picker.setAttribute('role', 'group');
    picker.setAttribute('aria-label', '直营日报平台');
    report.before(picker);
    const allRecords = records;
    for (const platform of ['', '美团', '饿了么']) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.platform = platform;
      button.textContent = platform || '双平台合计';
      button.setAttribute('aria-pressed', String(!platform));
      button.onclick = () => {
        for (const tab of picker.children) tab.setAttribute('aria-pressed', String(tab === button));
        selectedPlatform = platform;
        records = platform ? allRecords.filter(r => r.platform === platform) : allRecords;
        activeFilter = 'all';
        for (const select of document.querySelectorAll('select[id$="ConversionPlatform"]')) {
          if (platform) select.value = platform;
          select.disabled = Boolean(platform);
        }
        dateSelect.dispatchEvent(new Event('change'));
      };
      picker.append(button);
    }
  }
  let expandAllCustomers = false;
  const statusRank = { down: 0, pending: 2, unknown: 3, up: 4, stable: 5 };
  function platformLines(split, key, type, days = 1) {
    if (selectedPlatform) return '';
    return `<div class="dr-split">${split.map(row => `<div>
      <span class="${row.platform === '美团' ? 'mt' : 'el'}">${row.platform}</span>
      <b>${value(row[key] === null ? null : row[key] / days, type)}</b></div>`).join('')}</div>`;
  }

  function weekNote({current, previous, status}) {
    if (status === 'stable') return '';
    const notes = [];
    for (const [key, label] of [['impressions','曝光'], ['order_conversion','下单转化率'], ['ticket','客单价']]) {
      const change = pct(current[key],previous[key]);
      if (change !== null && Math.abs(change) >= LIMIT) notes.push({label,change});
    }
    const largest = notes.sort((a,b) => Math.abs(b.change) - Math.abs(a.change))[0];
    return largest ? `<em>同期波动较大 · ${largest.label} ${percent(largest.change)}</em>` : '';
  }

  function renderWeek(date) {
    const rows = analyzeWeek(records, targetStores, date).sort((a,b) =>
      statusRank[a.status] - statusRank[b.status] || a.change - b.change);
    const comparable = rows.filter(row => row.change !== null);
    function summary(key, title, type) {
      const valid = comparable.filter(r => r.current[key] !== null && r.previous[key] !== null);
      const avg = side => valid.reduce((n,r) => n + r[side][key], 0) / 7;
      const current = avg('current'), previous = avg('previous');
      return `<div class="week-summary-card"><span>${title} · ${valid.length} 家可比</span>
        <strong>${valid.length ? value(current,type) : '—'}</strong>
        <em>${valid.length ? `上期 ${value(previous,type)} · ${percent(pct(current,previous))}` : '可比数据不足'}</em></div>`;
    }
    document.getElementById('aiWeekAnalysis').innerHTML = `
      <div class="week-summary-grid">
        <div class="week-summary-card"><span>日均营业额 · 同店同平台</span>
          <strong>${shift(date,-6)} 至 ${date}</strong>
          <em>对比 ${shift(date,-13)} 至 ${shift(date,-7)}</em></div>
        ${summary('income','日均营业额','money')}${summary('orders','日均单量','int')}
      </div>
      <p class="dr-note">${['down','up','stable'].map(key => `${labels[key]} ${rows.filter(r => r.status === key).length} 家`).join(' · ')} · 待核实 ${rows.length - comparable.length} 家。日均营业额变化达到 ±10% 标记涨跌，缺报或上期营业额为零的门店不计入可比汇总。</p>
      <div class="week-store-grid">${rows.map(r => {
        const valid = r.change !== null;
        const orders = r.current.orders !== null && r.previous.orders !== null
          ? percent(pct(r.current.orders,r.previous.orders)) : '数据不足';
        return `<div class="week-store-card ${r.status}">
          <div class="week-heading"><b>${esc(r.store)}</b><span class="dr-badge ${r.status}">${labels[r.status]}</span></div>
          ${valid ? `<strong>日均 ${value(r.current.income/7,'money')} · ${percent(r.change)}</strong>
            ${platformLines(r.split,'income','money',7)}
            <p>上期日均 ${value(r.previous.income/7,'money')}</p>
            <p>单量变化 ${orders} · 下单转化 ${value(r.current.order_conversion,'rate')}</p>${weekNote(r)}`
          : '<p>请核对两周平台数据和上期营业额。</p>'}
        </div>`;
      }).join('')}</div>`;
  }

  function renderCustomerDetails(store, date) {
    const platforms = customerDetails(records, date, store);
    const hasCustAlert = platforms.some(p => p.metrics.some(m => m.comparisons.some(c => reached(c.change))));
    return `<details class="dr-customers"${expandAllCustomers ? ' open' : ''}><summary><span>▸ 新老客转化与复购明细（按平台）</span><span>${hasCustAlert ? '<span class="dr-cust-alert-pill">有 ±10% 波动</span>' : '点击展开'}</span></summary><p class="dr-note">按平台展示；新老客转化指进店后下单，复购率使用平台近7日 / 近30日口径，缺少导出值显示“未采集”。</p>${platforms.map(p => `<div class="dr-customer-platform ${p.platform.includes('美') ? 'is-mt' : 'is-el'}"><h4>${esc(p.platform)}</h4><div class="dr-customer-grid">${p.metrics.map(m => `<div><h4>${m.label}</h4><div class="dr-value">${m.current === null ? '未采集' : value(m.current, 'rate')}</div>${m.comparisons.map((c,i) => `<div class="dr-comparison">${i === 0 ? '较前一日' : '较上周同日'}<span class="dr-change ${reached(c.change) ? (c.change > 0 ? 'alert-up' : 'alert') : ''}">${c.point === null ? '无可比数据' : `${points(c.point)} / ${percent(c.change)}`}</span><span class="dr-base">${c.date.slice(5)}：${c.previous === null ? '未采集' : value(c.previous, 'rate')}</span></div>`).join('')}</div>`).join('')}</div></div>`).join('')}</details>`;
  }
  function update() {
    const date = dateSelect.value;
    if (!date) { report.innerHTML = '<p class="dr-note">暂无日报数据。</p>'; return; }
    const missingDay = !records.some(r => r.date === date);
    for (const section of document.querySelectorAll('main > .panel, main > .compare-grid, #fallbackNotice')) {
      section.hidden = missingDay;
    }
    if (missingDay) {
      report.innerHTML = '<p class="empty">所选平台当日暂无日报数据，请切换平台或日期。</p>';
      return;
    }
    const rows = analyze(records, targetStores, date, fullRecords).sort((a, b) => (statusRank[a.status] ?? 9) - (statusRank[b.status] ?? 9) || (b.current.income || 0) - (a.current.income || 0));
    const chinaToday = new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    const isYesterday = shift(chinaToday, -1) === date;
    const groups = [
      ['down', '异常下滑', rows.filter(r => r.status === 'down')],
      ['up', '明显上涨', rows.filter(r => r.status === 'up')],
      ['stable', '营业额稳定', rows.filter(r => r.status === 'stable')],
    ];
    const pending = rows.filter(r => r.status === 'pending' || r.status === 'unknown');
    const filteredRows = rows.filter(r => {
      if (activeFilter === 'down') return r.status === 'down';
      if (activeFilter === 'pending') return r.status === 'pending' || r.status === 'unknown';
      if (activeFilter === 'up') return r.status === 'up';
      if (activeFilter === 'stable') return r.status === 'stable';
      return true;
    });
    const groupHtml = groups.map(([key, label, list]) => `
      <div class="dr-group ${key}"><h3>${label} · ${list.length} 家</h3>
        <p>${list.map(r => `${esc(r.store)}　${percent(r.comparisons[1].changes.income)}`).join('<br>') || '暂无'}</p>
      </div>`).join('');
    renderWeek(date);
    const alerts = rows.map(r => {
      const signals = r.signals.filter(s => s.key !== 'income');
      if (!signals.length) return '';
      return `<li><b>${esc(r.store)}</b>：${signals.map(s => `${metricLabel(s.key)}${s.basis} ${percent(s.change)}${s.point === null ? '' : `（${points(s.point)}）`}${s.complete ? '' : `〔仅${esc(s.platforms.join('、'))}可比〕`}`).join('；')}。</li>`;
    }).filter(Boolean);
    const totalNow = aggregate(records.filter(r => r.date === date));
    const totalCompare = [compare(records, date, shift(date,-1)), compare(records, date, shift(date,-7))];
    function comparison(c, key, type, i) {
      const change = c.changes[key];
      const delta = type === 'rate' && c.now[key] !== null && c.then[key] !== null ? `${points(c.now[key] - c.then[key])} / ${percent(change)}` : percent(change);
      const cls = i === 1 && c.complete && reached(change) ? (change > 0 ? 'alert-up' : 'alert') : '';
      return `<div class="dr-comparison">${i === 0 ? '较前一日' : '较上周同日'}<span class="dr-change ${cls}">${delta}</span><span class="dr-base">${c.date.slice(5)}：${value(c.then[key],type)}${!c.complete && c.count ? ` · 仅${esc(c.platforms.join('、'))}；当日 ${value(c.now[key],type)}` : ''}</span></div>`;
    }
    const filterButtons = [
      ['all', `全部门店 (${rows.length})`, ''],
      ['down', `异常下滑 (${groups[0][2].length})`, 'tone-down'],
      ['pending', `待核实 (${pending.length})`, 'tone-pending'],
      ['up', `明显上涨 (${groups[1][2].length})`, 'tone-up'],
      ['stable', `稳定 (${groups[2][2].length})`, ''],
    ].map(([k, lbl, tone]) => `<button type="button" class="dr-pill-btn ${tone}${activeFilter === k ? ' active' : ''}" data-dr-filter="${k}">${lbl}</button>`).join('');
    report.innerHTML = `<nav class="dr-anchor-bar" aria-label="日报分区快速跳转"><a href="#drSummarySec">AI 日报概况</a><a href="#drStoresSec">门店经营详情（异常置顶）</a><a href="#aiWeekAnalysis">AI 周分析</a><a href="#incomeBars">横向对比图表</a></nav><section class="dr-summary" id="drSummarySec"><div class="dr-heading"><h2>AI 日报概况</h2><span>${date}${isYesterday ? ' · 昨日' : ''} · 营业额较上周同日 ${shift(date,-7)} · 阈值 ±10%</span></div><p class="dr-lead">${isYesterday ? '昨日' : '当日'}营业额 ¥${number(totalNow.income,2)}；${groups[0][2].length} 家下滑异常，${groups[1][2].length} 家明显上涨，${groups[2][2].length} 家保持稳定${pending.length ? `，${pending.length} 家比较数据待核实` : ''}。</p><div class="dr-groups">${groupHtml}</div>${pending.length ? `<p class="dr-note">待核实：${pending.map(r=>`${esc(r.store)}（${r.missing.length ? `当日缺少${esc(r.missing.join('、'))}` : '上周同日数据不完整或基数为零'}）`).join('；')}。</p>` : ''}${alerts.length ? `<details class="dr-alerts"><summary>曝光与转化提醒 · ${alerts.length} 家门店</summary><ul>${alerts.join('')}</ul></details>` : '<p class="dr-note">可比数据中，曝光和转化率未触发 ±10% 提醒。</p>'}${!isYesterday ? '<div class="dr-history">当前查看历史日报，并非昨日经营状态。</div>' : ''}<details class="dr-rules"><summary>判断口径 · 单日变化达到 ±10% 提醒</summary><p>营业额、曝光、进店转化率、下单转化率，只比较所选日期的前一个自然日和上周同日。变化率 =（当日值 − 对比值）÷ 对比值；达到 ±10% 即提醒，转化率同时显示百分点差。例如 10% → 9%，下降 1 个百分点，相对下降 10%。门店只按营业额较上周同日的变化分组，达到 +10% 为明显上涨，达到 −10% 为异常下滑，其余为稳定。前一日变化仅供参考。上周同日基数为零或数据不完整时单列待核实。按同店同平台配对，缺失数据不按零补齐；当日缺报依据近 28 天出现过的平台识别，需要核实是否停业或退出。转化率按漏斗分母加权：进店率按曝光量，下单率按曝光量 × 进店率推算的进店人数；不同平台口径可能有差异。以上为规则自动归纳，不代表已确认原因。</p></details></section><div class="dr-section-head" id="drStoresSec"><h2 class="dr-section-title">${isYesterday ? '昨日' : '当日'}经营详情 <span class="dr-note">${date} · 已自动将异常下滑与待核实门店置顶</span></h2></div><div class="dr-total">${metrics.slice(0,3).map(([key,label,type])=>`<article><h3>总${label}</h3><strong>${value(totalNow[key],type)}</strong>${totalCompare.map((c,i)=>`<small>${i===0?'较前一日':'较上周同日'} ${percent(c.changes[key])}${!c.complete ? ' · 覆盖不完整' : ''}</small>`).join('')}</article>`).join('')}</div><div class="dr-filter-bar"><div class="dr-pills">${filterButtons}</div><button type="button" class="dr-toggle-cust" id="drToggleCust">${expandAllCustomers ? '收起全部新老客明细' : '展开全部新老客明细'}</button></div>${filteredRows.length ? filteredRows.map(r=>r.status==='closed'?`<article class="dr-store"><strong>${esc(r.store)}</strong> · 暂停营业，全天零单</article>`:`<article class="dr-store status-${r.status}"><div class="dr-store-header"><div><a href="${esc(storeReportFiles[r.store]||'#')}">${esc(r.store)}</a><small>${r.platforms.length ? r.platforms.map(p => `<span class="dr-plat-pill ${p.includes('美') ? 'mt' : 'el'}">${esc(p)}</span>`).join('') : '当日无数据'}</small></div><span class="dr-badge ${r.status}">${labels[r.status]}</span></div><div class="dr-metrics">${metrics.map(([key,label,type])=>{const ref = r.comparisons[1];
      const delta = ref.complete && !r.missing.length ? ref.changes[key] : null;
      const hasDrop = classifyChange(delta) === 'down', hasUp = classifyChange(delta) === 'up'; return `<div class="dr-metric${hasDrop ? ' has-drop' : hasUp ? ' has-up' : ''}"><h4>${label}</h4><div class="dr-value">${value(r.current[key],type)}</div>${platformLines(r.split,key,type)}${comparison(r.comparisons[1],key,type,1)}${comparison(r.comparisons[0],key,type,0)}</div>`;}).join('')}</div>${renderCustomerDetails(r.store,date)}${r.missing.length || r.comparisons.some(c=>!c.complete) ? `<p class="dr-store-note">${r.missing.length ? `当日缺少 ${esc(r.missing.join('、'))}；` : ''}${r.comparisons.filter(c=>!c.complete).map(c=>`${c.date}：${c.count ? `仅 ${esc(c.platforms.join('、'))} 可比，涨跌幅按共同样本计算` : '无共同平台数据'}`).join('；')}。</p>` : ''}</article>`).join('') : '<div class="empty">当前筛选条件下暂无门店。</div>'}`;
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
