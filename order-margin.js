(() => {
  const panels = [...document.querySelectorAll("[data-order-margin], [data-dish-sales]")];
  const currency = new Intl.NumberFormat("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const count = new Intl.NumberFormat("zh-CN");
  const clock = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  const platforms = ["美团", "淘宝闪购"];
  let days = [];
  let request;

  const money = value => value == null ? "—" : currency.format(Number(value));
  const percent = value => value == null ? "—" : `${(value * 100).toFixed(2)}%`;
  const time = value => value ? clock.format(new Date(value)) : "—";
  const combined = rows => {
    if (rows.length !== 2 || rows.some(row => row.status !== "ok")) return null;
    const profit = rows.reduce((sum, row) => sum + Math.round(Number(row.profit) * 100), 0);
    const income = rows.reduce((sum, row) => sum + Math.round(Number(row.income) * 100), 0);
    return {profit: profit / 100, income: income / 100, margin: income === 0 ? null : profit / income};
  };

  function marginTone(row) {
    if (!row || (row.status && row.status !== "ok")) return "muted";
    const m = Number(row.margin);
    if (!Number.isFinite(m)) return "muted";
    if (m < 0.45) return "bad";
    if (m < 0.55) return "warn";
    return "good";
  }

  function cell(row, value, detail, tone = "") {
    const element = document.createElement("td");
    if (tone) {
      const badge = document.createElement("span");
      badge.className = `margin-pill tone-${tone}`;
      badge.textContent = value;
      element.append(badge);
    } else {
      element.textContent = value;
    }
    if (detail) {
      const caption = document.createElement("small");
      caption.textContent = detail;
      element.append(caption);
    }
    row.append(element);
  }

  function metricText(row) {
    if (row?.status === "missing_cost") return "待补成本";
    if (!row || (row.status && row.status !== "ok")) return "待采集";
    return `${money(row.profit)} ／ ${percent(row.margin)}`;
  }

  const rowsForGroup = (day, group) => (day?.rows || []).filter(row =>
    group === "direct" ? row.group === "direct" : row.group !== "direct");

  function storeRows(panel, day, group) {
    const rows = rowsForGroup(day, group);
    const names = [...new Set(rows.map(row => row.store))];
    const tabs = panel.querySelector(".store-tabs");
    if (!names.includes(panel.dataset.store)) panel.dataset.store = "";
    const options = ["", ...names];
    if (tabs.children.length !== options.length || options.some((name,i) => tabs.children[i].value !== name)) {
      tabs.replaceChildren(...options.map(name => {
        const button = document.createElement("button");
        button.type = "button";
        button.value = name;
        button.textContent = name || "全部门店";
        button.onclick = () => {
          panel.dataset.store = name;
          update(panel);
        };
        return button;
      }));
    }
    for (const button of tabs.children) button.setAttribute("aria-pressed", String(button.value === panel.dataset.store));
    return rows.filter(row => !panel.dataset.store || row.store === panel.dataset.store);
  }

  function showMargin(panel, day) {
    const body = panel.querySelector("tbody");
    const status = panel.querySelector(".margin-status");
    body.replaceChildren();
    const rows = storeRows(panel, day, panel.dataset.orderMargin);
    const valid = rows.filter(row => row.status === "ok");
    const complete = rows.length && valid.length === rows.length;
    const ticks = rows.flatMap(row => row.captured_at ? [row.captured_at] : []).sort();
    const total = key => valid.reduce((sum, row) => sum + Math.round(Number(row[key]) * 100), 0) / 100;
    const values = {
      orders: complete ? count.format(valid.reduce((sum, row) => sum + row.order_count, 0)) : "—",
      income: complete ? money(total("income")) : "—",
      profit: complete ? money(total("profit")) : "—",
      rate: complete && total("income") ? percent(total("profit") / total("income")) : "—",
    };
    for (const [key, value] of Object.entries(values)) panel.querySelector(`[data-margin-total="${key}"]`).textContent = value;
    if (!day) {
      status.textContent = "等待首次毛利分析。每天 21:30 起，在 ROI 复盘结束后采集。";
      return;
    }
    const captured = ticks.length ? ` · 快照 ${time(ticks[0])}–${time(ticks.at(-1))}` : "";
    const waste = complete ? ` · 已知出餐退款餐损 ${money(total("known_waste"))} 元` : "";
    status.textContent = `${day.date} · 已核算 ${valid.length}/${rows.length} 个门店平台${captured}${waste} · ${day.cost_template}`;
    for (const store of new Set(rows.map(row => row.store))) {
      const parts = platforms.map(platform => rows.find(row => row.store === store && row.platform === platform));
      const all = combined(parts.filter(Boolean));
      const tr = document.createElement("tr");
      const anyMissing = parts.some(r => !r || (r.status && r.status !== "ok"));
      if (anyMissing || (all && all.margin !== null && all.margin < 0.45)) tr.className = "row-highlight-drop";
      cell(tr, store);
      for (const row of parts) {
        const details = row?.captured_at ? `${row.order_count ?? "—"} 单 · ${time(row.captured_at)}` : "";
        cell(tr, metricText(row), details, marginTone(row));
      }
      cell(tr, all ? metricText(all) : "—", all ? `预计收入 ${money(all.income)} 元` : "", all ? marginTone({ status: "ok", margin: all.margin }) : "muted");
      body.append(tr);
    }
  }

  function fillSelect(select, values, allLabel) {
    const selected = select.value;
    select.replaceChildren(new Option(allLabel, ""), ...values.map(value => new Option(value, value)));
    if (values.includes(selected)) select.value = selected;
    select.disabled = !values.length;
  }

  function showDishes(panel, day) {
    const status = panel.querySelector(".margin-status");
    const body = panel.querySelector("tbody");
    const dishSelect = panel.querySelector("[data-dish-name]");
    body.replaceChildren();

    const coverage = storeRows(panel, day, panel.dataset.dishSales);
    const selectedStores = [...new Set(coverage.map(row => row.store))];
    const dishNames = selectedStores.flatMap(store => (day?.dishes?.[store] || []).map(row => row.dish));
    fillSelect(dishSelect, [...new Set(dishNames)].sort((a, b) => a.localeCompare(b, "zh-CN")), "全部菜品");
    if (!day?.dishes) {
      status.textContent = day ? `${day.date} 暂无菜品统计。` : "等待首次菜品分析。";
      return;
    }

    const collected = coverage.filter(row => row.captured_at).length;
    status.textContent = `${day.date} · 已采集 ${collected}/${coverage.length} 个门店平台`
      + (collected < coverage.length ? " · 缺采集的平台暂未计入" : "");

    for (const store of selectedStores) {
      const parts = coverage.filter(row => row.store === store && row.captured_at);
      const allDishes = day.dishes[store] || [];
      const quantity = allDishes.reduce((sum, dish) => sum + Number(dish.quantity), 0);
      const storeRows = allDishes.filter(row => !dishSelect.value || row.dish === dishSelect.value)
        .sort((a, b) => b.quantity - a.quantity || a.dish.localeCompare(b.dish, "zh-CN"));
      const source = parts.map(row => row.platform).join("、");
      for (const row of storeRows) {
        const tr = document.createElement("tr");
        const mTone = row.status && row.status !== "ok" ? "muted" : row.margin == null ? "muted" : row.margin < 0.45 ? "bad" : row.margin < 0.55 ? "warn" : "good";
        if (mTone === "bad") tr.className = "row-highlight-drop";
        cell(tr, store, parts.length < platforms.length ? `仅 ${source}` : "");
        cell(tr, row.dish);
        cell(tr, count.format(row.quantity));
        const share = quantity > 0 ? row.quantity / quantity : null;
        const td = tr.insertCell();
        const label = document.createElement("span");
        label.className = "dish-share";
        label.textContent = percent(share);
        if (share !== null) {
          const bar = document.createElement("i");
          bar.style.setProperty("--share", percent(share));
          label.prepend(bar);
        }
        td.append(label);
        cell(tr, percent(row.margin), {missing_cost: "待补成本", missing_income: "收入无法核算"}[row.status], mTone);
        body.append(tr);
      }
      if (!storeRows.length) {
        const tr = document.createElement("tr");
        cell(tr, store, parts.length && parts.length < platforms.length ? `仅 ${source}` : "");
        cell(tr, parts.length ? "已采集平台无销售记录" : "待采集");
        cell(tr, "—");
        cell(tr, "—");
        cell(tr, "—");
        body.append(tr);
      }
    }
  }

  function mountDishes(panel) {
    panel.innerHTML = `
      <div class="module-body">
        <div class="roi-controls">
          <label>数据日期 <select data-analysis-date disabled></select></label>
          <label>菜品 <select data-dish-name disabled></select></label>
          <button type="button" class="confirm-button">刷新数据</button>
        </div>
        <div class="store-tabs" role="group" aria-label="筛选门店"></div>
        <p class="margin-status" role="status">正在读取菜品数据。</p>
        <div class="roi-table-wrap">
          <table class="roi-table" aria-label="门店双平台主餐销量和毛利率">
            <thead><tr><th scope="col">门店</th><th scope="col">主餐</th><th scope="col">销量（份）</th><th scope="col">销量占比</th><th scope="col">平均毛利率</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
        <p class="roi-note">销量占比按所选日期本店已采集的全部主餐份数计算，筛选菜品不改变分母。合并美团和淘宝闪购，按实际选择的主餐计份数，取消及退款订单剔除。预计收入按商品行金额分摊，套餐收入和成本归到所选主餐，多主餐按份数分摊。平均毛利率为总毛利除以总归属收入，按快照时点累计。</p>
      </div>`;
    for (const select of panel.querySelectorAll("select")) {
      select.addEventListener("change", () => update(panel));
    }
    panel.querySelector(".confirm-button").addEventListener("click", () => load(panel));
  }

  function update(panel, selected = panel.querySelector("[data-analysis-date]").value) {
    const select = panel.querySelector("[data-analysis-date]");
    select.replaceChildren(...days.map(day => new Option(day.date, day.date)));
    if (days.some(day => day.date === selected)) select.value = selected;
    select.disabled = !days.length;
    const show = panel.dataset.dishSales ? showDishes : showMargin;
    show(panel, days.find(day => day.date === select.value));
  }

  function load(panel) {
    const button = panel.querySelector(".confirm-button");
    button.disabled = true;
    if (!request) {
      request = fetch(new URL("./outputs/order_margin/history.json", document.baseURI), {cache: "no-store"})
        .then(async response => {
          if (response.status === 404) return [];
          if (!response.ok) throw new Error("读取失败");
          const payload = await response.json();
          if (!Array.isArray(payload.days)) throw new Error("数据格式异常");
          return payload.days.sort((a, b) => b.date.localeCompare(a.date));
        })
        .finally(() => { request = null; });
    }
    const selected = panel.querySelector("[data-analysis-date]").value;
    const wasLatest = selected === days[0]?.date;
    request.then(payload => {
      days = payload;
      update(panel, wasLatest ? "" : selected);
    }).catch(() => {
      panel.querySelector(".margin-status").textContent = "数据读取失败，请刷新重试。";
    }).finally(() => { button.disabled = false; });
  }

  for (const panel of panels) {
    if (panel.dataset.dishSales) {
      mountDishes(panel);
      continue;
    }
    panel.innerHTML = `
      <div class="module-body">
        <div class="roi-controls"><label>数据日期 <select data-analysis-date disabled></select></label><button type="button" class="confirm-button">刷新数据</button></div>
        <div class="store-tabs" role="group" aria-label="筛选门店"></div>
        <p class="margin-status" role="status">正在读取毛利数据。</p>
        <div class="roi-summary">
          <div><span>计入订单</span><strong data-margin-total="orders">—</strong></div>
          <div><span>预计收入（元）</span><strong data-margin-total="income">—</strong></div>
          <div><span>订单毛利（元）</span><strong data-margin-total="profit">—</strong></div>
          <div><span>订单毛利率</span><strong data-margin-total="rate">—</strong></div>
        </div>
        <div class="roi-table-wrap">
          <table class="roi-table" aria-label="门店双平台毛利">
            <thead><tr><th scope="col">门店</th><th scope="col" class="th-mt">美团</th><th scope="col" class="th-el">淘宝闪购</th><th scope="col">双平台合计</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
        <p class="roi-note">表内为毛利额（元）／毛利率。毛利按平台预计收入减商品成本，套餐按实际选品拆算。无赔付取消退款单剔除，已知餐损单列。数据按采集时点累计。</p>
      </div>`;
    panel.querySelector("select").addEventListener("change", () => update(panel));
    panel.querySelector(".confirm-button").addEventListener("click", () => load(panel));
  }

  function refreshVisible() {
    const panel = panels.find(item => `#${item.closest("section").id}` === location.hash);
    if (panel) load(panel);
  }
  window.addEventListener("hashchange", refreshVisible);
  refreshVisible();
  setInterval(refreshVisible, 60000);
})();
