const state = {
  inventory: [],
  cardOrder: [], rowStarts: new Set(), revision: 0, dirty: false,
  reordering: false,
  draggedSku: null,
  movingSku: null,
  deliveryMonth: "",
  inboundTemplate: null,
};

const els = {
  form: document.querySelector("#uploadForm"),
  file: document.querySelector("#fileInput"),
  fileName: document.querySelector("#fileName"),
  message: document.querySelector("#uploadMessage"),
  grid: document.querySelector("#inventoryGrid"),
  reorder: document.querySelector("#reorderButton"),
  resetOrder: document.querySelector("#resetOrderButton"),
  orderMessage: document.querySelector("#orderMessage"),
  productCount: document.querySelector("#productCount"),
  warningCount: document.querySelector("#warningCount"),
  search: document.querySelector("#searchInput"),
  filter: document.querySelector("#statusFilter"),
  imports: document.querySelector("#importsList"),
  movements: document.querySelector("#movementsList"),
  storeDeliveries: document.querySelector("#storeDeliveryGrid"),
  deliveryMonth: document.querySelector("#deliveryMonthSelect"),
  refresh: document.querySelector("#refreshButton"),
  feishuSync: document.querySelector("#feishuSyncButton"),
  feishuSyncMessage: document.querySelector("#feishuSyncMessage"),
  templateDownloadLink: document.querySelector("#templateDownloadLink"),
  templateStatusText: document.querySelector("#templateStatusText"),
};

els.file.addEventListener("change", () => {
  els.fileName.textContent = els.file.files[0]?.name || "选择 Excel 文件";
});

els.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = new FormData(els.form);
  setMessage("正在导入...");
  try {
    const response = await fetch("/api/import", { method: "POST", body: data });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "导入失败");
    const text = payload.status === "duplicate" ? payload.message : `导入成功：${payload.line_count} 行`;
    setMessage(text, "ok");
    els.form.reset();
    els.fileName.textContent = "选择 Excel 文件";
    await loadAll();
  } catch (error) {
    setMessage(error.message, "error");
  }
});

function applyLayout(layout) {
  state.cardOrder = layout.order;
  state.rowStarts = new Set(layout.rowStarts);
  state.revision = layout.revision;
  state.dirty = false;
}

function editLayout(editing, message) {
  state.movingSku = null;
  state.reordering = editing;
  els.reorder.textContent = editing ? "完成布局" : "调整布局";
  els.reorder.setAttribute("aria-pressed", String(editing));
  els.orderMessage.textContent = message;
  renderInventory();
}

els.reorder.addEventListener("click", () => {
  if (!state.revision) return;
  if (!state.reordering) editLayout(true, "拖动或点「移动」调整，点「完成布局」同步到所有设备。");
  else if (state.dirty) saveInventoryOrder(false);
  else editLayout(false, "");
});

els.resetOrder.addEventListener("click", () => {
  if (state.revision && confirm("所有设备将恢复为 12 月 15 日确认的商品顺序，确定恢复？")) {
    saveInventoryOrder(true);
  }
});

function orderedInventory() {
  const bySku = new Map(state.inventory.map((item) => [item.sku, item]));
  const saved = state.cardOrder.filter((sku) => bySku.has(sku));
  const seen = new Set(saved);
  return [...saved.map((sku) => bySku.get(sku)), ...state.inventory.filter((item) => !seen.has(item.sku))];
}

async function saveInventoryOrder(reset) {
  els.reorder.disabled = els.resetOrder.disabled = els.refresh.disabled = true;
  els.grid.inert = true;
  els.orderMessage.textContent = "正在同步…";
  try {
    const response = await fetch("/api/inventory/layout", {
      method: "PATCH", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({revision: state.revision, reset,
        order: orderedInventory().map(item => item.sku), rowStarts: [...state.rowStarts]}),
    });
    const data = await response.json();
    if (!response.ok) {
      els.orderMessage.textContent = data.detail || "同步失败，请刷新后重试";
      return;
    }
    applyLayout(data);
    editLayout(false, "布局已同步到云端");
  } catch {
    els.orderMessage.textContent = "未确认同步结果，请刷新核对";
  } finally {
    els.grid.inert = false;
    els.reorder.disabled = els.resetOrder.disabled = els.refresh.disabled = false;
  }
}

function moveInventoryCard(sku, targetSku, after = false) {
  if (!state.reordering || sku === targetSku) return;
  // Manual breaks separate groups. Only the browser decides where a full group wraps.
  const groups = [];
  for (const item of orderedInventory()) {
    if (!groups.length || state.rowStarts.has(item.sku)) groups.push([]);
    groups[groups.length - 1].push(item.sku);
  }
  const source = groups.find(group => group.includes(sku));
  const target = groups.find(group => group.includes(targetSku));
  if (!source || !target) return;
  source.splice(source.indexOf(sku), 1);
  target.splice(target.indexOf(targetSku) + (after ? 1 : 0), 0, sku);
  state.cardOrder = groups.flat();
  state.rowStarts = new Set(groups.filter(group => group.length).slice(1).map(group => group[0]));
  state.movingSku = null;
  state.dirty = true;
  renderInventory();
}

els.grid.addEventListener("click", (event) => {
  const move = event.target.closest("[data-place]");
  if (state.reordering && move) {
    const sku = move.closest(".sku-card").dataset.sku;
    if (state.movingSku && state.movingSku !== sku) {
      moveInventoryCard(state.movingSku, sku, true);
    } else {
      state.movingSku = state.movingSku ? null : sku;
      renderInventory();
    }
    return;
  }
  const split = event.target.closest("[data-row-break]");
  if (state.reordering && split) {
    const sku = split.closest(".sku-card").dataset.sku;
    if (state.rowStarts.has(sku)) state.rowStarts.delete(sku);
    else state.rowStarts.add(sku);
    state.cardOrder = orderedInventory().map(item => item.sku);
    state.dirty = true;
    renderInventory();
    [...els.grid.querySelectorAll(".sku-card")].find(card => card.dataset.sku === sku)
      ?.querySelector("[data-row-break]")?.focus({preventScroll:true});
    return;
  }
  const button = event.target.closest("[data-order-move]");
  if (!button || !state.reordering) return;
  const cards = [...els.grid.querySelectorAll(".sku-card")];
  const card = button.closest(".sku-card");
  const direction = Number(button.dataset.orderMove);
  const target = cards[cards.indexOf(card) + direction];
  if (target) {
    // At a break, step across it before passing the adjacent item.
    const crossesBreak = (direction > 0 ? target : card).classList.contains("starts-row");
    moveInventoryCard(card.dataset.sku, target.dataset.sku, crossesBreak ? direction < 0 : direction > 0);
    const moved = [...els.grid.querySelectorAll(".sku-card")].find((item) => item.dataset.sku === card.dataset.sku);
    const focus = moved?.querySelector(`[data-order-move="${direction}"]:not(:disabled)`) || moved?.querySelector("[data-order-move]:not(:disabled)");
    focus?.focus();
  }
});

els.grid.addEventListener("dragstart", (event) => {
  const handle = event.target.closest(".order-drag-handle");
  if (!state.reordering || !handle) { event.preventDefault(); return; }
  state.draggedSku = handle.closest(".sku-card").dataset.sku;
  event.dataTransfer.setData("text/plain", state.draggedSku);
  event.dataTransfer.effectAllowed = "move";
});

function clearDropTargets() {
  els.grid.querySelectorAll("[data-drop-side]").forEach(card => delete card.dataset.dropSide);
}

function dropPosition(event) {
  const card = event.target.closest(".sku-card");
  if (card) {
    const rect = card.getBoundingClientRect();
    return {card, after: event.clientX >= rect.left + rect.width / 2};
  }
  // The unused columns after a short row belong to the grid itself.
  let last;
  for (const item of els.grid.querySelectorAll(".sku-card")) {
    const rect = item.getBoundingClientRect();
    if (event.clientY >= rect.top && event.clientY < rect.bottom && event.clientX >= rect.right) last = item;
  }
  return last && {card: last, after: true};
}

els.grid.addEventListener("dragover", (event) => {
  if (!state.reordering || !state.draggedSku) return;
  clearDropTargets();
  const position = dropPosition(event);
  if (!position || position.card.dataset.sku === state.draggedSku) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
  position.card.dataset.dropSide = position.after ? "after" : "before";
});
els.grid.addEventListener("drop", (event) => {
  if (!state.reordering || !state.draggedSku) return;
  event.preventDefault();
  const position = dropPosition(event);
  const from = state.draggedSku;
  state.draggedSku = null;
  clearDropTargets();
  if (position) moveInventoryCard(from, position.card.dataset.sku, position.after);
});
els.grid.addEventListener("dragend", () => { state.draggedSku = null; clearDropTargets(); });

els.search.addEventListener("input", renderInventory);
els.filter.addEventListener("change", renderInventory);
els.deliveryMonth.addEventListener("change", async () => {
  state.deliveryMonth = els.deliveryMonth.value;
  const storeDeliveries = await fetchJson(`/api/store-deliveries?month=${encodeURIComponent(state.deliveryMonth)}`);
  renderStoreDeliveries(storeDeliveries);
});
els.refresh.addEventListener("click", () => {
  if (state.dirty && !confirm("放弃未同步的调整，重新读取云端布局？")) return;
  if (state.reordering) editLayout(false, "");
  loadAll().catch(() => { els.orderMessage.textContent = "刷新失败，请重试"; });
});
els.feishuSync.addEventListener("click", syncToFeishu);

async function syncToFeishu() {
  els.feishuSync.disabled = true;
  setSyncMessage("正在同步当前库存到飞书…");
  try {
    const response = await fetch("/api/feishu/inventory-sync", { method: "POST" });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "飞书同步失败");
    const target = [payload.spreadsheet_title, payload.sheet_title].filter(Boolean).join(" / ") || payload.sheet_id || "目标飞书表";
    setSyncMessage(`同步成功：${target} 已写入 ${payload.row_count} 项库存，读回校验 ${payload.verified_row_count} 行（${payload.synced_at}）`, "ok");
  } catch (error) {
    setSyncMessage(error.message, "error");
  } finally {
    els.feishuSync.disabled = false;
  }
}

function setSyncMessage(text, type = "") {
  els.feishuSyncMessage.textContent = text;
  els.feishuSyncMessage.className = `message sync-message ${type}`;
}

async function loadAll() {
  const [summary, imports, movements, storeDeliveries, templateStatus] = await Promise.all([
    fetchJson("/api/summary"),
    fetchJson("/api/imports"),
    fetchJson("/api/movements"),
    fetchJson(state.deliveryMonth ? `/api/store-deliveries?month=${encodeURIComponent(state.deliveryMonth)}` : "/api/store-deliveries"),
    fetchJson("/api/inbound-template/status"),
  ]);
  if (!state.reordering && summary.layout.revision >= state.revision) applyLayout(summary.layout);
  state.inventory = summary.items;
  state.inboundTemplate = templateStatus;
  els.productCount.textContent = summary.stats.product_count;
  document.querySelector("#dueCount").textContent = summary.stats.due_count ?? "—";
  els.warningCount.textContent = summary.stats.warning_count;
  renderInventory();
  renderImports(imports.items);
  renderMovements(movements.items);
  renderStoreDeliveries(storeDeliveries);
  renderTemplateStatus();
}

async function fetchJson(url) {
  const response = await fetch(url, {cache: "no-store"});
  if (!response.ok) throw new Error("数据读取失败");
  return response.json();
}

function stockAppearance(item) {
  const sku = String(item.sku || "");
  const name = String(item.name || "").replace(/^熊小小牛排饭-/, "");
  const zone = sku.startsWith("LDXXX") || /冷冻|[（(]冻[）)]/.test(name) ? "frozen"
    : sku.startsWith("CWXXX") ? "ambient" : "other";
  const icon = [
    [/牛油果/, "🥑"], [/菌|菇/, "🍄"], [/虾/, "🦐"], [/三文鱼/, "🐟"],
    [/鸡|手枪腿/, "🍗"], [/牛肉|牛排|板腱/, "🥩"], [/米|燕麦/, "🌾"],
    [/椒/, "🌶️"], [/汁|油|酱/, "🥣"],
  ].find(([pattern]) => pattern.test(name))?.[1] || "📦";
  return { zone, icon };
}

const forecastDialog = document.querySelector("#forecastDialog");
const leadForm = document.querySelector("#leadForm");
const leadInput = document.querySelector("#leadDays");

function forecastButton(item) {
  const f = item.forecast;
  if (!f) return "";
  const n = f.safe_days;
  const tone = !f.enabled || n == null ? "quiet" : n <= 3 ? "urgent" : n <= 7 || f.due ? "soon" : n <= 14 ? "watch" : "plenty";
  const text = n == null ? "近期无配送" : `安全可用 ${n} 天`;
  const tip = [
    !f.enabled ? "天数提醒已关闭" : f.due ? "已到备货日" : "配送预测",
    `近 7 天 ${formatNumber(f.week)} · 近 30 天 ${formatNumber(f.month)} ${item.unit}`,
    `日均 ${formatNumber(f.daily)} ${item.unit} · 需求上浮 20%`,
    `预计用完 ${f.runout || "—"} · 建议下单 ${f.reorder || "—"}`,
    "点击查看详情和设置备货周期",
  ].join("\n");
  return `<button type="button" class="coverage ${tone}" title="${escapeHtml(tip)}" aria-haspopup="dialog">
    <span>${text}</span><b>${!f.enabled ? "免提醒" : f.due ? "备货" : ""} ›</b>
  </button>`;
}

els.grid.addEventListener("click", event => {
  const button = event.target.closest(".coverage");
  if (!button) return;
  const item = state.inventory.find(x => x.sku === button.closest(".sku-card").dataset.sku);
  const f = item.forecast;
  const unit = escapeHtml(item.unit || "");
  const level = f.safe_days == null ? "暂无预测" : f.safe_days <= 3 ? "尽快补货" :
    f.safe_days <= 7 ? "建议补货" : f.safe_days <= 14 ? "留意库存" : "库存充足";
  const note = !f.enabled ? "预警值为 -1，天数提醒已关闭" : f.due ? "已到备货日，建议今天下单" : level;
  document.querySelector("#forecastName").textContent = item.name.replace(/^熊小小牛排饭-/, "");
  document.querySelector("#forecastDetails").innerHTML = `
    <div class="cover-summary"><strong>${f.safe_days == null ? "近 30 天无配送" : "安全可用 " + f.safe_days + " 天"}</strong>
      <span>${note}</span></div>
    <dl>
      <dt>近 7 天配送</dt><dd>${formatNumber(f.week)} ${unit}</dd>
      <dt>近 30 天配送</dt><dd>${formatNumber(f.month)} ${unit}</dd>
      <dt>加权日均消耗</dt><dd>${formatNumber(f.daily)} ${unit}</dd>
      <dt>含余量日均需求</dt><dd>${formatNumber(f.daily * 1.2)} ${unit}</dd>
      <dt>预计用完</dt><dd>${f.runout || "—"}</dd>
      <dt>建议下单</dt><dd>${f.reorder || "—"}</dd>
    </dl>
    <p>截至 ${f.through}，按近 7 天和 30 天日均配送量的 40% 和 60% 加权。预计用完按日均消耗计算，安全天数按需求上浮 20% 后向下取整。</p>
    ${f.excluded ? `<p class="excluded">近 30 天另有 ${formatNumber(f.excluded)} ${unit}出库未识别门店，未计入预测。</p>` : ""}`;
  leadForm.dataset.sku = item.sku;
  leadInput.value = f.lead_days;
  leadForm.querySelector("[role=status]").textContent = "";
  forecastDialog.showModal();
});

forecastDialog.querySelector(".close-forecast").onclick = () => forecastDialog.close();
leadForm.addEventListener("submit", async event => {
  event.preventDefault();
  const save = leadForm.querySelector("button");
  const message = leadForm.querySelector("[role=status]");
  save.disabled = true;
  try {
    const response = await fetch(`/api/products/${encodeURIComponent(leadForm.dataset.sku)}/lead-days`, {
      method: "PATCH", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({lead_days: leadInput.valueAsNumber}),
    });
    if (!response.ok || (await response.json()).status !== "success") throw new Error();
  } catch {
    message.textContent = "保存失败，请重试";
    return;
  } finally {
    save.disabled = false;
  }
  try {
    await loadAll();
    forecastDialog.close();
  } catch {
    message.textContent = "已保存，请刷新看板";
  }
});

function renderInventory() {
  const term = els.search.value.trim().toLowerCase();
  const filter = els.filter.value;
  const rows = orderedInventory().filter((item) => {
    const matchText = `${item.name} ${item.sku}`.toLowerCase().includes(term);
    const balance = Number(item.balance);
    const threshold = Number(item.warning_threshold);
    if (!matchText) return false;
    if (filter === "due") return item.forecast?.due;
    if (filter === "warning") return balance <= threshold;
    if (filter === "negative") return balance < 0;
    return true;
  });

  els.grid.innerHTML = rows
    .map((item, index) => {
      const balance = Number(item.balance);
      const threshold = Number(item.warning_threshold);
      const status = balance > threshold ? "ok" : balance < 0 ? "danger" : "warn";
      const startsRow = state.rowStarts.has(item.sku);
      const {zone, icon} = stockAppearance(item);
      const label = status === "danger" ? "负库存" : "需补货";
      return `
        <article class="sku-card zone-${zone} ${status}${startsRow ? " starts-row" : ""}" data-sku="${escapeHtml(item.sku)}">
          ${state.reordering ? `<div class="card-order-controls">
            <span class="order-drag-handle" draggable="true" title="拖动调整顺序">⠿ 拖动</span>
            <button type="button" data-order-move="-1" aria-label="${shortName(item.name)}前移" ${index === 0 ? "disabled" : ""}>前移</button>
            <button type="button" data-order-move="1" aria-label="${shortName(item.name)}后移" ${index === rows.length - 1 ? "disabled" : ""}>后移</button>
            <button type="button" data-place aria-pressed="${state.movingSku === item.sku}">${!state.movingSku ? "移动" : state.movingSku === item.sku ? "取消移动" : "放在后面"}</button>
            <button type="button" data-row-break aria-pressed="${startsRow}" ${index === 0 && !startsRow ? "disabled" : ""}>${startsRow ? "取消换行" : "另起一行"}</button>
          </div>` : ""}
          <div class="sku-top">
            <span class="sku-code">${escapeHtml(item.sku)}</span>
            ${status === "ok" ? "" : `<span class="status-dot">${label}</span>`}
          </div>
          <h3 title="${escapeHtml(item.name)}"><span class="sku-icon" aria-hidden="true">${icon}</span>${shortName(item.name)}</h3>
          <div class="sku-balance">
            <strong>${formatNumber(balance)}</strong>
            <span>${escapeHtml(item.unit || "")}</span>
          </div>
          ${forecastButton(item)}
          <div class="sku-meta">
            <span>${escapeHtml(item.spec || "无规格")}</span>
            <label>预警 <input class="warning-input" type="number" required min="-1" step="1" title="库存小于或等于预警值时提醒。设为 -1 时，库存为 0 不提醒。" value="${formatNumber(threshold)}" data-sku="${escapeHtml(item.sku)}" /></label>
          </div>
          <small class="threshold-result" role="status"></small>
        </article>
      `;
    })
    .join("");

  els.grid.querySelectorAll(".warning-input").forEach((input) => {
    input.addEventListener("change", async () => {
      const result = input.closest(".sku-card").querySelector(".threshold-result");
      const original = input.defaultValue;
      if (!input.validity.valid) {
        input.value = original;
        result.textContent = "请输入 -1 或非负整数";
        return;
      }
      const threshold = input.valueAsNumber;
      input.disabled = true;
      try {
        const response = await fetch(`/api/products/${encodeURIComponent(input.dataset.sku)}/warning`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ warning_threshold: threshold }),
        });
        const payload = await response.json();
        if (!response.ok || payload.status !== "success") throw new Error("save");
      } catch {
        input.value = original;
        input.disabled = false;
        result.textContent = "预警值保存失败，请重试";
        return;
      }
      try {
        await loadAll();
      } catch {
        input.disabled = false;
        input.defaultValue = input.value;
        result.textContent = "已保存，请刷新核对库存";
      }
    });
  });
}

function renderImports(items) {
  els.imports.innerHTML = items.length
    ? items.map((item) => `
      <div class="list-item">
        <div>
          <b>${escapeHtml(item.filename)}</b>
          <small>${typeName(item.movement_type)} · ${sourceName(item.source)} · ${escapeHtml(item.created_at)}</small>
          ${item.message ? `<small class="list-message ${item.status === "failed" ? "error" : ""}">${escapeHtml(item.message)}</small>` : ""}
        </div>
        <span class="tag ${item.status === "success" ? "ok" : "danger"}">${statusName(item.status)} ${item.line_count || 0} 行</span>
      </div>
    `).join("")
    : `<small>还没有导入记录</small>`;
}

function renderMovements(items) {
  els.movements.innerHTML = items.length
    ? items.map((item) => `
      <div class="list-item">
        <div><b>${escapeHtml(item.name)}</b><small>${escapeHtml(item.filename)} · ${escapeHtml(item.created_at)}</small></div>
        <span class="tag ${item.movement_type === "inbound" ? "ok" : "warn"}">${typeName(item.movement_type)} ${formatNumber(item.quantity)}</span>
      </div>
    `).join("")
    : `<small>还没有库存流水</small>`;
}

function renderStoreDeliveries(payload) {
  const stores = payload.items || [];
  const months = payload.months || [];
  state.deliveryMonth = payload.selected_month || state.deliveryMonth || "";
  els.deliveryMonth.innerHTML = months.length
    ? months.map((month) => `<option value="${escapeHtml(month)}" ${month === state.deliveryMonth ? "selected" : ""}>${escapeHtml(month)}</option>`).join("")
    : `<option value="">暂无月份</option>`;

  els.storeDeliveries.innerHTML = stores.length
    ? stores.map((store) => `
      <article class="store-card">
        <div class="store-title">
          <strong>${escapeHtml(store.store_name)}</strong>
          <span>${formatNumber(store.items.reduce((sum, item) => sum + Number(item.quantity || 0), 0))} 件</span>
        </div>
        ${renderDeliveryDates(store.dates || [])}
        <div class="delivery-tags">
          ${store.items.map((item) => `
            <span title="${escapeHtml(item.sku)}">
              ${shortName(item.product_name || item.sku)}
              <b>${formatNumber(item.quantity)}</b>
            </span>
          `).join("")}
        </div>
      </article>
    `).join("")
    : `<small>还没有门店配送记录</small>`;
}

function renderDeliveryDates(dates) {
  if (!dates.length) return "";
  return `
    <div class="delivery-dates">
      ${dates.slice(0, 4).map((item) => `
        <span>${formatDateShort(item.date)} <b>${formatNumber(item.quantity)}</b></span>
      `).join("")}
    </div>
  `;
}

function renderTemplateStatus() {
  const info = state.inboundTemplate;
  if (!info) return;
  els.templateStatusText.textContent = info.hint || "";
  if (info.available && info.download_url) {
    els.templateDownloadLink.href = info.download_url;
    els.templateDownloadLink.classList.remove("disabled");
    els.templateDownloadLink.removeAttribute("aria-disabled");
  } else {
    els.templateDownloadLink.href = "#";
    els.templateDownloadLink.classList.add("disabled");
    els.templateDownloadLink.setAttribute("aria-disabled", "true");
  }
}

function setMessage(text, type = "") {
  els.message.textContent = text;
  els.message.className = `message ${type}`;
}

function typeName(type) {
  return type === "inbound" ? "入库" : "出库";
}

function statusName(status) {
  return status === "success" ? "成功" : status === "failed" ? "失败" : "处理中";
}

function sourceName(source) {
  if (source === "cloud_order") return "门店云端下单";
  return "总看板上传";
}

function formatNumber(value) {
  const num = Number(value || 0);
  return Number.isInteger(num) ? String(num) : num.toFixed(2);
}

function money(value) {
  const num = Number(value || 0);
  return `¥${num.toLocaleString("zh-CN", {
    minimumFractionDigits: Number.isInteger(num) ? 0 : 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatDateShort(value) {
  const text = String(value || "");
  const match = text.match(/^\\d{4}-(\\d{2})-(\\d{2})/);
  return match ? `${match[1]}-${match[2]}` : escapeHtml(text);
}

function shortName(value) {
  return escapeHtml(String(value ?? "").replace(/^熊小小牛排饭-/, ""));
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  }[char]));
}

loadAll();
