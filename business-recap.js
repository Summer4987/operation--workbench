(() => {
  const host = document.getElementById('businessRecap');
  if (!host) return;

  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  const num = (x, max = 2) => x == null || Number.isNaN(x)
    ? '—'
    : Number(x).toLocaleString('zh-CN', { maximumFractionDigits: max });

  const intNum = x => num(x, 0);
  const sign = (x, max = 2) => x == null ? '—' : (x > 0 ? '+' : '') + num(x, max);
  const isRate = k => /conversion|repurchase/.test(k);
  const isMoney = k => k === 'income' || k === 'profit' || k === 'spend';

  const moneyParts = x => {
    if (x == null || Number.isNaN(x)) return '—';
    const abs = Math.abs(x);
    const fixed = abs.toFixed(2);
    const [whole, dec] = fixed.split('.');
    const formatted = Number(whole).toLocaleString('zh-CN');
    const prefix = x < 0 ? '-¥' : '¥';
    return dec === '00'
      ? `${prefix}${formatted}`
      : `${prefix}${formatted}<span class="br-cents">.${dec}</span>`;
  };

  const moneyShort = (x, withSign = false) => {
    if (x == null || Number.isNaN(x)) return '—';
    const prefix = withSign ? (x > 0 ? '+¥' : x < 0 ? '-¥' : '¥') : (x < 0 ? '-¥' : '¥');
    const abs = Math.abs(x);
    return prefix + abs.toLocaleString('zh-CN', { maximumFractionDigits: abs >= 10 ? 0 : 2 });
  };

  const pct = (diff, base) => {
    if (diff == null || !base) return '';
    const v = (diff / Math.abs(base)) * 100;
    return `${v > 0 ? '+' : ''}${v.toFixed(1)}%`;
  };

  const rateVal = x => x == null ? '—' : (x * 100).toFixed(1) + '%';
  const rateDiff = (a, b) => {
    if (a == null || b == null) return null;
    const d = (a - b) * 100;
    return `${d > 0 ? '+' : ''}${d.toFixed(1)}pp`;
  };

  const fieldVal = (k, x) => {
    if (x == null) return '—';
    if (isRate(k)) return rateVal(x);
    if (isMoney(k)) return '¥' + num(x, 2);
    if (k === 'roi') return num(x, 2);
    return num(x, 2);
  };

  const tone = (x, neutral = false) => {
    if (neutral || x == null || x === 0) return 'flat';
    return x > 0 ? 'up' : 'down';
  };

  const platKey = p => p === '美团' ? 'mt' : 'el';
  const platShort = p => p === '美团' ? '美团' : '淘宝';
  const label = r => `${r.day.slice(5)} ${r.period}${r.stamp ? ' ' + r.stamp : ''}`;
  const dateRange = r => `${r.day.slice(5)}${r.stamp ? ' ' + r.stamp : ''} 对比上周 ${r.base.slice(5)}${r.baseStamp ? ' ' + r.baseStamp : ''}`;

  const titles = {
    orders: '订单数',
    income: '营业收入',
    profit: '订单毛利',
    spend: '推广花费',
    impressions: '曝光次数',
    visit_conversion: '进店率',
    order_conversion: '下单率',
    new_customer_orders: '新客单',
    old_customer_orders: '老客单',
    new_customer_order_conversion: '新客下单率',
    old_customer_order_conversion: '老客下单率',
    repurchase_rate_30d: '30日复购率',
    roi: '估算推广回报(ROI)',
    rating: '评价样本均分',
    complaints: '客诉次数',
    negative: '差评条数'
  };

  const driverNames = {
    '曝光': '曝光变化',
    '进店率': '进店率变化',
    '下单率': '下单率变化'
  };

  const trackMeta = {
    '待跟进': { cls: '', text: '' },
    '已处理': { cls: 'done', text: '已处理' },
    '继续观察': { cls: 'watch', text: '观察中' },
    '暂不处理': { cls: 'skip', text: '暂不处理' }
  };

  let data, index = 0, filter = '重点', openStore = '';

  const getProfitDiff = s => {
    if (!s.parts || !s.parts.length) return null;
    if (!s.parts.every(p => p.now.profit != null && p.base.profit != null)) return null;
    return s.parts.reduce((sum, p) => sum + (p.now.profit - p.base.profit), 0);
  };

  const getLeadPart = s => {
    if (!s.parts || !s.parts.length) return null;
    return [...s.parts].sort((a, b) => Math.abs(b.diff || 0) - Math.abs(a.diff || 0))[0];
  };

  function candidate(r) {
    return r.diff > 0
      && r.parts.some(p => r.summary.startsWith(p.platform) && p.diff > 0 && p.driver)
      && r.parts.every(p => p.now.profit != null && p.base.profit != null)
      && r.parts.reduce((sum, p) => sum + p.now.profit - p.base.profit, 0) > 0;
  }

  function extractDriverChips(s, isQuick) {
    const chips = [];
    for (const p of s.parts) {
      if (p.diff != null) {
        chips.push(
          `<span class="br-chip br-chip-${platKey(p.platform)}">` +
          `<i class="br-dot br-dot-${platKey(p.platform)}"></i>` +
          `${platShort(p.platform)} <b class="br-t-${tone(p.diff)}">${sign(p.diff, 0)}</b></span>`
        );
      }
    }
    const lead = getLeadPart(s);
    if (!lead) return chips.join('');

    if (!isQuick) {
      const a = lead.now, b = lead.base;
      if (lead.driver === '下单率' && a.order_conversion != null && b.order_conversion != null) {
        const d = a.order_conversion - b.order_conversion;
        chips.push(`<span class="br-chip br-chip-${tone(d)}">下单率 ${rateVal(b.order_conversion)}→${rateVal(a.order_conversion)}</span>`);
      } else if (lead.driver === '进店率' && a.visit_conversion != null && b.visit_conversion != null) {
        const d = a.visit_conversion - b.visit_conversion;
        chips.push(`<span class="br-chip br-chip-${tone(d)}">进店率 ${rateVal(b.visit_conversion)}→${rateVal(a.visit_conversion)}</span>`);
      } else if (lead.driver === '曝光' && a.impressions != null && b.impressions != null) {
        const d = a.impressions - b.impressions;
        chips.push(`<span class="br-chip br-chip-${tone(d)}">曝光 ${sign(d, 0)}</span>`);
      }

      const oldDiff = a.old_customer_orders != null && b.old_customer_orders != null
        ? a.old_customer_orders - b.old_customer_orders : null;
      const newDiff = a.new_customer_orders != null && b.new_customer_orders != null
        ? a.new_customer_orders - b.new_customer_orders : null;
      if (oldDiff != null || newDiff != null) {
        const pickOld = Math.abs(oldDiff || 0) >= Math.abs(newDiff || 0);
        const val = pickOld ? oldDiff : newDiff;
        if (val) {
          chips.push(`<span class="br-chip br-chip-${tone(val)}">${pickOld ? '老客' : '新客'} ${sign(val, 0)}单</span>`);
        }
      }

      const negTotal = s.parts.reduce((acc, p) => acc + (p.now.negative || 0), 0);
      const compTotal = s.parts.reduce((acc, p) => acc + (p.now.complaints || 0), 0);
      if (compTotal > 0) chips.push(`<span class="br-chip br-chip-warn">客诉 ${compTotal}</span>`);
      else if (negTotal >= 2) chips.push(`<span class="br-chip br-chip-warn">差评 ${negTotal}</span>`);
    }
    return chips.join('');
  }

  function renderOverview(r, up, down) {
    const [orders, diff] = r.metrics.orders;
    const base = orders - diff;
    const pctStr = pct(diff, base);
    const flatCount = Math.max(0, r.count - up.length - down.length);
    const incomplete = r.stores.length - r.count;

    const scopeLabel = incomplete > 0
      ? `可比 ${r.count} 家店总单量较上周同期`
      : `${r.count} 家店总单量较上周同期`;

    const platEntries = Object.entries(r.platforms)
      .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
      .map(([p, v]) => `
        <div class="br-plat-pill br-plat-${platKey(p)}">
          <i class="br-dot br-dot-${platKey(p)}"></i>
          <span>${esc(p)}</span>
          <strong class="br-t-${tone(v)}">${sign(v, 0)} 单</strong>
        </div>`).join('');

    const metricMeta = {
      orders: { name: '总订单', unit: '单', money: false, neutral: false },
      income: { name: '营业收入', unit: '', money: true, neutral: false },
      profit: { name: '订单毛利', unit: '', money: true, neutral: false },
      spend: { name: '推广花费', unit: '', money: true, neutral: true }
    };
    const maxPairs = r.stores.length * 2;
    const kpiCount = Object.keys(r.metrics).length;

    const kpis = Object.entries(r.metrics).map(([k, [v, d, count]]) => {
      const m = metricMeta[k] || { name: data.fields[k] || k, unit: '', money: false, neutral: false };
      const prev = v - d;
      const pStr = pct(d, prev);
      const t = tone(d, m.neutral);
      const valHtml = m.money ? moneyParts(v) : `${intNum(v)}<span class="br-unit">${m.unit}</span>`;
      const diffHtml = m.money ? moneyShort(d, true) : `${sign(d, 0)} ${m.unit}`;
      const covHtml = count < maxPairs ? `<span class="br-kpi-cov" title="双周均有数据的店端记录数">${count}/${maxPairs} 店端</span>` : '';
      return `
        <article class="br-kpi">
          <div class="br-kpi-top">
            <span class="br-kpi-label">${esc(m.name)}</span>
            ${covHtml}
          </div>
          <div class="br-kpi-val">${valHtml}</div>
          <div class="br-kpi-foot">
            <span class="br-badge br-badge-${t}">${diffHtml}${pStr ? ' · ' + pStr : ''}</span>
            <span class="br-kpi-sub">上周 ${m.money ? moneyShort(prev) : intNum(prev) + m.unit}</span>
          </div>
        </article>`;
    }).join('');

    return `
      <section class="br-card br-overview">
        <div class="br-verdict">
          <div class="br-verdict-main">
            <div class="br-verdict-title">
              <span class="br-verdict-scope">${scopeLabel}</span>
              <span class="br-hero-delta br-badge-${tone(diff)}">
                ${diff === 0 ? '持平' : `${sign(diff, 0)} 单`}
                ${pctStr ? `<small>${pctStr}</small>` : ''}
              </span>
            </div>
            <div class="br-pulse-row">
              <span class="br-pulse br-pulse-up">▲ ${up.length} 店增长</span>
              <span class="br-pulse br-pulse-down">▼ ${down.length} 店下降</span>
              ${flatCount ? `<span class="br-pulse br-pulse-flat">● ${flatCount} 店持平</span>` : ''}
              ${incomplete > 0 ? `<span class="br-pulse br-pulse-warn">另有 ${incomplete} 店缺同期数据</span>` : ''}
            </div>
          </div>
          <div class="br-plat-group">${platEntries}</div>
        </div>
        <div class="br-kpi-grid br-kpi-cols-${Math.min(kpiCount, 4)}">${kpis}</div>
      </section>`;
  }

  function renderFocusCard(kind, tagText, s, isQuick) {
    if (!s) return '';
    const profitDiff = getProfitDiff(s);
    const chips = extractDriverChips(s, isQuick);
    return `
      <button type="button" class="br-focus br-focus-${kind}" data-store="${esc(s.store)}">
        <div class="br-focus-head">
          <div class="br-focus-id">
            <span class="br-focus-tag br-focus-tag-${kind}">${esc(tagText)}</span>
            <strong class="br-focus-name">${esc(s.store)}</strong>
          </div>
          <div class="br-focus-nums">
            <span class="br-badge br-badge-${tone(s.diff)}">${sign(s.diff, 0)} 单</span>
            ${profitDiff != null ? `<span class="br-focus-profit br-t-${tone(profitDiff)}">毛利 ${moneyShort(profitDiff, true)}</span>` : ''}
          </div>
        </div>
        <div class="br-chip-row">${chips}</div>
        <div class="br-focus-next">
          <span class="br-focus-next-label">建议</span>
          <span class="br-focus-next-text">${esc(s.story.next)}</span>
          <span class="br-focus-go" aria-hidden="true">→</span>
        </div>
      </button>`;
  }

  function renderPlatformCard(p, isQuick) {
    const a = p.now, b = p.base;
    const pk = platKey(p.platform);
    const hasFunnel = !isQuick && (a.impressions != null || a.visit_conversion != null || a.order_conversion != null);

    // 1. Core results (Orders, Income, Profit)
    const coreItems = [
      { k: 'orders', label: '订单', now: intNum(a.orders), base: intNum(b.orders), diff: p.diff != null ? sign(p.diff, 0) + '单' : '—', t: tone(p.diff) },
      { k: 'income', label: '收入', now: moneyShort(a.income), base: moneyShort(b.income), diff: a.income != null && b.income != null ? moneyShort(a.income - b.income, true) : '—', t: tone(a.income != null && b.income != null ? a.income - b.income : null) }
    ];
    if (a.profit != null || b.profit != null) {
      const pd = a.profit != null && b.profit != null ? a.profit - b.profit : null;
      coreItems.push({
        k: 'profit', label: '毛利', now: moneyShort(a.profit), base: moneyShort(b.profit),
        diff: pd != null ? moneyShort(pd, true) : '—', t: tone(pd)
      });
    }

    const coreHtml = `<div class="br-p-core br-p-core-${coreItems.length}">${coreItems.map(item => `
      <div class="br-p-stat">
        <span class="br-p-stat-label">${item.label}</span>
        <strong>${item.now}</strong>
        <span class="br-p-stat-sub"><b class="br-t-${item.t}">${item.diff}</b> · 上周 ${item.base}</span>
      </div>`).join('')}</div>`;

    // 2. Funnel step strip (with attribution impacts embedded!)
    let funnelHtml = '';
    if (hasFunnel) {
      const steps = [
        {
          name: '曝光',
          now: intNum(a.impressions),
          base: intNum(b.impressions),
          change: a.impressions != null && b.impressions != null ? sign(a.impressions - b.impressions, 0) : '—',
          t: tone(a.impressions != null && b.impressions != null ? a.impressions - b.impressions : null),
          impact: p.impacts ? p.impacts['曝光'] : null
        },
        {
          name: '进店率',
          now: rateVal(a.visit_conversion),
          base: rateVal(b.visit_conversion),
          change: rateDiff(a.visit_conversion, b.visit_conversion) || '—',
          t: tone(a.visit_conversion != null && b.visit_conversion != null ? a.visit_conversion - b.visit_conversion : null),
          impact: p.impacts ? p.impacts['进店率'] : null
        },
        {
          name: '下单率',
          now: rateVal(a.order_conversion),
          base: rateVal(b.order_conversion),
          change: rateDiff(a.order_conversion, b.order_conversion) || '—',
          t: tone(a.order_conversion != null && b.order_conversion != null ? a.order_conversion - b.order_conversion : null),
          impact: p.impacts ? p.impacts['下单率'] : null
        }
      ];

      funnelHtml = `
        <div class="br-funnel">
          <div class="br-subhead">转化环节对比${p.driver ? ` <span class="br-driver-pill">主因：${esc(p.driver)}</span>` : ''}</div>
          <div class="br-funnel-grid">${steps.map(st => {
            const isMain = p.driver === st.name;
            const driverCls = isMain ? `is-driver is-driver-${tone(st.impact != null ? st.impact : p.diff)}` : '';
            const impactHtml = st.impact != null
              ? `<span class="br-impact br-badge-${tone(st.impact)}" title="估算该环节变化对单量的影响">约 ${sign(st.impact, 1)}单</span>`
              : '';
            return `
              <div class="br-fstep ${driverCls}">
                <div class="br-fstep-top"><span>${st.name}</span>${impactHtml}</div>
                <strong class="br-fstep-val">${st.now}</strong>
                <div class="br-fstep-sub"><b class="br-t-${st.t}">${st.change}</b> · 上周 ${st.base}</div>
              </div>`;
          }).join('')}</div>
        </div>`;
    }

    // 3. Compact pills for Customers, Promo/ROI, Reviews/Complaints
    const extraPills = [];
    if (a.new_customer_orders != null || b.new_customer_orders != null) {
      const d = a.new_customer_orders != null && b.new_customer_orders != null ? a.new_customer_orders - b.new_customer_orders : null;
      extraPills.push(`<span class="br-mini-pill">新客 <b>${intNum(a.new_customer_orders)}</b>${d != null ? ` <i class="br-t-${tone(d)}">(${sign(d, 0)})</i>` : ''}</span>`);
    }
    if (a.old_customer_orders != null || b.old_customer_orders != null) {
      const d = a.old_customer_orders != null && b.old_customer_orders != null ? a.old_customer_orders - b.old_customer_orders : null;
      extraPills.push(`<span class="br-mini-pill">老客 <b>${intNum(a.old_customer_orders)}</b>${d != null ? ` <i class="br-t-${tone(d)}">(${sign(d, 0)})</i>` : ''}</span>`);
    }
    if (a.spend != null || a.roi != null) {
      const spendDiff = a.spend != null && b.spend != null ? a.spend - b.spend : null;
      const roiStr = a.roi != null ? ` · ROI ${num(a.roi, 1)}${b.roi != null ? ` (上周 ${num(b.roi, 1)})` : ''}` : '';
      extraPills.push(`<span class="br-mini-pill">推广 <b>${moneyShort(a.spend)}</b>${spendDiff != null ? ` (${moneyShort(spendDiff, true)})` : ''}${roiStr}</span>`);
    }
    if (a.negative) {
      extraPills.push(`<span class="br-mini-pill is-warn">差评 <b>${intNum(a.negative)}条</b>${b.negative != null ? ` (上周 ${intNum(b.negative)})` : ''}</span>`);
    }
    if (a.complaints) {
      const topics = a.topics && a.topics.length ? ` · ${a.topics.join('、')}` : '';
      extraPills.push(`<span class="br-mini-pill is-warn">客诉 <b>${intNum(a.complaints)}次</b>${esc(topics)}</span>`);
    }
    if (a.rating != null && !a.negative && !a.complaints) {
      extraPills.push(`<span class="br-mini-pill">评价均分 <b>${num(a.rating, 2)}</b> (${intNum(a.samples)}条)</span>`);
    }

    const extraHtml = extraPills.length ? `<div class="br-p-extras">${extraPills.join('')}</div>` : '';

    // 4. Collapsible full raw data table (progressive disclosure!)
    const rawRows = Object.entries(data.fields)
      .filter(([k]) => a[k] != null || b[k] != null)
      .map(([k, title]) => {
        const diff = a[k] != null && b[k] != null ? a[k] - b[k] : null;
        let change = '—';
        if (diff != null) {
          change = isRate(k) ? `${sign(diff * 100, 1)}pp` : (isMoney(k) ? moneyShort(diff, true) : sign(diff, 2));
        }
        const t = k === 'spend' ? 'flat' : (k === 'negative' || k === 'complaints' ? tone(diff != null ? -diff : null) : tone(diff));
        return `<tr><td>${esc(titles[k] || title)}</td><td>${fieldVal(k, b[k])}</td><td>${fieldVal(k, a[k])}</td><td class="br-t-${t}">${change}</td></tr>`;
      }).join('');

    const rawToggleHtml = rawRows ? `
      <details class="br-raw-toggle">
        <summary>查看完整明细（${Object.entries(data.fields).filter(([k]) => a[k] != null || b[k] != null).length} 项）</summary>
        <div class="br-raw-wrap">
          <table>
            <thead><tr><th>指标</th><th>上周</th><th>本期</th><th>变化</th></tr></thead>
            <tbody>${rawRows}</tbody>
          </table>
          ${Object.keys(p.impacts || {}).length ? `<div class="br-raw-note">单量影响估算：${Object.entries(p.impacts).map(([k, v]) => `${k === '口径差' ? '未归因差额' : esc(k)} ${sign(v, 1)}单`).join(' · ')}</div>` : ''}
          ${a.samples || b.samples ? `<div class="br-raw-note">评价样本数：上周 ${intNum(b.samples)} 条 · 本期 ${intNum(a.samples)} 条</div>` : ''}
        </div>
      </details>` : '';

    return `
      <article class="br-plat-card br-plat-card-${pk}">
        <div class="br-plat-head">
          <div class="br-plat-title">
            <i class="br-dot br-dot-${pk}"></i>
            <strong>${esc(p.platform)}</strong>
          </div>
          <span class="br-badge br-badge-${tone(p.diff)}">${p.diff == null ? '数据未齐' : `${sign(p.diff, 0)} 单`}</span>
        </div>
        ${coreHtml}
        ${funnelHtml}
        ${extraHtml}
        ${rawToggleHtml}
      </article>`;
  }

  function renderStoreRow(s, report, previous, maxAbsDiff) {
    const isQuick = Boolean(report.stamp);
    const old = previous?.stores.find(x => x.store === s.store);
    const trackKey = 'recap:' + report.day + report.period + s.store;
    let saved = '待跟进';
    try { saved = localStorage.getItem(trackKey) || '待跟进'; } catch {}
    const tm = trackMeta[saved] || trackMeta['待跟进'];

    const profitDiff = getProfitDiff(s);
    const lead = getLeadPart(s);
    const barPct = s.diff != null && maxAbsDiff > 0 ? Math.max(8, Math.round((Math.abs(s.diff) / maxAbsDiff) * 100)) : 0;

    // Concise summary column (scannable, no walls of text!)
    let briefHtml = '';
    if (s.diff == null) {
      briefHtml = `<span class="br-row-muted">${esc(s.story.short)}</span>`;
    } else if (!isQuick && lead && lead.driver) {
      const dirWord = lead.diff > 0 ? '提升' : '下降';
      briefHtml = `<span class="br-row-reason">${platShort(lead.platform)}${esc(lead.driver)}${dirWord}</span>`;
    } else {
      briefHtml = `<span class="br-row-reason">${esc(s.story.next)}</span>`;
    }

    const negTotal = s.parts.reduce((acc, p) => acc + (p.now.negative || 0), 0);
    const compTotal = s.parts.reduce((acc, p) => acc + (p.now.complaints || 0), 0);

    const platMini = s.parts.map(p => {
      if (p.diff == null) return `<span class="br-pmini br-pmini-flat">${platShort(p.platform)} —</span>`;
      return `<span class="br-pmini br-pmini-${platKey(p.platform)}">${platShort(p.platform)} <b class="br-t-${tone(p.diff)}">${sign(p.diff, 0)}</b></span>`;
    }).join('');

    // Trend strip inside expanded detail
    const trendCells = [];
    if (s.yesterday != null) {
      const yd = s.orders != null ? s.orders - s.yesterday : null;
      trendCells.push(`<div><span>前一日</span><strong>${intNum(s.yesterday)} 单</strong>${yd != null ? `<small class="br-t-${tone(yd)}">本期 ${sign(yd, 0)}</small>` : ''}</div>`);
    }
    if (s.median != null) {
      const md = s.orders != null ? s.orders - s.median : null;
      trendCells.push(`<div><span>近4周同日中位</span><strong>${intNum(s.median)} 单</strong>${md != null ? `<small class="br-t-${tone(md)}">本期 ${sign(md, 0)}</small>` : ''}</div>`);
    }
    if (s.week != null) {
      const wd = s.lastWeek != null ? s.week - s.lastWeek : null;
      const sub = wd != null
        ? `<small><b class="br-t-${tone(wd)}">${sign(wd, 0)}</b> · 前7天 ${intNum(s.lastWeek)} 单</small>`
        : '';
      trendCells.push(`<div><span>近7天累计</span><strong>${intNum(s.week)} 单</strong>${sub}</div>`);
    } else if (s.lastWeek != null) {
      trendCells.push(`<div><span>前7天累计</span><strong>${intNum(s.lastWeek)} 单</strong></div>`);
    }

    const showPeriodNote = isQuick && s.story.why && s.story.why.includes('午间');

    return `
      <details class="br-store" data-store-row="${esc(s.store)}" ${openStore === s.store ? 'open' : ''}>
        <summary class="br-store-sum">
          <div class="br-col-store">
            <strong>${esc(s.store)}</strong>
            ${s.action && s.action !== '观察' ? `<span class="br-tag-action">${esc(s.action)}</span>` : ''}
            <span class="br-track-pill ${tm.cls ? 'is-' + tm.cls : ''}" data-track-badge="${esc(trackKey)}" ${tm.text ? '' : 'hidden'}>${esc(tm.text)}</span>
          </div>

          <div class="br-col-orders">
            <div class="br-orders-top">
              <span class="br-orders-now">${s.orders != null ? intNum(s.orders) + ' 单' : '—'}</span>
              <span class="br-badge br-badge-${tone(s.diff)}">${s.diff == null ? '未齐' : sign(s.diff, 0) + ' 单'}</span>
            </div>
            ${barPct ? `<div class="br-bar-track"><span class="br-bar-fill br-bar-${tone(s.diff)}" style="width:${barPct}%"></span></div>` : ''}
          </div>

          <div class="br-col-plats">${platMini}</div>

          <div class="br-col-brief">
            ${briefHtml}
            <div class="br-row-metas">
              ${profitDiff != null ? `<span class="br-meta-tag br-t-${tone(profitDiff)}">毛利 ${moneyShort(profitDiff, true)}</span>` : ''}
              ${compTotal > 0 ? `<span class="br-meta-tag is-warn">客诉 ${compTotal}</span>` : ''}
              ${negTotal > 0 ? `<span class="br-meta-tag is-warn">差评 ${negTotal}</span>` : ''}
            </div>
          </div>

          <span class="br-chevron" aria-hidden="true">▾</span>
        </summary>

        <div class="br-detail">
          <div class="br-action-box">
            <div class="br-action-main">
              <span class="br-action-label">建议</span>
              <p class="br-action-text">${esc(s.story.next)}</p>
              ${old ? `<div class="br-prev-note">上次复盘（${label(previous)}）：当时 ${old.diff == null ? '无对比' : sign(old.diff, 0) + '单'} → 本次 ${s.diff == null ? '无对比' : sign(s.diff, 0) + '单'} · 上次建议「${esc(old.story.next)}」</div>` : ''}
            </div>
            <label class="br-track-control">
              <span>跟进状态</span>
              <select data-track="${esc(trackKey)}">
                ${['待跟进', '已处理', '继续观察', '暂不处理'].map(t => `<option value="${t}" ${saved === t ? 'selected' : ''}>${t}</option>`).join('')}
              </select>
            </label>
          </div>

          ${showPeriodNote ? `<div class="br-period-note"><span>分时段看</span>${esc(s.story.why)}</div>` : ''}

          ${trendCells.length ? `<div class="br-trend-strip">${trendCells.join('')}</div>` : ''}

          <div class="br-plat-grid">${s.parts.map(p => renderPlatformCard(p, isQuick)).join('')}</div>
        </div>
      </details>`;
  }

  function renderLibrary() {
    const days = data.reports.slice(index).filter(x => x.period === '全天').slice(0, 7);
    const history = new Map();
    for (const day of days) {
      for (const s of day.stores.filter(candidate)) {
        const group = history.get(s.store) || [];
        group.push({ s, day });
        history.set(s.store, group);
      }
    }
    const entries = [...history.values()]
      .sort((a, b) => b.length - a.length)
      .map(group => {
        const { s, day } = group[0];
        const profit = s.parts.reduce((sum, p) => sum + p.now.profit - p.base.profit, 0);
        const chips = extractDriverChips(s, false);
        return `
          <button type="button" class="br-lib-card" data-day="${data.reports.indexOf(day)}" data-store="${esc(s.store)}">
            <div class="br-lib-head">
              <div>
                <strong>${esc(s.store)}</strong>
                <span class="br-badge br-badge-up">上榜 ${group.length} 次</span>
              </div>
              <span class="br-lib-date">${label(day)}</span>
            </div>
            <div class="br-lib-nums">
              <span class="br-badge br-badge-up">${sign(s.diff, 0)} 单</span>
              <span class="br-badge br-badge-up">毛利 ${moneyShort(profit, true)}</span>
            </div>
            <div class="br-chip-row">${chips}</div>
            <div class="br-lib-tip">可复制做法：${esc(s.story.next)}</div>
          </button>`;
      });

    return `
      <div class="br-lib-wrap">
        <div class="br-lib-intro">近 ${days.length} 份全天日报中，单量与毛利双增长的门店（点击查看当日复盘）</div>
        <div class="br-lib-grid">${entries.join('') || '<div class="br-empty">近期待复盘周期内暂无双增长案例</div>'}</div>
      </div>`;
  }

  function render() {
    const r = data.reports[index];
    const all = r.stores;
    const isQuick = Boolean(r.stamp);
    const previous = data.reports.slice(index + 1).find(x => x.period === r.period);
    const up = all.filter(x => x.diff != null && x.diff > 0);
    const down = all.filter(x => x.diff != null && x.diff < 0);
    const cases = up.filter(candidate);
    const dailyIndex = data.reports.findIndex((x, i) => i >= index && x.period === '全天');
    const maxAbsDiff = Math.max(1, ...all.map(x => Math.abs(x.diff || 0)));

    const choices = {
      '重点': all.slice(0, 3),
      '下降': down,
      '增长': up,
      '全部': all
    };

    const focusLeft = renderFocusCard('alert', '优先排查', down[0], isQuick);
    const focusRight = renderFocusCard('good', cases.length ? '标杆参考' : '涨幅领先', cases[0] || up[0], isQuick);
    const hasFocus = Boolean(focusLeft || focusRight);

    const providerLabel = r.provider === 'Codex' ? 'AI 分析' : r.provider;
    const listItems = choices[filter] || [];

    host.innerHTML = `
      <header class="br-topbar">
        <div class="br-topbar-left">
          <div class="br-title-row">
            <h2>${label(r)}${isQuick ? ' 快报' : '复盘'}</h2>
            <span class="br-provider-pill">${esc(providerLabel)}</span>
          </div>
          <span class="br-date-pill">对比上周 ${r.base.slice(5)}${r.baseStamp ? ' ' + r.baseStamp : ''}</span>
        </div>
        <div class="br-topbar-right">
          ${isQuick && dailyIndex >= 0 ? `<button type="button" class="br-jump-daily" data-day="${dailyIndex}">看 ${data.reports[dailyIndex].day.slice(5)} 全天数据 →</button>` : ''}
          <select aria-label="选择复盘日期和时段" id="brPeriod">
            ${data.reports.map((x, i) => `<option value="${i}" ${i === index ? 'selected' : ''}>${label(x)}</option>`).join('')}
          </select>
        </div>
      </header>

      ${renderOverview(r, up, down)}

      ${hasFocus ? `
        <section class="br-focus-section" aria-label="今日重点关注">
          <div class="br-section-label">重点门店</div>
          <div class="br-focus-grid">${focusLeft}${focusRight}</div>
        </section>` : ''}

      <section class="br-card br-list-card" aria-label="门店复盘列表">
        <div class="br-toolbar">
          <div class="br-tabs" role="tablist">
            ${Object.entries(choices).map(([k, v]) => `
              <button type="button" data-filter="${k}" aria-pressed="${filter === k}">
                ${k} <span class="br-tab-count">${v.length}</span>
              </button>`).join('')}
            <button type="button" data-filter="案例库" aria-pressed="${filter === '案例库'}">✦ 案例库</button>
          </div>
          ${filter !== '案例库' ? `<span class="br-toolbar-hint">点店名看详情</span>` : ''}
        </div>

        ${filter === '案例库'
          ? renderLibrary()
          : `<div class="br-store-list">${listItems.map(s => renderStoreRow(s, r, previous, maxAbsDiff)).join('') || '<div class="br-empty">当前筛选下暂无门店</div>'}</div>`}
      </section>

      <details class="br-foot"><summary>这些数据怎么算？</summary>
        <span>只比较美团和淘宝闪购。两周都有记录的门店才算涨跌。</span>
        <span>${isQuick
          ? '快报取整点后 5 分钟内的数据。更多指标见全天复盘。'
          : '推广费和毛利用晚间统计，评价和投诉只算已收集和分析的部分。'}</span>
      </details>`;

    if (!document.querySelector('[data-recap-mode="ai"].active')) {
      host.hidden = false;
    }
  }

  host.addEventListener('change', e => {
    if (e.target.id === 'brPeriod') {
      index = Number(e.target.value);
      filter = '重点';
      openStore = '';
      render();
      return;
    }
    if (e.target.dataset.track) {
      const k = e.target.dataset.track;
      const val = e.target.value;
      try { localStorage.setItem(k, val); } catch { e.target.value = '待跟进'; }
      const badge = host.querySelector(`[data-track-badge="${CSS.escape(k)}"]`);
      if (badge) {
        const tm = trackMeta[val] || trackMeta['待跟进'];
        badge.textContent = tm.text;
        badge.className = 'br-track-pill' + (tm.cls ? ' is-' + tm.cls : '');
        badge.hidden = !tm.text;
      }
    }
  });

  host.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    const targetStore = b.dataset.store || '';
    const targetDay = b.dataset.day;
    const targetFilter = b.dataset.filter;

    if (targetDay != null) {
      index = Number(targetDay);
    }

    if (targetStore) {
      openStore = targetStore;
      const r = data.reports[index];
      const inTop = r.stores.slice(0, 3).some(x => x.store === targetStore);
      if (targetFilter) {
        filter = targetFilter;
      } else if (filter === '案例库' || (filter === '重点' && !inTop) || filter === '下降' || filter === '增长') {
        filter = '全部';
      }
      render();
      const row = host.querySelector(`details.br-store[open]`);
      row?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }

    if (targetFilter) {
      filter = targetFilter;
      openStore = '';
      render();
      return;
    }

    if (targetDay != null) {
      filter = '重点';
      openStore = '';
      render();
      host.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  });

  async function loadPage() {
    if (location.hash !== '#business-recap') return;
    try {
      const res = await fetch('./business-recap.json', { cache: 'no-store' });
      if (!res.ok) throw new Error();
      const current = data?.reports[index];
      data = await res.json();
      const found = data.reports.findIndex(x => x.day === current?.day && x.period === current?.period);
      index = found >= 0 ? found : 0;
      render();
    } catch {
      host.innerHTML = '<div class="br-card br-empty">经营复盘暂不可用，请稍后刷新。</div>';
    }
  }

  window.addEventListener('hashchange', loadPage);
  loadPage();
})();
