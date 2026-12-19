let data = window.WORKBENCH_DATA || {};
const PROMO_BUDGET_OVERRIDES_URL = "/api/promo-budget-overrides";
let budgetOverridesFetchStarted = false;

const mainView = document.querySelector(".main");
const homeDashboard = document.getElementById("home");
const commandBoard = document.querySelector(".command-board");
const overviewAlert = document.querySelector(".overview-alert");
const subNavBar = document.getElementById("subNavBar");
const topbarTitle = document.getElementById("topbarTitle");
const topbarBreadcrumb = document.getElementById("topbarBreadcrumb");
const backToHomeBtn = document.getElementById("backToHomeBtn");
const pageSections = [...document.querySelectorAll(".center-section")];
const navLinks = [...document.querySelectorAll(".nav a")];
const realtimeFilterState = { filter: "all", search: "", sort: "income", view: "cards" };
let homeFocusTab = "top";
let lastRealtimeRenderArgs = null;

const reportAssets = document.getElementById("reportAssets");
const reportLoading = document.getElementById("reportLoading");
let reportsReady = false;
let reportsLoading = false;
const HUB_HASH_TABS = {
  hub: "门店",
  "hub-stores": "门店",
  "hub-activity": "活动",
  "hub-tasks": "协作",
  "hub-effects": "决策追踪",
  "hub-bot": "BOT",
};
let isOwnerAccount = false;
let ownerChecked = false;
let pendingHubStore = "";

function isWorkspace() {
  const h = window.location.hash.replace("#", "");
  return h === "skills" || Boolean(HUB_HASH_TABS[h]);
}

function revealOwnerWorkspace() {
  document.querySelectorAll("[data-owner-only]").forEach((el) => {
    el.hidden = !isOwnerAccount;
  });
  if (isOwnerAccount) {
    loadOwnerEmbedFrames();
  }
}

let recapMode = "overview";
function applyRecapMode() {
  const overviewEl = document.getElementById("businessRecap");
  const aiEl = document.getElementById("recapAiBrief");
  if (!overviewEl || !aiEl) return;
  const showAi = isOwnerAccount && recapMode === "ai";
  overviewEl.hidden = showAi;
  aiEl.hidden = !showAi;
  if (showAi) {
    const frame = document.getElementById("recapAiFrame");
    if (frame && !frame.getAttribute("src") && frame.dataset.embedSrc) {
      frame.src = resolveEmbeddedUrl(frame.dataset.embedSrc);
    }
  }
}

let homeMainTab = "issues";
function applyHomeMainTab() {
  const panes = {
    issues: document.getElementById("homeTabIssues"),
    promo: document.getElementById("homeTabPromo"),
    stores: document.getElementById("homeTabStores"),
    week: document.getElementById("homeTabWeek"),
  };
  if (homeMainTab === "promo" && !isOwnerAccount) homeMainTab = "issues";
  for (const [k, el] of Object.entries(panes)) {
    if (el) el.hidden = k !== homeMainTab;
  }
  document.querySelectorAll("[data-home-tab]").forEach((btn) => {
    const active = btn.dataset.homeTab === homeMainTab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  if (isOwnerAccount) {
    if (homeMainTab === "issues") {
      const f = document.getElementById("homeAiFrame");
      if (f && !f.getAttribute("src") && f.dataset.embedSrc) f.src = resolveEmbeddedUrl(f.dataset.embedSrc);
    } else if (homeMainTab === "promo") {
      const f = document.getElementById("homeAiPromoFrame");
      if (f && !f.getAttribute("src") && f.dataset.embedSrc) f.src = resolveEmbeddedUrl(f.dataset.embedSrc);
    }
  }
}

function loadOwnerEmbedFrames() {
  if (!isOwnerAccount) return;
  const activeHash = window.location.hash.replace("#", "") || "home";
  if (activeHash === "home") {
    applyHomeMainTab();
  } else if (activeHash === "business-recap") {
    applyRecapMode();
  }
}

function syncHubFrameTab(tabName, storeName) {
  const frame = document.getElementById("hubMainFrame");
  if (!frame) return;
  const msg = { type: "xiong-hub-switch", tab: tabName };
  if (storeName !== undefined) msg.store = storeName;
  if (loadedFrameSet.has(frame) && frame.contentWindow) {
    try {
      frame.contentWindow.postMessage(msg, window.location.origin);
    } catch {}
  } else {
    frame.dataset.toolSrc = `./hub/?shell=1#tab=${encodeURIComponent(tabName)}`;
    frame.addEventListener("load", () => {
      try {
        frame.contentWindow?.postMessage(msg, window.location.origin);
      } catch {}
    }, { once: true });
  }
}

async function detectOwnerAccess() {
  try {
    const resp = await fetch("/api/access/me", { credentials: "same-origin" });
    if (resp.ok) {
      const data = await resp.json();
      isOwnerAccount = Boolean(data && data.owner === true);
    }
  } catch {
    isOwnerAccount = false;
  }
  ownerChecked = true;
  revealOwnerWorkspace();
  if (location.hash === "#hub-bot") {
    if (isOwnerAccount) activatePage();
    else location.replace("#home");
  }
}

window.addEventListener("message", (event) => {
  if (event.origin !== window.location.origin || !event.data || typeof event.data !== "object") return;
  if (event.data.type === "xiong-hub-height") {
    const map = { today: "homeAiFrame", "today-issues": "homeAiFrame", "today-promo": "homeAiPromoFrame", recap: "recapAiFrame" };
    const id = map[event.data.mode] || "";
    const frame = id ? document.getElementById(id) : null;
    if (frame && Number(event.data.height) > 100) {
      frame.style.height = `${Math.ceil(Number(event.data.height)) + 16}px`;
    }
  } else if (event.data.type === "xiong-hub-nav") {
    pendingHubStore = event.data.store || "";
    const targetHash = event.data.hash || "#hub-stores";
    if (window.location.hash === targetHash) {
      if (HUB_HASH_TABS[targetHash.slice(1)]) {
        syncHubFrameTab(HUB_HASH_TABS[targetHash.slice(1)], pendingHubStore);
        pendingHubStore = "";
      }
    } else {
      window.location.hash = targetHash;
    }
  } else if (event.data.type === "xiong-hub-badges") {
    const link = document.querySelector('.workspace-switch[data-workspace="home"] a[href="#hub-effects"]');
    if (link) {
      const n = Number(event.data.watchAttention || 0);
      let badge = link.querySelector(".hub-watch-badge");
      if (n > 0) {
        if (!badge) {
          badge = document.createElement("span");
          badge.className = "hub-watch-badge";
          badge.style.cssText = "display:inline-flex;align-items:center;justify-content:center;min-width:17px;height:17px;padding:0 5px;border-radius:999px;background:#dc2626;color:#fff;font-size:11px;font-weight:700;margin-left:5px;line-height:1;";
          link.appendChild(badge);
        }
        badge.textContent = String(n);
      } else if (badge) {
        badge.remove();
      }
    }
  } else if (event.data.type === "xiong-hub-sync" && event.data.hash) {
    if (window.location.hash !== event.data.hash) {
      history.replaceState(null, "", event.data.hash);
      document.querySelectorAll('.workspace-switch[data-workspace="home"] a').forEach((link) => {
        if (link.hash === event.data.hash) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
    }
  }
});

const yuan = (value) =>
  `¥${Number(value || 0).toLocaleString("zh-CN", {
    maximumFractionDigits: 0,
  })}`;

const num = (value, digits = 0) =>
  Number(value || 0).toLocaleString("zh-CN", {
    maximumFractionDigits: digits,
  });

const pct = (value, digits = 1) => `${(Number(value || 0) * 100).toFixed(digits)}%`;

function localDateText(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function realtimeDateText(realtime) {
  return String(realtime?.generated_at || realtime?.collected_at || "").slice(0, 10);
}

function zeroRealtimeForToday(realtime) {
  const previousStores = Array.isArray(realtime?.stores) ? realtime.stores : [];
  const targetStores = realtime?.target_stores || previousStores.map((item) => item.store).filter(Boolean);
  const stores = targetStores.map((store) => {
    const previous = previousStores.find((item) => item.store === store) || {};
    const platforms = Object.fromEntries(
      Object.entries(previous.platforms || {}).map(([platform, payload]) => [
        platform,
        {
          orders: 0,
          income: 0,
          income_status: "reset",
          source: "daily_reset",
          source_store: payload?.source_store || store,
        },
      ])
    );
    return { store, orders: 0, income: 0, platforms };
  });
  return {
    ...(realtime || {}),
    generated_at: `${localDateText()} 00:00:00`,
    status: "reset",
    reset_from_generated_at: realtime?.generated_at || "",
    reset_reason: "实时订单量每天 0 点自动清零，等待当天首次采集。",
    summary: {
      store_count: stores.length,
      platform_store_count: stores.reduce((sum, item) => sum + Object.keys(item.platforms || {}).length, 0),
      total_orders: 0,
      total_income: 0,
      missing_count: 0,
      income_missing_count: 0,
      daily_reset: true,
    },
    stores,
    items: [],
    missing: [],
    income_missing: [],
    errors: [],
  };
}

function normalizeRealtimeForToday(payload) {
  const realtime = payload.realtime || {};
  const realtimeDate = realtimeDateText(realtime);
  if (!realtimeDate || realtimeDate >= localDateText()) return;
  payload.realtime = zeroRealtimeForToday(realtime);
  payload.realtime_comparison = {
    status: "pending",
    message: "今日实时订单已自动清零，等待当天首次采集。",
  };
}

let realtimeRenderDate = localDateText();
setInterval(() => {
  const currentDate = localDateText();
  if (currentDate === realtimeRenderDate) return;
  realtimeRenderDate = currentDate;
  if (!reportsReady) return;
  normalizeRealtimeForToday(data);
  renderDaily();
}, 60 * 1000);

function sameTimeYesterday(daily) {
  return (
    daily.same_time_yesterday ||
    daily.yesterday_same_period ||
    data.same_time_yesterday ||
    data.realtime?.same_time_yesterday ||
    null
  );
}

function yesterdayStoreMap(daily) {
  const realtimeComparison = data.realtime_comparison;
  if (realtimeComparison?.status === "ready") {
    return new Map((realtimeComparison.stores || []).map((item) => [item.store || item.store_name || item.name, item]));
  }
  const previous = sameTimeYesterday(daily);
  return new Map((previous?.stores || []).map((item) => [item.store || item.store_name || item.name, item]));
}

function comparisonLabel(currentIncome, currentOrders, previous) {
  const realtimeComparison = data.realtime_comparison;
  const realtimeOrders = realtimeComparison?.summary?.orders;
  if (realtimeComparison?.status === "ready" && realtimeOrders) {
    const baseTime = realtimeComparison.matched_time ? realtimeComparison.matched_time.slice(11, 16) : "最近时刻";
    return `较昨日${realtimeComparison.match_mode === "nearest" ? "最临近" : "基准"} ${baseTime} ${signedNumber(realtimeOrders.delta)} 单`;
  }
  if (realtimeComparison?.status === "time_missing") return realtimeComparison.message || "昨日同时段数据缺失";
  if (!previous || previous.status === "missing") return previous?.message || "昨日暂无可用实时历史数据，明天开始生成";
  const previousIncome = Number(previous.income ?? previous.total_income ?? 0);
  const previousOrders = Number(previous.orders ?? previous.total_orders ?? 0);
  const incomeDelta = currentIncome - previousIncome;
  const orderDelta = currentOrders - previousOrders;
  const moneyText = `${incomeDelta >= 0 ? "+" : "-"}${yuan(Math.abs(incomeDelta))}`;
  const orderText = `${orderDelta >= 0 ? "+" : "-"}${num(Math.abs(orderDelta))} 单`;
  return `较昨日基准 ${moneyText} / ${orderText}`;
}

function lastWeekComparisonLabel(realtimeComparison) {
  const comparison = realtimeComparison?.last_week || {};
  const orders = comparison.summary?.orders;
  if (comparison.status === "ready" && orders) {
    const baseTime = comparison.matched_time ? comparison.matched_time.slice(11, 16) : "最近时刻";
    return `较上周${comparison.match_mode === "nearest" ? "最临近" : "基准"} ${baseTime} ${signedNumber(orders.delta)} 单`;
  }
  if (comparison.status === "time_missing") return comparison.message || "上周同时段数据缺失";
  return comparison.message || "上周暂无可用实时历史数据";
}

function renderRealtimeSnapshotComparison(realtimeComparison) {
  const el = document.querySelector("#realtimeSnapshotComparison");
  if (!el) return;
  const snapshots = realtimeComparison?.nearest_snapshots || [];
  if (realtimeComparison?.status !== "time_missing" || !snapshots.length) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  const targetTime = realtimeComparison.target_time ? realtimeComparison.target_time.slice(11, 16) : "目标时刻";
  el.hidden = false;
  el.innerHTML = `
    <div class="realtime-comparison-warning">
      <strong>昨日 ${escapeHtml(targetTime)} 同时段数据缺失</strong>
      <span>${escapeHtml(realtimeComparison.detail || "以下为前后最近的成功快照，仅供人工比对，不参与同时段涨跌结论。")}</span>
    </div>
    <div class="realtime-snapshot-grid">
      ${snapshots.map((snapshot) => {
        const summary = snapshot.summary || {};
        const relation = snapshot.relation === "before" ? "此前最近" : snapshot.relation === "after" ? "此后最近" : "附近快照";
        const orderDelta = Number(summary.current_order_delta || 0);
        const incomeDelta = Number(summary.current_income_delta || 0);
        const incomeDeltaText = `${incomeDelta >= 0 ? "+" : "-"}${yuan(Math.abs(incomeDelta))}`;
        return `
          <article class="realtime-snapshot-card">
            <div><span>${escapeHtml(relation)}</span><strong>${escapeHtml(snapshot.time_label || snapshot.generated_at || "-")}</strong></div>
            <dl>
              <div><dt>成功快照单量</dt><dd>${num(summary.orders || 0)} 单</dd></div>
              <div><dt>成功快照营业额</dt><dd>${yuan(summary.income || 0)}</dd></div>
            </dl>
            <p>当前较该快照：${signedNumber(orderDelta)} 单 / ${escapeHtml(incomeDeltaText)}</p>
          </article>`;
      }).join("")}
    </div>`;
}

function signedNumber(value) {
  const rounded = Math.round(Number(value || 0));
  return `${rounded > 0 ? "+" : ""}${num(rounded)}`;
}

function trendClass(delta) {
  const value = Number(delta || 0);
  if (value > 0) return "trend-up";
  if (value < 0) return "trend-down";
  return "trend-flat";
}

function text(id, value) {
  const el = document.querySelector(`#${id}`);
  if (el) el.textContent = value;
}

function html(id, value) {
  const el = document.querySelector(`#${id}`);
  if (el) el.innerHTML = value;
}

function cls(id, className, enabled) {
  const el = document.querySelector(`#${id}`);
  if (el) el.classList.toggle(className, enabled);
}

function latestDailyDate(daily) {
  const sourceDates = daily.source_dates || [];
  if (sourceDates.length) return sourceDates[sourceDates.length - 1];
  const dates = [...new Set((daily.records || []).map((item) => item.date).filter(Boolean))].sort();
  return dates[dates.length - 1] || "";
}

function latestDailyRows(daily) {
  const date = latestDailyDate(daily);
  return (daily.records || []).filter((item) => item.date === date);
}

function dailyRowsByDate(daily, date) {
  return (daily.records || []).filter((item) => item.date === date);
}

function previousDailyDate(daily, currentDate) {
  const dates = [...new Set((daily.records || []).map((item) => item.date).filter(Boolean))]
    .sort()
    .filter((date) => date < currentDate);
  return dates[dates.length - 1] || "";
}

function storeTotals(records) {
  const byStore = new Map();
  records.forEach((item) => {
    const key = item.store || item.store_raw || "未命名门店";
    const current = byStore.get(key) || {
      store: key,
      income: 0,
      orders: 0,
      impressions: 0,
      platforms: new Set(),
    };
    current.income += Number(item.income || 0);
    current.orders += Number(item.orders || 0);
    current.impressions += Number(item.impressions || 0);
    if (item.platform) current.platforms.add(item.platform);
    byStore.set(key, current);
  });
  return [...byStore.values()].map((item) => ({
    ...item,
    platform_count: item.platforms.size,
  }));
}

function groupedAnomalies(items) {
  const grouped = new Map();
  (items || []).forEach((item) => {
    const store = item.store || "未命名门店";
    const entry = grouped.get(store) || { store, high: 0, issues: [] };
    if (item.level === "high") entry.high += 1;
    entry.issues.push(item);
    grouped.set(store, entry);
  });
  return [...grouped.values()].sort((a, b) => b.high - a.high || b.issues.length - a.issues.length);
}

function shortStore(value) {
  return canonicalStoreName(value)
    .replace(/熊小小牛排饭/g, "")
    .replace(/POKEBEAR/g, "")
    .replace(/[（）()]/g, "")
    .replace(/[·]/g, "")
    .slice(0, 18);
}

function canonicalStoreName(value) {
  const text = String(value || "").trim();
  if (/第13档口|熙悦美食城|熙悦|丽泽/.test(text)) return "丽泽门店";
  return text;
}

function compactText(value, maxLength = 110) {
  const textValue = String(value || "").replace(/\s+/g, " ").trim();
  if (textValue.length <= maxLength) return textValue;
  return `${textValue.slice(0, maxLength)}...`;
}

function escapeHtml(value) {
  return String(value || "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[char]);
}

function rows(id, items, render) {
  const el = document.querySelector(`#${id}`);
  if (!el) return;
  el.innerHTML = items.length ? items.map(render).join("") : '<div class="empty-line">暂无数据</div>';
}

function realtimeTotals(realtime) {
  const income = realtime.income ?? realtime.total_income ?? realtime.summary?.total_income;
  const orders = realtime.orders ?? realtime.total_orders ?? realtime.summary?.total_orders;
  return { income, orders };
}

function realtimeStores() {
  const realtime = data.realtime || {};
  return [realtime.stores, realtime.store_summary, realtime.items].find(rows => Array.isArray(rows) && rows.length) || [];
}

function realtimeStoreIncome(item) {
  return Number(item.income ?? item.total_income ?? item.amount ?? 0);
}

function realtimeStoreOrders(item) {
  return Number(item.orders ?? item.total_orders ?? 0);
}

function realtimePlatformMetrics(item) {
  const platforms = item.platforms || {};
  const eleme = platforms["饿了么"] || platforms["淘宝闪购"] || item.eleme || {};
  const meituan = platforms["美团"] || item.meituan || {};
  return [
    {
      key: "eleme",
      name: "饿了么",
      orders: Number(item.eleme_orders ?? eleme.orders ?? 0),
      income: Number(item.eleme_income ?? eleme.income ?? 0),
      status: eleme.income_status || "",
      note: eleme.validation_note || eleme.correction_note || "",
    },
    {
      key: "meituan",
      name: "美团",
      orders: Number(item.meituan_orders ?? meituan.orders ?? 0),
      income: Number(item.meituan_income ?? meituan.income ?? 0),
      status: meituan.income_status || "",
      note: meituan.validation_note || meituan.correction_note || "",
    },
  ];
}

function realtimePlatformVisible(platform) {
  return platform.orders || platform.income || ["missing", "account_out", "needs_review", "reset"].includes(platform.status);
}

function realtimePlatformStatusText(platform) {
  if (platform.status === "account_out") return "未展示";
  if (platform.status === "missing") return "缺收入";
  if (platform.status === "needs_review") return "需核实";
  if (platform.status === "reset") return "待采集";
  return "";
}

function realtimeStoreDetail(item) {
  const parts = realtimePlatformMetrics(item)
    .filter(realtimePlatformVisible)
    .map((platform) => {
      const statusText = realtimePlatformStatusText(platform);
      return statusText ? `${platform.name} ${statusText}` : `${platform.name} ${num(platform.orders)} 单 / ${yuan(platform.income)}`;
    });
  return parts.join(" · ") || "等待平台拆分";
}

function renderRealtimePlatformRows(item) {
  const activePlatforms = realtimePlatformMetrics(item).filter(realtimePlatformVisible);
  if (!activePlatforms.length) return '<div class="platform-empty">等待平台拆分</div>';
  return activePlatforms
    .map((platform) => {
      const statusText = realtimePlatformStatusText(platform);
      return `
        <div class="platform-row platform-${platform.key}">
          <span>${platform.name}</span>
          <div class="platform-figures">
            <strong>${statusText || yuan(platform.income)}</strong>
            <em>${statusText ? escapeHtml(platform.note || "等待平台恢复门店展示") : `${num(platform.orders)} 单`}</em>
          </div>
        </div>`;
    })
    .join("");
}

function dailyStoreCards(records) {
  const byStore = new Map();
  records.forEach((item) => {
    const store = item.store || item.store_raw || "未命名门店";
    const row = byStore.get(store) || { store, income: 0, orders: 0, platforms: [] };
    const platform = item.platform || "平台";
    const income = Number(item.income || 0);
    const orders = Number(item.orders || 0);
    row.income += income;
    row.orders += orders;
    row.platforms.push({
      name: platform,
      key: (platform.includes("饿") || platform.includes("淘宝")) ? "eleme" : platform.includes("美") ? "meituan" : "other",
      income,
      orders,
    });
    byStore.set(store, row);
  });
  return [...byStore.values()]
    .sort((a, b) => Number(b.income || 0) - Number(a.income || 0));
}

function renderOverviewDailyStoreCards(records) {
  const el = document.querySelector("#overviewDailyStoreCards");
  if (!el) return;
  const stores = dailyStoreCards(records);
  if (!stores.length) {
    el.innerHTML = '<div class="empty-line">暂无日报门店数据</div>';
    return;
  }
  el.innerHTML = stores.map((store) => `
    <div class="overview-daily-store">
      <div class="overview-daily-store-head">
        <strong>${escapeHtml(shortStore(store.store))}</strong>
        <em>${yuan(store.income)} / ${num(store.orders)} 单</em>
      </div>
      <div class="overview-daily-platforms">
        ${store.platforms
          .sort((a, b) => Number(b.income || 0) - Number(a.income || 0))
          .map((platform) => `
            <div class="overview-daily-platform platform-${platform.key}">
              <span>${escapeHtml(platform.name)}</span>
              <strong>${yuan(platform.income)} / ${num(platform.orders)} 单</strong>
            </div>
          `).join("")}
      </div>
    </div>
  `).join("");
}

function realtimeStoreCompare(item, compareMap) {
  const store = item.store || item.store_name || item.name || "未命名门店";
  const previous = compareMap.get(store);
  if (!previous) return data.realtime_comparison?.message || "昨日暂无可用历史数据";
  const baseTime = data.realtime_comparison?.matched_time ? data.realtime_comparison.matched_time.slice(11, 16) : "";
  const prefix = baseTime ? `较昨日${data.realtime_comparison?.match_mode === "nearest" ? "最临近" : "基准"} ${baseTime}` : "较昨日基准";
  if (previous.orders) {
    const orders = previous.orders || {};
    return `${prefix} ${signedNumber(orders.delta)} 单`;
  }
  const incomeDelta = Number(previous.income_delta ?? realtimeStoreIncome(item) - Number(previous.income || 0));
  const orderDelta = Number(previous.orders_delta ?? realtimeStoreOrders(item) - Number(previous.orders || 0));
  const moneyText = `${incomeDelta >= 0 ? "+" : "-"}${yuan(Math.abs(incomeDelta))}`;
  const orderText = `${orderDelta >= 0 ? "+" : "-"}${num(Math.abs(orderDelta))} 单`;
  return `${prefix} ${moneyText} / ${orderText}`;
}

function realtimeStoreCompareDelta(item, compareMap) {
  const store = item.store || item.store_name || item.name || "未命名门店";
  const previous = compareMap.get(store);
  if (!previous) return 0;
  if (previous.orders) return Number(previous.orders.delta || 0);
  return Number(previous.orders_delta ?? realtimeStoreOrders(item) - Number(previous.orders || 0));
}

function realtimeStoreLastWeekCompare(item, compareMap) {
  const store = item.store || item.store_name || item.name || "未命名门店";
  const previous = compareMap.get(store);
  if (!previous) return data.realtime_comparison?.last_week?.message || "上周同时段暂无数据";
  const orders = previous.orders || {};
  return `较上周${data.realtime_comparison?.last_week?.match_mode === "nearest" ? "最临近" : "基准"} ${data.realtime_comparison?.last_week?.matched_time ? data.realtime_comparison.last_week.matched_time.slice(11, 16) : "最近时刻"} ${signedNumber(orders.delta || 0)} 单`;
}

function realtimeStoreLastWeekCompareDelta(item, compareMap) {
  const store = item.store || item.store_name || item.name || "未命名门店";
  return Number(compareMap.get(store)?.orders?.delta || 0);
}

function renderRealtimeCard(daily, stores, totalIncome, totalOrders) {
  const realtime = data.realtime || {};
  const realtimeComparison = data.realtime_comparison || {};
  const realtimeCollection = data.realtime_collection || {};
  const summary = realtime.summary || {};
  const sourceStores = realtimeStores();
  const compareMap = yesterdayStoreMap(daily);
  const lastWeekCompareMap = new Map((realtimeComparison.last_week?.stores || []).map((item) => [item.store || item.store_name || item.name, item]));
  const covered = sourceStores.filter((item) => realtimeStoreOrders(item) || realtimeStoreIncome(item)).length;
  const platformCoverage = Number(summary.platform_store_count || 0);
  const platformTarget = platformCoverage || summary.missing_count !== undefined ? platformCoverage + Number(summary.missing_count || 0) : 0;
  const targetCount = Number(realtime.target_count ?? daily.target_stores?.length ?? sourceStores.length);
  const missing = Number(summary.missing_count ?? Math.max(0, targetCount - covered));
  const generatedAt = realtimeCollection.last_success_at || realtime.generated_at || realtime.collected_at || data.generated_at || "-";
  const collectionStatus = realtimeCollection.status || realtime.status;
  const collectionIssue = realtimeCollection.message || "";
  const realtimeFailures = realtimeCollection.platform_failures || [];
  const failedPlatformStoreCount = Number(realtimeCollection.summary?.failed_platform_store_count || 0);
  const comparisonBaseText = realtimeComparison?.matched_time_label
    ? `对比基准：${realtimeComparison.matched_time_label}${realtimeComparison.match_mode === "nearest" ? "（昨日最临近成功快照）" : ""}。`
    : "";
  const realtimeStatusText = collectionStatus === "stale"
    ? "偏旧"
    : collectionStatus === "failed_after_success"
      ? "最近失败"
      : realtime.status === "needs_review"
        ? "需复查"
        : collectionStatus === "ok" || realtime.status === "ready" || sourceStores.length
        ? "已同步"
        : "待采集";

  text("realtimeIncome", totalIncome == null ? "—" : yuan(totalIncome));
  text("realtimeOrders", totalOrders == null ? "—" : `${num(totalOrders)} 单`);
  text("realtimeCompare", totalOrders == null ? "—" : comparisonLabel(totalIncome, totalOrders, sameTimeYesterday(daily)).replace(/^较/, ""));
  text("realtimeLastWeekCompare", totalOrders == null ? "—" : lastWeekComparisonLabel(realtimeComparison).replace(/^较/, ""));
  document.querySelector("#realtimeCompare")?.classList.remove("trend-up", "trend-down", "trend-flat");
  document.querySelector("#realtimeCompare")?.classList.add(trendClass(Number(realtimeComparison?.summary?.orders?.delta || 0)));
  document.querySelector("#realtimeLastWeekCompare")?.classList.remove("trend-up", "trend-down", "trend-flat");
  document.querySelector("#realtimeLastWeekCompare")?.classList.add(trendClass(Number(realtimeComparison?.last_week?.summary?.orders?.delta || 0)));
  renderRealtimeSnapshotComparison(realtimeComparison);
  text("realtimeCoverage", platformTarget ? `${platformCoverage}/${platformTarget}` : `${covered}/${targetCount || sourceStores.length || 0}`);
  text("realtimeStatus", realtimeStatusText);
  text("realtimeMeta", realtime.anomaly_reason || `最近成功：${generatedAt}，覆盖 ${covered || 0} 家门店，当前缺失 ${missing} 个平台门店，最近失败缺失 ${failedPlatformStoreCount} 个。${comparisonBaseText}${collectionIssue && collectionStatus !== "ok" ? ` ${collectionIssue}` : ""}`);
  document.querySelector("#realtime")?.classList.toggle("alert", realtime.status === "needs_review" || ["stale", "failed_after_success", "partial", "missing_latest"].includes(collectionStatus));

  lastRealtimeRenderArgs = [daily, stores, totalIncome, totalOrders];
  const rtSearch = realtimeFilterState.search.trim().toLowerCase();
  const decoratedStores = sourceStores.map((item) => {
    const compareDelta = realtimeStoreCompareDelta(item, compareMap);
    const lastWeekCompareDelta = realtimeStoreLastWeekCompareDelta(item, lastWeekCompareMap);
    const storeName = item.store || item.store_name || item.name || "未命名门店";
    return {
      ...item,
      kind: "store",
      _storeName: storeName,
      _income: realtimeStoreIncome(item),
      _orders: realtimeStoreOrders(item),
      _compareDelta: compareDelta,
      _lastWeekDelta: lastWeekCompareDelta,
      _isDrop: compareDelta !== null && compareDelta < 0,
      _isUp: compareDelta !== null && compareDelta > 0,
    };
  });
  const filteredStores = decoratedStores
    .filter((item) => {
      if (rtSearch && !item._storeName.toLowerCase().includes(rtSearch)) return false;
      if (realtimeFilterState.filter === "alert") return item._isDrop || item._income === 0;
      if (realtimeFilterState.filter === "up") return item._isUp;
      return true;
    })
    .sort((a, b) => {
      if (realtimeFilterState.sort === "orders") return b._orders - a._orders || b._income - a._income;
      if (realtimeFilterState.sort === "drop") return (a._compareDelta ?? 999999) - (b._compareDelta ?? 999999);
      if (realtimeFilterState.sort === "gain") return (b._compareDelta ?? -999999) - (a._compareDelta ?? -999999);
      return b._income - a._income;
    });
  const showFailures = realtimeFilterState.filter !== "up" && !rtSearch;
  const rtContainer = document.getElementById("realtimeStoreRows");
  rtContainer?.classList.toggle("is-compact", realtimeFilterState.view === "compact");

  rows(
    "realtimeStoreRows",
    [
      ...(showFailures ? realtimeFailures.map((item) => ({ ...item, kind: "platform_failure" })) : []),
      ...filteredStores,
    ],
    (item) => {
      if (item.kind === "platform_failure") {
        const stores = (item.stores || []).slice(0, 4).join("、");
        const storeText = stores ? `${stores}${(item.stores || []).length > 4 ? "等" : ""}` : "待确认";
        const storeActions = (item.store_recovery_actions || [])
          .slice(0, 3)
          .map((action) => `${action.store}：${action.human_action}`)
          .join("；");
        const guide = (realtimeCollection.repair_guides || []).find((entry) => entry.platform === item.platform && entry.failure_type === item.failure_type);
        const guideText = guide ? `向导：${guide.title}，${(guide.checklist || [])[0] || guide.verify_command || ""}` : "";
        const detail = [item.message || storeText, guideText, item.recovery_summary || item.human_action || "先处理平台状态后重跑实时采集。", storeActions]
          .filter(Boolean)
          .map((part) => escapeHtml(part))
          .join("<br>");
        return `
        <div class="realtime-store realtime-store-alert">
          <div class="realtime-store-head">
            <span>${escapeHtml(item.platform)}采集失败</span>
            <em class="realtime-compare">${escapeHtml(item.failure_type || "需处理")}</em>
          </div>
          <div class="realtime-primary">
            <div>
              <span>缺失</span>
              <strong>${num(item.missing_count || 0)} 个门店</strong>
            </div>
            <em>${detail}</em>
          </div>
        </div>`;
      }
      const store = item._storeName;
      const compareDelta = item._compareDelta;
      const lastWeekCompareDelta = item._lastWeekDelta;
      const dropLabel = compareDelta <= -5 ? `<small class="order-drop">较昨少 ${num(-compareDelta)} 单</small>` : "";
      return `
        <div class="realtime-store">
          <div class="realtime-store-head">
            <span>${escapeHtml(store)}${dropLabel}</span>
            <div class="realtime-compare-stack">
              <em class="realtime-compare ${trendClass(compareDelta)}">${escapeHtml(realtimeStoreCompare(item, compareMap))}</em>
              <em class="realtime-compare ${trendClass(lastWeekCompareDelta)}">${escapeHtml(realtimeStoreLastWeekCompare(item, lastWeekCompareMap))}</em>
            </div>
          </div>
          <div class="realtime-primary">
            <div>
              <span>营业额</span>
              <strong>${yuan(item._income)}</strong>
            </div>
            <div>
              <span>单量</span>
              <strong>${num(item._orders)} 单</strong>
            </div>
          </div>
          <div class="platform-breakdown">${renderRealtimePlatformRows(item)}</div>
        </div>`;
    }
  );
}

function renderDaily() {
  const daily = data.daily || {};
  const dailyTrends = data.daily_trends || {};
  const realtime = data.realtime || {};
  const latestDate = latestDailyDate(daily);
  const latestRecords = latestDailyRows(daily);
  const previousDate = previousDailyDate(daily, latestDate);
  const previousRecords = previousDate ? dailyRowsByDate(daily, previousDate) : [];
  const stores = storeTotals(latestRecords);
  const platforms = daily.platform_summary || [];
  const focusItems = daily.focus_items || [];
  const highFocusCount = focusItems.filter((item) => item.level === "high").length;
  const dailyIncome = latestRecords.reduce((sum, item) => sum + Number(item.income || 0), 0);
  const dailyOrders = latestRecords.reduce((sum, item) => sum + Number(item.orders || 0), 0);
  const previousIncome = previousRecords.reduce((sum, item) => sum + Number(item.income || 0), 0);
  const previousOrders = previousRecords.reduce((sum, item) => sum + Number(item.orders || 0), 0);
  const orderDelta = dailyOrders - previousOrders;
  const incomeDelta = dailyIncome - previousIncome;
  const dailyImpressions = latestRecords.reduce((sum, item) => sum + Number(item.impressions || 0), 0);
  const orderConversionRows = latestRecords.filter((item) => Number(item.order_conversion || 0));
  const avgOrderConversion = orderConversionRows.length
    ? orderConversionRows.reduce((sum, item) => sum + Number(item.order_conversion || 0), 0) / orderConversionRows.length
    : 0;
  const { income: totalIncome, orders: totalOrders } = realtimeTotals(realtime);
  text("metricIncomeLabel", "实时数据");
  text("metricIncome", totalIncome == null ? "—" : yuan(totalIncome));
  text("metricOrders", totalOrders == null ? "—" : `实时单量 ${num(totalOrders)} 单`);
  text("metricYesterdayCompare", totalOrders == null ? "—" : comparisonLabel(totalIncome, totalOrders, sameTimeYesterday(daily)));
  renderRealtimeCard(daily, stores, totalIncome, totalOrders);
  text("briefOrders", `${num(dailyOrders)} 单`);
  text("briefIncome", yuan(dailyIncome));
  const orderCompareEl = document.querySelector("#briefOrdersCompare");
  const incomeCompareEl = document.querySelector("#briefIncomeCompare");
  if (orderCompareEl) {
    orderCompareEl.textContent = previousDate ? `较上期 ${signedNumber(orderDelta)} 单` : "较上期 暂无";
    orderCompareEl.className = trendClass(orderDelta);
  }
  if (incomeCompareEl) {
    incomeCompareEl.textContent = previousDate ? `较上期 ${incomeDelta >= 0 ? "+" : "-"}${yuan(Math.abs(incomeDelta))}` : "较上期 暂无";
    incomeCompareEl.className = trendClass(incomeDelta);
  }
  text("dailyStoreCount", `${stores.length || 0} 家`);
  text("dailySummary", `只看最新日报日期 ${latestDate || "-"}：总收入 ${yuan(dailyIncome)}，总单量 ${num(dailyOrders)} 单，覆盖 ${stores.length || 0} 家门店。`);
  renderOverviewDailyStoreCards(latestRecords);
  text("dailyPageSummary", `已直接接入完整经营日报。上方 AI 周分析结合近 7 天与前 7 天环比判断门店涨跌。`);
  rows(
    "dailyCommandRows",
    [
      { label: "营业额", value: yuan(dailyIncome), detail: `${num(dailyOrders)} 单 · 客单 ${dailyOrders ? yuan(dailyIncome / dailyOrders) : "¥0"}`, tone: "good" },
      { label: "曝光", value: num(dailyImpressions), detail: `下单转化 ${pct(avgOrderConversion)}`, tone: avgOrderConversion ? "neutral" : "warn" },
      { label: "异常重点", value: `${num(highFocusCount)} 项`, detail: focusItems.length ? `${focusItems.length} 条日报异常需复看` : "暂无高优先级异常", tone: highFocusCount ? "warn" : "good" },
      { label: "覆盖门店", value: `${num(stores.length)} 家`, detail: `${platforms.length || 0} 个平台汇总`, tone: stores.length ? "neutral" : "warn" },
    ],
    (item) => `<div class="${item.tone === "warn" ? "warn-row" : item.tone === "good" ? "good-row" : ""}"><span>${escapeHtml(item.label)}</span><strong>${escapeHtml(item.value)}</strong><em>${escapeHtml(item.detail)}</em></div>`
  );
  renderDailyWeekAnalysis(dailyTrends);
}

function formatMetricDelta(delta, unit = "") {
  const value = Number(delta || 0);
  return `${value > 0 ? "+" : ""}${num(value)}${unit}`;
}

function renderDailyWeekAnalysis(dailyTrends) {
  const summary = dailyTrends.summary || {};
  const orderSummary = summary.orders || {};
  const incomeSummary = summary.income || {};
  const stores = dailyTrends.stores || dailyTrends.top_movers || [];
  const period = dailyTrends.periods || {};
  const current = period.current_7d || {};
  const previous = period.previous_7d || {};
  const periodText = current.start_date && previous.start_date
    ? `${current.start_date} 至 ${current.end_date} 对比 ${previous.start_date} 至 ${previous.end_date}`
    : dailyTrends.message || "等待周分析数据";
  if (!stores.length && !Object.keys(summary).length) {
    html("dailyWeekAnalysis", '<div class="empty-line">暂无足够历史数据生成AI周分析</div>');
    return;
  }
  const orderDelta = Number(orderSummary.delta_daily_avg || 0);
  const incomeDelta = Number(incomeSummary.delta_daily_avg || 0);
  const movers = stores.slice(0, 8).map((item) => {
    const orders = item.orders || {};
    const income = item.income || {};
    const delta = Number(orders.delta_daily_avg || 0);
    return `
      <div class="week-store ${trendClass(delta)}">
        <span>${escapeHtml(shortStore(item.store))}</span>
        <strong>${delta >= 0 ? "涨" : "跌"} ${formatMetricDelta(delta, " 单/日")}</strong>
        <em>${escapeHtml(compactText(item.reason || "", 92))}</em>
        <small>${escapeHtml(compactText(item.action || `营业额日均 ${formatMetricDelta(Number(income.delta_daily_avg || 0))}`, 110))}</small>
      </div>`;
  }).join("");
  html(
    "dailyWeekAnalysis",
    `
      <div class="week-analysis-head">
        <div>
          <span>AI周分析</span>
          <strong class="${trendClass(orderDelta)}">单量日均 ${formatMetricDelta(orderDelta, " 单")}</strong>
          <em class="${trendClass(incomeDelta)}">营业额日均 ${incomeDelta >= 0 ? "+" : "-"}${yuan(Math.abs(incomeDelta))}</em>
        </div>
        <p>${escapeHtml(periodText)}</p>
      </div>
      <div class="week-store-grid">${movers}</div>
    `
  );
}

let dailyOrderPendingSummary = null;

function priorityDetailList(items, formatter, emptyText, limit = 6) {
  if (!items.length) return emptyText;
  const shown = items.slice(0, limit).map(formatter);
  const remaining = items.length - shown.length;
  return `${shown.join("；")}${remaining > 0 ? `；另 ${remaining} 个` : ""}`;
}

function timestampValue(value) {
  if (!value) return 0;
  const normalized = String(value).trim().replace(" ", "T");
  const time = Date.parse(normalized);
  return Number.isFinite(time) ? time : 0;
}

function freshPromoBalanceStatus(balances, promoBalanceStatus) {
  const source = balances.generated_at || promoBalanceStatus.source_generated_at;
  // Production timestamps without an offset are Beijing time.
  const raw = String(source || "").trim().replace(" ", "T");
  const sourceTime = Date.parse(raw && !/(Z|[+-]\d{2}:?\d{2})$/.test(raw) ? `${raw}+08:00` : raw);
  const windowMinutes = Number(promoBalanceStatus.summary?.freshness_window_minutes || 90);
  const beijingDay = value => new Date(value + 8 * 3600000).toISOString().slice(0, 10);
  const unavailable = !Number.isFinite(sourceTime) || sourceTime > Date.now() + 5 * 60000;
  const expiredDay = !unavailable && beijingDay(sourceTime) !== beijingDay(Date.now());
  const balanceTime = timestampValue(balances.generated_at);
  const statusTime = timestampValue(promoBalanceStatus.source_generated_at || promoBalanceStatus.generated_at);
  const current = statusTime && (!balanceTime || statusTime >= balanceTime) ? promoBalanceStatus : {};
  if (!unavailable && !expiredDay) return {
    ...current,
    summary: { ...current.summary, source_is_stale: false,
      source_is_realtime_stale: Date.now() - sourceTime > windowMinutes * 60000,
      display_policy: "beijing-calendar-day" },
  };
  return {
    ...current,
    status: expiredDay ? "stale" : "missing",
    message: expiredDay ? "尚无今日余额巡检结果；以下为历史快照，当前余额需复核。" : "尚无有效余额数据，待采集。",
    source_generated_at: source || "",
    summary: { ...current.summary, source_is_stale: true },
  };
}

function countPromoBalanceAbnormal(balances, promoBalanceStatus, balanceThreshold) {
  if (promoBalanceStatus.summary?.source_is_stale) {
    return { count: 1, pending: true, detail: promoBalanceStatus.message };
  }
  const summary = promoBalanceStatus.summary || {};
  const lowBalanceItems = promoBalanceStatus.low_balance_items || [];
  const platformFailures = (promoBalanceStatus.platforms || []).filter((item) => item.status === "failed");
  const unconfirmedItems = promoBalanceStatus.unconfirmed_balance_items || (balances.items || []).filter((item) => balanceValue(item) === null);
  const hasPromoStatus = Boolean(promoBalanceStatus.generated_at || promoBalanceStatus.source_generated_at || lowBalanceItems.length || platformFailures.length);
  const lowBalanceCount = Number(summary.low_balance_count ?? balances.summary?.warning_count ?? 0);
  const platformFailureCount = Number(summary.platform_failure_count || platformFailures.length);
  const unconfirmedCount = Number(summary.balance_unconfirmed_count ?? unconfirmedItems.length);
  if (hasPromoStatus && (lowBalanceCount || platformFailureCount || unconfirmedCount)) {
    const lowBalanceDetail = priorityDetailList(
      lowBalanceItems,
      (item) => `${item.platform || "-"} ${shortStore(item.store_name)} ${yuan(balanceValue(item))}`,
      "",
    );
    const failureDetail = priorityDetailList(
      platformFailures,
      (item) => `${item.platform || "-"}巡检失败`,
      "",
    );
    const unconfirmedDetail = priorityDetailList(
      unconfirmedItems,
      (item) => `${item.platform || "-"} ${shortStore(item.store_name)}未确认`,
      "",
    );
    return {
      count: lowBalanceCount + platformFailureCount + unconfirmedCount,
      detail: [
        lowBalanceDetail,
        failureDetail,
        unconfirmedDetail,
      ].filter(Boolean).join("；"),
    };
  }
  const balanceWarnings = (balances.items || []).filter((item) => {
    const value = balanceValue(item);
    return value !== null && value < balanceThreshold;
  });
  return {
    count: balanceWarnings.length,
    detail: priorityDetailList(
      balanceWarnings,
      (item) => `${item.platform || "-"} ${shortStore(item.store_name)} ${yuan(balanceValue(item))}`,
      "无余额异常",
    ),
  };
}

function countInventoryAbnormal(inventory) {
  if (inventory.warnings_reliable === false || inventory.status === "unavailable") {
    return {
      count: 0,
      detail: inventory.message || "库存数据待同步",
    };
  }
  const warnings = (inventory.items || []).filter((item) => Number(item.balance || 0) <= Number(item.warning_threshold || 0));
  const count = Number(inventory.warning_count ?? warnings.length);
  return {
    count,
    detail: priorityDetailList(
      warnings,
      (item) => `${item.sku || "-"} ${item.name || ""} ${num(item.balance, 2)}${item.unit || ""}/${num(item.warning_threshold, 2)}${item.unit || ""}`,
      "无库存异常",
    ),
  };
}

function countPendingDailyOrders() {
  if (!dailyOrderPendingSummary) {
    return { count: null, detail: "" };
  }
  if (dailyOrderPendingSummary.status === "failed") {
    return { count: null, detail: "" };
  }
  const count = Number(dailyOrderPendingSummary.pending_count || 0);
  return {
    count,
    detail: "",
  };
}

function priorityItems() {
  const balances = data.balances || {};
  const promoBalanceStatus = freshPromoBalanceStatus(balances, data.promo_balance_status || {});
  const inventory = data.inventory || {};
  const balanceThreshold = Number((promoBalanceStatus.summary || balances.summary || {}).warning_threshold || balances.threshold || 200);
  const balanceAbnormal = countPromoBalanceAbnormal(balances, promoBalanceStatus, balanceThreshold);
  const inventoryAbnormal = countInventoryAbnormal(inventory);
  const inventoryPending = !data.inventory || inventory.warnings_reliable === false || inventory.status === "unavailable";
  const pendingOrders = countPendingDailyOrders();

  return [
    {
      type: "余额异常",
      title: balanceAbnormal.pending ? "待复查" : `${num(balanceAbnormal.count)} 个`,
      detail: balanceAbnormal.detail,
      level: balanceAbnormal.count ? "warning" : "ok",
      href: "#balances",
      actionLabel: "去处理余额",
    },
    {
      type: "库存异常",
      title: inventoryPending ? "待同步" : `${num(inventoryAbnormal.count)} 个`,
      detail: inventoryAbnormal.detail,
      level: inventoryPending ? "warning" : inventoryAbnormal.count ? "danger" : "ok",
      href: "#inventory",
      actionLabel: "看库存预警",
    },
    {
      type: "未处理订货订单",
      title: dailyOrderPendingSummary?.status === "failed" ? "读取失败" : pendingOrders.count === null ? "读取中" : `${num(pendingOrders.count)} 单`,
      detail: pendingOrders.count === null ? "等待订货后台同步" : pendingOrders.detail || (pendingOrders.count ? "查看待发货订单" : "暂无积压订货单"),
      level: pendingOrders.count === null ? "warning" : pendingOrders.count ? "danger" : "ok",
      href: "#ordering",
      actionLabel: "去处理订货",
    },
  ];
}

function renderPriority() {
  const items = priorityItems();
  const hasAlert = items.some((item) => item.level !== "ok");
  text("priorityStatus", hasAlert ? "需关注" : "正常");
  rows(
    "priorityRows",
    items,
    (item) => `<a class="priority-card-link ${item.level === "ok" ? "good-row" : "warn-row"}" href="${item.href || "#home"}"><span>${escapeHtml(item.type)}</span><strong>${escapeHtml(item.title)}</strong><em>${escapeHtml(item.detail)}</em></a>`
  );
  if (typeof renderHomeDashboard === "function") renderHomeDashboard();
}

async function loadDailyOrderPendingSummary() {
  try {
    const response = await fetch("/daily-order/api/admin/summary?status=pending&token=daily-order-admin", { cache: "no-store" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "订货后台读取失败");
    dailyOrderPendingSummary = {
      status: "ready",
      pending_count: Number(payload.stats?.pending_count ?? payload.stats?.order_count ?? (payload.orders || []).length),
      channel_count: (payload.channels || []).length,
    };
  } catch (error) {
    dailyOrderPendingSummary = { status: "failed", message: error.message };
  }
  renderPriority();
}

function renderAiAdvice() {
  const advice = data.ai_advice || {};
  if (Array.isArray(advice.rows) && advice.rows.length) {
    text("aiTrend", advice.trend || "待积累");
    text("aiAdviceSummary", advice.summary || "AI建议会优先处理自动化异常，再结合经营数据解释波动。");
    rows(
      "aiAdviceRows",
      advice.rows,
      (item) => {
        const cls = item.level === "需人工处理" || item.level === "建议" ? "warn-row" : "good-row";
        const detail = [item.reason, item.action].filter(Boolean).join("；");
        return `<div class="${cls}"><span>${escapeHtml(item.level || item.center || "建议")}</span><strong>${escapeHtml(item.title || "-")}</strong><em>${escapeHtml(compactText(detail || "-", 170))}</em></div>`;
      }
    );
    return;
  }
  const daily = data.daily || {};
  const stores = storeTotals(latestDailyRows(daily));
  const compare = yesterdayStoreMap(daily);
  const insights = stores
    .map((store) => {
      const previous = compare.get(store.store);
      const previousOrders = Number(previous?.orders?.previous ?? previous?.orders ?? previous?.total_orders ?? 0);
      const delta = previousOrders ? Number(store.orders || 0) - previousOrders : 0;
      const rate = previousOrders ? delta / previousOrders : 0;
      return { ...store, previousOrders, delta, rate };
    })
    .filter((item) => item.previousOrders)
    .sort((a, b) => Math.abs(b.rate) - Math.abs(a.rate));

  const totalOrders = stores.reduce((sum, item) => sum + Number(item.orders || 0), 0);
  const previousOrders = insights.reduce((sum, item) => sum + item.previousOrders, 0);
  const totalDelta = previousOrders ? totalOrders - previousOrders : 0;
  const trendText = previousOrders ? `${totalDelta >= 0 ? "上涨" : "下跌"} ${signedNumber(totalDelta)} 单` : "待积累";
  text("aiTrend", trendText);
  text(
    "aiAdviceSummary",
    previousOrders
      ? `按昨日同时段对比，整体单量${totalDelta >= 0 ? "上涨" : "下跌"}。优先查看波动最大的门店，再结合曝光、评价、余额和库存排查原因。`
      : "已有AI建议入口，待实时历史数据继续积累后，按天/周分析涨跌原因。"
  );
  rows(
    "aiAdviceRows",
    insights.slice(0, 5),
    (item) => {
      const action = item.delta < 0 ? "检查曝光、差评、库存和预算是否拖累" : "复盘高峰品类和推广设置，沉淀可复制动作";
      return `<div class="${item.delta < 0 ? "warn-row" : "good-row"}"><span>${escapeHtml(item.store)}</span><strong>${signedNumber(item.delta)} 单</strong><em>${action}</em></div>`;
    }
  );
}

function renderAnomalies() {
  const daily = data.daily || {};
  const dailyFocus = data.daily_focus || {};
  const latestDate = latestDailyDate(daily);
  const focusItems = dailyFocus.items || [];
  const anomalies = focusItems.length ? focusItems : groupedAnomalies(daily.focus_items || []);
  text("anomalyCount", `${anomalies.length} 家`);
  text("anomalyStatus", anomalies.length ? "需处理" : "正常");
  text("anomalySummary", dailyFocus.message || (anomalies.length ? `${latestDate || "最新日报"} 发现 ${anomalies.length} 家异常门店，优先处理高风险项。` : `${latestDate || "最新日报"} 暂无异常门店。`));
  rows(
    "anomalyRows",
    anomalies,
    (group) => {
      const issues = (group.issues || []).map((item) => item.title).filter(Boolean).join("；");
      const body = group.action || (group.issues || []).map((item) => item.body).filter(Boolean)[0] || "请打开日报查看详情。";
      const highText = group.high_count !== undefined ? `高 ${group.high_count || 0} / 中 ${group.medium_count || 0}` : `${(group.issues || []).length} 项异常`;
      return `<div class="warn-row"><span>${escapeHtml(group.store)}</span><strong>${escapeHtml(highText)}</strong><em>${escapeHtml(issues)}。${escapeHtml(body)}</em></div>`;
    }
  );
}

function renderReviews() {
  renderReviewPanel({
    daily: data.daily || {},
    reviewActions: data.review_actions || {},
    sectionId: "reviews",
    statusId: "reviewStatus",
    countId: "reviewCount",
    summaryId: "reviewSummary",
    commandRowsId: "reviewCommandRows",
    weeklyRowsId: "reviewWeeklyRows",
    rowsId: "reviewRows",
    emptyText: "等待评价数据。",
  });
}

function renderDirectDaily() {
  const directDaily = data.direct_daily || {};
  const stores = directDaily.store_summary || [];
  const records = directDaily.records || [];
  const latestDate = latestDailyDate(directDaily);
  const latestRecords = latestDailyRows(directDaily);
  const totalIncome = latestRecords.reduce((sum, item) => sum + Number(item.income || 0), 0);
  const totalOrders = latestRecords.reduce((sum, item) => sum + Number(item.orders || 0), 0);
  const storeRows = storeTotals(latestRecords).length ? storeTotals(latestRecords) : stores;

  text("directDailyStatus", latestRecords.length || stores.length ? "已同步" : "待同步");
  text("directDailyIncome", yuan(totalIncome || stores.reduce((sum, item) => sum + Number(item.total_income || 0), 0)));
  text(
    "directDailySummary",
    latestRecords.length
      ? `最新直营日报日期 ${latestDate || "-"}：总收入 ${yuan(totalIncome)}，总单量 ${num(totalOrders)} 单，覆盖 ${storeRows.length} 家门店。`
      : stores.length
        ? `直营店累计数据已接入，覆盖 ${stores.length} 家门店。`
        : "等待直营店日报数据。"
  );
  rows(
    "directDailyRows",
    storeRows,
    (item) => {
      const store = item.store || item.name || "-";
      const income = Number(item.income ?? item.total_income ?? 0);
      const orders = Number(item.orders ?? item.total_orders ?? 0);
      const detailParts = [];
      if (item.eleme_income || item.eleme_orders) detailParts.push(`饿了么 ${yuan(item.eleme_income || 0)} / ${num(item.eleme_orders || 0)} 单`);
      if (item.meituan_income || item.meituan_orders) detailParts.push(`美团 ${yuan(item.meituan_income || 0)} / ${num(item.meituan_orders || 0)} 单`);
      const fallback = (directDaily.fallback_notes || []).filter((r) => r.store === store);
      fallback.forEach((r) => detailParts.push(`${r.platform}：经营数据页兜底；新老客各自下单转化率未提供`));
      return `<div class="good-row"><span>${escapeHtml(store)}</span><strong>${yuan(income)} / ${num(orders)} 单</strong><em>${escapeHtml(detailParts.join("；") || "等待平台拆分")}</em></div>`;
    }
  );
}

function renderDirectReviews() {
  renderReviewPanel({
    daily: data.direct_daily || {},
    reviewActions: {},
    sectionId: "direct-reviews",
    statusId: "directReviewStatus",
    countId: "directReviewCount",
    summaryId: "directReviewSummary",
    commandRowsId: "directReviewCommandRows",
    weeklyRowsId: "",
    rowsId: "directReviewRows",
    emptyText: "等待直营店评价数据。",
  });
}

function renderPageReviews({ review, sectionId, statusId, countId, summaryId, commandRowsId, weeklyRowsId, rowsId }) {
  const entries = Object.entries(review.stores || {});
  const platforms = ["美团", "饿了么"];
  const label = (p) => p === "饿了么" ? "淘宝闪购" : p;
  const details = entries.flatMap(([store, item]) => platforms.map((p) => ({ store, platform: p, ...(item.platforms[p] || {}) })));
  const complete = details.filter((d) => d.status === "ready").length;
  const bad = entries.flatMap(([, item]) => item.bad_reviews || []);
  const pending = bad.filter((r) => !r.replied).length;
  text(statusId, review.status === "ready" ? "已核验" : complete ? "部分采集异常" : "采集待恢复");
  text(countId, `${bad.length} 条昨日差评${review.status === "ready" ? "" : "（已核验范围）"}`);
  text(summaryId, `${review.target_date} · 满意度 / 商品评价 1–3 星 · 已核验 ${complete}/${details.length} 个门店平台。${review.status === "ready" ? "" : "采集异常的平台不计作零差评。"}`);
  document.querySelector(`#${sectionId}`)?.classList.toggle("alert", pending > 0 || review.status !== "ready");
  rows(commandRowsId, [
    { name: "昨日差评", value: `${bad.length} 条`, note: "按评价发生日期归属" },
    { name: "昨日未回复", value: `${pending} 条`, note: "按平台实际回复状态" },
    { name: "近 7 天差评", value: `${entries.reduce((n, [, s]) => n + (s.recent_bad_reviews || []).length, 0)} 条`, note: `${review.start_date} 至 ${review.target_date}` },
    { name: "采集覆盖", value: `${complete}/${details.length}`, note: "异常或未检查不代表没有差评" },
  ], (r) => `<div><span>${escapeHtml(r.name)}</span><strong>${escapeHtml(r.value)}</strong><em>${escapeHtml(r.note)}</em></div>`);

  const container = document.getElementById(rowsId);
  if (!container) return;
  let ratingBox = document.getElementById(`${rowsId}Ratings`);
  if (!ratingBox) {
    ratingBox = document.createElement("div");
    ratingBox.id = `${rowsId}Ratings`;
    ratingBox.className = "review-score-box";
    container.before(ratingBox);
  }
  if (weeklyRowsId) document.getElementById(weeklyRowsId).replaceChildren();
  const scoreCell = (d) => {
    const value = d.current_rating;
    const hasRating = typeof value === "number" && Number.isFinite(value);
    const stale = d.rating_status !== "ready";
    const delta = typeof d.rating_delta === "number" ? ` · ${d.rating_delta > 0 ? "+" : ""}${d.rating_delta.toFixed(1)}` : " · 首次采集";
    const collected = String(d.rating_collected_at || "").slice(0, 16).replace("T", " ");
    const negatives = d.status === "ready" ? `昨日差评 ${d.negative_count} 条` : `昨日差评：${d.status === "stale" ? "数据过期" : "未完成采集"}`;
    return `<strong class="${stale ? "review-stale" : ""}">${hasRating ? value.toFixed(1) : "—"}</strong><small>${hasRating ? (stale ? "上次评分 · 本次未更新" : escapeHtml(delta)) : "评分未获取"}</small><small>${escapeHtml(collected || "等待采集")}</small><small>${escapeHtml(negatives)}</small>`;
  };
  ratingBox.innerHTML = `<h3>门店当前评分</h3><p class="review-source-note">取自平台评价页的门店总评分；各平台独立展示。变化对比上次采集日，首次采集不计算涨跌。</p><div class="review-score-scroll"><table class="review-score-table"><thead><tr><th>门店</th><th class="th-mt">美团</th><th class="th-el">淘宝闪购</th></tr></thead><tbody>${entries.map(([store, item]) => `<tr><th>${escapeHtml(store)}</th>${platforms.map((p) => `<td>${scoreCell(item.platforms[p] || {})}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;

  const filterId = `${rowsId}Filters`;
  let filters = document.getElementById(filterId);
  if (!filters) {
    filters = document.createElement("div"); filters.id = filterId; filters.className = "review-page-filters"; container.before(filters);
  }
  const previous = Array.from(filters.querySelectorAll("select")).map((x) => x.value);
  filters.innerHTML = `<label>评价日期<select aria-label="评价日期"><option value="yesterday">昨日 ${escapeHtml(review.target_date)}</option><option value="week">最近 7 天</option></select></label><label>平台<select aria-label="评价平台"><option value="">全部平台</option>${platforms.map((p) => `<option value="${p}">${label(p)}</option>`).join("")}</select></label><label>门店<select aria-label="评价门店"><option value="">全部门店</option>${entries.map(([s]) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("")}</select></label>`;
  const selects = [...filters.querySelectorAll("select")];
  selects.forEach((x, i) => { if ([...x.options].some((o) => o.value === previous[i])) x.value = previous[i]; });
  const render = () => {
    const [period, platform, store] = selects.map((s) => s.value);
    const relevant = details.filter((d) => (!platform || d.platform === platform) && (!store || d.store === store));
    const issues = relevant.filter((d) => d.status !== "ready");
    const reviews = entries.flatMap(([, s]) => period === "week" ? s.recent_bad_reviews || [] : s.bad_reviews || [])
      .filter((r) => (!platform || r.platform === platform) && (!store || r.store === store))
      .sort((a, b) => b.date.localeCompare(a.date) || a.store.localeCompare(b.store));
    container.innerHTML = `<p class="review-source-note">${period === "week" ? "最近 7 天" : "昨日"} · ${reviews.length} 条差评；${reviews.filter((r) => !r.replied).length} 条未回复。申诉成功或拦截的评价仍保留并标记。</p>` +
      (issues.length ? `<p class="review-coverage-warning">采集未完成：${issues.map((d) => escapeHtml(`${d.store} ${label(d.platform)}${d.message ? "（" + d.message + "）" : ""}`)).join("；")}。当前列表可能不完整。</p>` : "") +
      (reviews.length ? reviews.map((r) => `<article class="review-detail-card"><div><b>${escapeHtml(r.store)} · ${label(r.platform)}</b><span>${escapeHtml(r.date)} · ${r.rating} 星 · ${r.replied ? "已回复" : "未回复"}</span></div><p>${escapeHtml(r.content || "无文字评价")}</p>${r.appeal_status ? `<small>${escapeHtml(r.appeal_status)}</small>` : ""}</article>`).join("") : `<p class="review-source-note">${issues.length ? "已核验范围内暂无符合条件的差评，其余平台待完成采集。" : "所选范围已核验，无 1–3 星差评。"}</p>`);
  };
  selects.forEach((s) => s.onchange = render);
  render();
}

function renderReviewPanel({
  daily,
  reviewActions,
  sectionId,
  statusId,
  countId,
  summaryId,
  commandRowsId,
  weeklyRowsId,
  rowsId,
  emptyText,
}) {
  const review = daily.review_summary || {};
  if (review.source === "review_pages") {
    return renderPageReviews({ review, sectionId, statusId, countId, summaryId, commandRowsId, weeklyRowsId, rowsId });
  }
  const panelReviewActions = reviewActions || {};
  const actionSummary = panelReviewActions.summary || {};
  const weeklyRecap = panelReviewActions.weekly_recap || {};
  const weeklySummary = weeklyRecap.summary || {};
  const stores = Object.entries(review.stores || {}).map(([store, item]) => ({
    store,
    review_count: Number(item.review_count || 0),
    negative_count: Number(item.negative_count || 0),
    review_avg_rating: Number(item.review_avg_rating || item.avg_rating || 0),
    platforms: item.platforms || {},
    top_keywords: item.top_keywords || [],
    bad_review_examples: item.bad_review_examples || item.examples || [],
  }));
  const totalReviews = stores.reduce((sum, item) => sum + item.review_count, 0);
  const totalIssues = stores.reduce((sum, item) => sum + item.negative_count, 0);
  const pendingNegative = Number(actionSummary.negative_count || totalIssues || 0);
  const statusText = pendingNegative
    ? "待回复"
    : review.status === "ready"
      ? "已同步"
      : review.status === "stale"
        ? "旧数据"
        : "待同步";

  text(statusId, statusText);
  text(countId, `${num(totalIssues)} / ${num(totalReviews)} 条`);
  text(
    summaryId,
    stores.length
      ? `${review.used_date || review.target_date || "昨日"}：差评 ${num(totalIssues)} 条 / 总评价 ${num(totalReviews)} 条，覆盖 ${stores.length} 家门店。`
      : emptyText
  );
  document.querySelector(`#${sectionId}`)?.classList.toggle("alert", pendingNegative > 0);

  rows(
    commandRowsId,
    [
      {
        label: "昨日总评价",
        value: `${num(totalReviews)} 条`,
        detail: `覆盖 ${num(stores.length)} 家门店`,
        tone: "neutral",
      },
      {
        label: "昨日差评",
        value: `${num(totalIssues)} 条`,
        detail: `差评率 ${totalReviews ? ((totalIssues / totalReviews) * 100).toFixed(1) : "0.0"}%`,
        tone: totalIssues ? "warn" : "good",
      },
      {
        label: "待回复",
        value: `${num(pendingNegative)} 条`,
        detail: pendingNegative ? "优先处理有差评门店" : "暂无待回复差评",
        tone: pendingNegative ? "warn" : "good",
      },
      {
        label: "本周问题",
        value: `${num(weeklySummary.negative_count || actionSummary.weekly_negative_count || 0)} 条`,
        detail: `本周评价 ${num(weeklySummary.review_count || actionSummary.weekly_review_count || 0)} 条`,
        tone: Number(weeklySummary.negative_count || 0) ? "warn" : "good",
      },
    ],
    (item) => `<div class="${item.tone === "warn" ? "warn-row" : item.tone === "good" ? "good-row" : ""}"><span>${escapeHtml(item.label)}</span><strong>${escapeHtml(item.value)}</strong><em>${escapeHtml(item.detail)}</em></div>`
  );

  if (weeklyRowsId) {
    const weeklyStores = (weeklyRecap.stores || []).slice(0, 3);
    const weeklyIssues = (weeklyRecap.issue_types || []).slice(0, 3);
    rows(
      weeklyRowsId,
      [
        {
          label: "重点门店",
          value: weeklyStores.length ? weeklyStores.map((item) => `${item.store} ${num(item.negative_count)} 条`).join(" / ") : "暂无",
          detail: weeklyStores.length ? weeklyStores.map((item) => `${item.store} 问题率 ${(Number(item.negative_rate || 0) * 100).toFixed(1)}%，均分 ${Number(item.avg_rating || 0).toFixed(2)}`).join("；") : "本周暂无明显差评集中门店。",
          className: weeklyStores.some((item) => Number(item.negative_count || 0)) ? "warn-row" : "good-row",
        },
        {
          label: "高频问题",
          value: weeklyIssues.length ? weeklyIssues.map((item) => `${item.issue_type} ${num(item.count)}`).join(" / ") : "暂无",
          detail: (weeklyRecap.actions || []).slice(0, 2).join("；") || weeklyRecap.next_action || "继续观察差评、评分和同类问题复发。",
          className: weeklyIssues.length ? "warn-row" : "good-row",
        },
      ],
      (item) => `<div class="${item.className}"><span>${escapeHtml(item.label)}</span><strong>${escapeHtml(item.value)}</strong><em>${escapeHtml(item.detail)}</em></div>`
    );
  }

  rows(
    rowsId,
    stores
      .slice()
      .sort((a, b) => Number(b.negative_count || 0) - Number(a.negative_count || 0) || Number(b.review_count || 0) - Number(a.review_count || 0)),
    (item) => {
      const keywords = item.top_keywords.length ? item.top_keywords.join("、") : "无集中关键词";
      const badReviews = item.bad_review_examples
        .filter(Boolean)
        .map((content, index) => `<span class="bad-review">${index + 1}. ${escapeHtml(content)}</span>`)
        .join("");
      const badReviewText = badReviews ? `<br><b class="bad-review-title">差评内容</b>${badReviews}` : "";
      const platformText = ["美团", "饿了么"]
        .map((platform) => {
          const detail = item.platforms[platform] || {};
          const count = Number(detail.review_count || 0);
          const negative = Number(detail.negative_count || 0);
          const rating = Number(detail.review_avg_rating || detail.avg_rating || 0);
          return `${platform} ${count} 条 / 差评 ${negative} / 评价均分 ${rating ? rating.toFixed(2) : "-"}`;
        })
        .join("；");
      const cls = item.negative_count ? "warn-row" : "good-row";
      return `<div class="${cls}"><span>${escapeHtml(item.store)}</span><strong>${item.negative_count}/${item.review_count} 条</strong><em>${escapeHtml(platformText)}<br>合计评价均分 ${item.review_avg_rating.toFixed(2)} · ${escapeHtml(keywords)}${badReviewText}</em></div>`;
    }
  );
}

function isReliableBalance(item) {
  if (item.balance === null || item.balance === undefined || item.balance === "") return false;
  const balance = Number(item.balance);
  if (!Number.isFinite(balance)) return false;
  if (balance !== 0) return true;
  if (item.confirmed_zero === true) return true;
  if (/接口读取|api/i.test(String(item.source || ""))) return true;
  if (item.api_seen === true || item.account_response_url) return true;
  return false;
}

function balanceValue(item) {
  return isReliableBalance(item) ? Number(item.balance) : null;
}

function balanceDisplay(item) {
  const value = balanceValue(item);
  return value === null ? "未确认" : yuan(value);
}

function renderBalances() {
  const balances = data.balances || {};
  const promoBalanceStatus = freshPromoBalanceStatus(balances, data.promo_balance_status || {});
  const summary = promoBalanceStatus.summary || balances.summary || {};
  const evidenceSync = promoBalanceStatus.evidence_sync || {};
  const threshold = Number(summary.warning_threshold || balances.threshold || 200);
  if (summary.source_is_stale) {
    text("metricWarnings", "待复查");
    text("metricLowest", "余额已过期，待复查");
    text("balanceWarningCount", "待复查");
    text("balanceStatus", "待复查");
    text("balanceSummary", `${promoBalanceStatus.message} 上次采集：${promoBalanceStatus.source_generated_at || "无"}。`);
    cls("balanceMetricCard", "alert", true);
    document.querySelector("#balances")?.classList.toggle("alert", true);
    document.querySelector("#metricLowest")?.classList.toggle("danger", true);
    const history = (balances.items || []).map(item => `<div class="warn-row"><span>${escapeHtml(item.platform || "-")} · ${escapeHtml(shortStore(item.store_name))}</span><strong>${escapeHtml(balanceDisplay(item))}</strong><em>历史采集值 · ${escapeHtml(balances.generated_at || "-")} · 当前余额需复核</em></div>`).join("");
    html("balanceRows", '<div class="warn-row"><span>今日待采集</span><strong>当前低余额情况未知</strong><em>上次结果保留供查看，不作为当前余额。</em></div>' + history);
    return;
  }
  const allBalanceItems = balances.items || [];
  const reliableItems = allBalanceItems.filter((item) => balanceValue(item) !== null);
  const unconfirmedItems = promoBalanceStatus.unconfirmed_balance_items || allBalanceItems.filter((item) => balanceValue(item) === null);
  const warnings = promoBalanceStatus.low_balance_items || reliableItems.filter((item) => Number(item.balance || 0) < threshold);
  const platformFailures = (promoBalanceStatus.platforms || []).filter((item) => item.status === "failed");
  const platformFailureCount = Number(summary.platform_failure_count || platformFailures.length || 0);
  const lowBalanceCount = Number(summary.low_balance_count ?? warnings.length);
  const unconfirmedCount = Number(summary.balance_unconfirmed_count ?? unconfirmedItems.length);
  const skipped = promoBalanceStatus.balance_collection_skipped || [];
  const skippedText = skipped.length
    ? `用户暂停巡检：${skipped.map((item) => `${item.platform} · ${item.store_name}`).join("、")}，等待通知恢复。`
    : "";
  const lowestReliable = reliableItems.length ? Math.min(...reliableItems.map((item) => Number(item.balance || 0))) : null;
  const needsAttention = platformFailureCount > 0 || lowBalanceCount > 0;
  const statusText = platformFailureCount ? "巡检失败" : "今日巡检已采集";
  text("metricWarnings", `${lowBalanceCount} 个`);
  text("metricLowest", `采集时最低 ${lowestReliable === null ? "未确认" : yuan(lowestReliable)} · ${reliableItems.length}/${allBalanceItems.length} 条可靠`);
  text("balanceWarningCount", `${lowBalanceCount} 个`);
  text(
    "balanceSummary",
    `今日巡检快照：${promoBalanceStatus.source_generated_at || balances.generated_at || "-"}，平台失败 ${platformFailureCount} 个，采集时低余额 ${lowBalanceCount} 个，余额未确认 ${unconfirmedCount} 个，阈值 ${yuan(threshold)}。${skippedText}结果当天保留，不代表实时余额；充值前请核对平台当前余额。`
  );
  text("balanceStatus", statusText);
  cls("balanceMetricCard", "alert", needsAttention);
  document.querySelector("#balances")?.classList.toggle("alert", needsAttention);
  document.querySelector("#metricLowest")?.classList.toggle("danger", needsAttention);
  rows(
    "balanceRows",
    [
      ...platformFailures.map((item) => ({ ...item, kind: "platform_failure" })),
      ...warnings.slice(0, 6).map((item) => ({ ...item, kind: "low_balance" })),
      ...unconfirmedItems.slice(0, 6).map((item) => ({ ...item, kind: "unconfirmed_balance" })),
    ],
    (item) => {
      if (item.kind !== "platform_failure") {
        const value = balanceValue(item);
        const gap = value === null ? 0 : Math.max(0, threshold - value);
        const detail = value === null ? `采集未确认 · 来源 ${item.source || "-"} · 请重跑余额巡检` : `采集时余额 · 阈值 ${yuan(threshold)} · 当时差额 ${yuan(gap)} · 充值前复核`;
        return `<div class="${value === null || value < threshold ? "warn-row" : "good-row"}"><span>${escapeHtml(item.platform)} · ${escapeHtml(shortStore(item.store_name))}</span><strong>${escapeHtml(balanceDisplay(item))}</strong><em>${escapeHtml(detail)}</em></div>`;
      }
      const recovery = item.recovery || {};
      const steps = (recovery.steps || []).slice(0, 2).join("；");
      const evidence = item.evidence || [];
      const evidenceText = evidence.length ? `证据：${evidence.slice(0, 2).map((entry) => `${entry.kind || "file"} ${entry.path}`).join("；")}` : "";
      const detail = [recovery.summary || item.human_action || item.message || "先处理平台状态", steps, recovery.verify_command ? `复查：${recovery.verify_command}` : "", evidenceText].filter(Boolean).join(" · ");
      return `<div class="warn-row"><span>${escapeHtml(item.platform)} · 巡检失败</span><strong>${escapeHtml(recovery.title || item.failure_type || "需处理")}</strong><em>${escapeHtml(detail)}</em></div>`;
    }
  );
}

function budgetStoreNames(budget, saved) {
  const names = new Set();
  ["eleme_lunch", "eleme_dinner", "meituan_lunch", "meituan_dinner"].forEach((key) => {
    (budget[key] || []).forEach((item) => names.add(canonicalStoreName(item.sourceStore || item.store)));
  });
  Object.keys(saved.stores || {}).forEach((name) => names.add(canonicalStoreName(name)));
  return [...names].filter(Boolean).sort((a, b) => a.localeCompare(b, "zh-CN"));
}

function platformBudget(saved, store, platform, field) {
  const direct = saved.stores?.[store]?.[platform] || {};
  if (direct[field]) return Number(direct[field] || 0);
  const aliasKey = Object.keys(saved.stores || {}).find((name) => canonicalStoreName(name) === store);
  return Number((saved.stores?.[aliasKey]?.[platform] || {})[field] || 0);
}

function platformBudgetStores(budget, saved, platform) {
  const names = new Set();
  const keys = platform === "饿了么" ? ["eleme_lunch", "eleme_dinner"] : ["meituan_lunch", "meituan_dinner"];
  keys.forEach((key) => {
    (budget[key] || []).forEach((item) => names.add(canonicalStoreName(item.sourceStore || item.store)));
  });
  Object.entries(saved.stores || {}).forEach(([name, cfg]) => {
    if (cfg?.[platform]) names.add(canonicalStoreName(name));
  });
  return [...names].filter(Boolean).sort((a, b) => a.localeCompare(b, "zh-CN"));
}

function applyBudgetOverrides(payload, refreshedAt = "") {
  const overrides = payload?.data || payload;
  if (!overrides || typeof overrides !== "object") return false;
  data.budget = data.budget || {};
  data.budget.overrides = overrides;
  if (refreshedAt) data.budget.overrides_refreshed_at = refreshedAt;
  return true;
}

async function hydrateBudgetOverrides() {
  if (budgetOverridesFetchStarted) return;
  budgetOverridesFetchStarted = true;
  try {
    const response = await fetch(PROMO_BUDGET_OVERRIDES_URL, { cache: "no-store" });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "预算配置读取失败");
    if (applyBudgetOverrides(payload, new Date().toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false }))) {
      renderBudget();
    }
  } catch (error) {
    data.budget = data.budget || {};
    data.budget.overrides_load_error = error.message || "预算配置读取失败";
    renderBudget();
  }
}

function renderLongxiaEditor(config, sync) {
  if (!config) return '';
  window.longxiaDraft = JSON.parse(JSON.stringify(config));
  return `<section class="budget-platform-section" id="longxiaEditor"><h3>美团 · 龙虾门店模板</h3>
  <p>上午设置午餐上限；下午设置全天累计上限；17:00 恢复本规则暂停的推广。全天预算每日相同，六段比例统一计算。</p>
  <div class="budget-edit-row"><label>选择门店<select id="longxiaStore">${config.stores.map(r=>`<option value="${escapeHtml(r.profileId)}">${escapeHtml(r.name)}</option>`).join('')}</select></label><label>选择模板<select id="longxiaTemplate"></select></label><label>全天预算（元）<input id="longxiaDaily" type="number" min="1" max="9999" step="1"></label></div>
  <div id="longxiaAmounts"></div><p id="longxiaSyncStatus">${escapeHtml(longxiaSyncText(config,sync))}</p>
  <details><summary>管理分时模板（修改后同步所有引用门店）</summary><div id="longxiaTemplateFields"></div></details>
  <p>点击下方“保存”发布当前设置。云端保存与 Mac mini 接收分开确认；预算任务在午晚设置窗口执行。</p></section>`;
}
function longxiaSyncText(c,s){return s&&c&&s.revision===c.revision&&s.status==='applied'?'Mac mini 已接收此版本；平台实际预算以执行回读为准':s&&c&&s.revision===c.revision?s.message||'等待 Mac mini 接收':'等待 Mac mini 接收此版本';}
function bindLongxiaEditor(){
 const draft=window.longxiaDraft,store=document.querySelector('#longxiaStore');if(!draft||!store)return;
 const select=document.querySelector('#longxiaTemplate'),daily=document.querySelector('#longxiaDaily');
 const row=()=>draft.stores.find(r=>r.profileId===store.value);
 const show=()=>{const r=row();select.innerHTML=draft.templates.map(t=>`<option value="${escapeHtml(t.id)}">${escapeHtml(t.name)}</option>`).join('');select.value=r.templateId;daily.value=r.dailyBudget/100;showTemplate();};
 const showTemplate=()=>{const r=row(),t=draft.templates.find(t=>t.id===r.templateId);const amounts=t.shares.map(s=>Math.floor(r.dailyBudget*s/10000)),order=t.shares.map((s,i)=>({i,remainder:r.dailyBudget*s%10000})).sort((a,b)=>b.remainder-a.remainder||a.i-b.i);for(let i=0,left=r.dailyBudget-amounts.reduce((a,b)=>a+b,0);i<left;i++)amounts[order[i].i]++;
 const labels=['10:30–11:00','11:00–12:00','12:00–12:30','17:00–18:00','18:00–19:00','19:00–20:00'];
 document.querySelector('#longxiaAmounts').innerHTML=`<p><strong>午餐上限 ¥${(amounts.slice(0,3).reduce((a,b)=>a+b,0)/100).toFixed(2)}</strong> · 晚餐新增 ¥${(amounts.slice(3).reduce((a,b)=>a+b,0)/100).toFixed(2)} · 全天累计上限 ¥${(r.dailyBudget/100).toFixed(2)}</p><div class="longxia-periods">${labels.map((label,i)=>`<article><strong>${label}</strong><p>${t.shares[i]/100}% · ¥${(amounts[i]/100).toFixed(2)}</p></article>`).join('')}</div>`;
 document.querySelector('#longxiaTemplateFields').innerHTML=`<label>模板名称<input data-lx="name" value="${escapeHtml(t.name)}" maxlength="40"></label><div class="longxia-periods">${labels.map((label,i)=>`<label>${label}（%）<input data-share="${i}" type="number" min="0" max="100" step="0.01" value="${t.shares[i]/100}"></label>`).join('')}</div><label>最低出价（元）<input data-lx="minBid" type="number" step="0.10" value="${t.minBid/100}"></label><label>最高出价（元）<input data-lx="maxBid" type="number" step="0.10" value="${t.maxBid/100}"></label><p>六段比例合计须为 100%；换算后的午餐上限须为整元。</p>`;
 document.querySelectorAll('#longxiaTemplateFields input').forEach(input=>input.onchange=()=>{if(input.dataset.share!==undefined)t.shares[Number(input.dataset.share)]=Math.round(Number(input.value)*100);else t[input.dataset.lx]=input.dataset.lx==='name'?input.value:Math.round(Number(input.value)*100);showTemplate();});
 };
 store.onchange=show;select.onchange=()=>{row().templateId=select.value;showTemplate();};daily.onchange=()=>{row().dailyBudget=Math.round(Number(daily.value)*100);showTemplate();};show();
}

const budgetDays = { weekday: "工作日", weekend: "周末/节假日" };
const budgetPlatforms = ["美团", "饿了么"];
const budgetPeriods = ["10:30–11:00", "11:00–12:00", "12:00–12:30", "17:00–18:00", "18:00–19:00", "19:00–20:00"];

function budgetDayAmounts(value, template) {
  if (!template) return { amounts: [], lunch: value.lunchBudget, dinner: value.dailyBudget - value.lunchBudget };
  const total = value.dailyBudget / 100;
  const amounts = template.shares.map(share => Math.floor(total * share / 10000));
  const remainderOrder = template.shares.map((share, index) => ({ index, remainder: total * share % 10000 }))
    .sort((a, b) => b.remainder - a.remainder || a.index - b.index);
  const remaining = total - amounts.reduce((sum, amount) => sum + amount, 0);
  for (const { index } of remainderOrder.slice(0, remaining)) amounts[index]++;
  const cents = amounts.map(amount => amount * 100);
  const lunch = cents.slice(0, 3).reduce((sum, amount) => sum + amount, 0);
  return { amounts: cents, lunch, dinner: value.dailyBudget - lunch };
}

function renderBudgetEditor(budget, saved) {
  const form = document.querySelector("#budgetEditor");
  const fields = document.querySelector("#budgetEditorRows");
  const button = document.querySelector("#budgetSaveButton");
  const status = document.querySelector("#budgetSaveStatus");
  if (!form || !fields || !button || !status) return;

  button.disabled = true;
  fields.disabled = !budget.overrides_refreshed_at;
  if (!saved.budgetSettings || !saved.longxia) {
    fields.innerHTML = "<p>正在读取门店预算…</p>";
    return;
  }
  const draft = JSON.parse(JSON.stringify(saved.budgetSettings));
  const templateChoices = saved.longxia.templates.map(template =>
    `<option value="${escapeHtml(template.id)}">${escapeHtml(template.name)}</option>`).join("");
  const managedStores = new Set(saved.longxia.stores.map(row => row.sourceStore));
  const columns = budgetPlatforms.flatMap(platform => Object.entries(budgetDays).map(([day, label]) => ({ platform, day, label })));
  const columnTone = platform => platform === "美团" ? "budget-mt" : "budget-el";
  const dirtyCells = new Set();

  fields.innerHTML = `
    <div class="budget-totals-overview" tabindex="0" role="region" aria-label="全店单日总预算">
      <table>
        <colgroup><col></colgroup><colgroup span="2"></colgroup><colgroup span="2"></colgroup>
        <thead>
          <tr><th scope="col" rowspan="2">门店</th>${budgetPlatforms.map(platform => `<th scope="colgroup" class="${columnTone(platform)}" colspan="2">${platform}</th>`).join("")}</tr>
          <tr>${columns.map(({ platform, day, label }) => `<th scope="col" class="${columnTone(platform)} ${day}">${label}</th>`).join("")}</tr>
        </thead>
        <tbody>${draft.entries.map(row => `
          <tr><th scope="row">${escapeHtml(row.name)}</th>${columns.map(({ platform, day, label }) => {
            const context = escapeHtml(`${row.name} · ${platform} · ${label}`);
            const fallback = platform === "美团" && managedStores.has(row.sourceStore) ? "" : '<option value="">沿用原午晚比例</option>';
            return `<td class="${columnTone(platform)} ${day}" data-period="${platform} · ${label}">
              <div class="budget-cell-fields">
                <input type="number" required min="2" max="9999" step="1" inputmode="numeric" aria-label="${context}预算（元）">
                <select aria-label="${context}分时模板">${fallback}${templateChoices}</select>
              </div>
              <details class="budget-cell-preview"><summary>分时预览</summary><div></div></details>
            </td>`;
          }).join("")}</tr>`).join("")}</tbody>
      </table>
    </div>`;

  const syncStatus = document.querySelector("#longxiaSyncStatus");
  if (syncStatus) syncStatus.textContent = longxiaSyncText(saved.longxia, saved.longxiaSync);

  [...fields.querySelectorAll("tbody tr")].forEach((tableRow, rowIndex) => {
    const row = draft.entries[rowIndex];
    const cells = columns.map(({ platform, day }, columnIndex) => {
      const value = row.platforms[platform][day];
      const original = saved.budgetSettings.entries[rowIndex].platforms[platform][day];
      const cell = tableRow.cells[columnIndex + 1];
      const input = cell.querySelector("input");
      const select = cell.querySelector("select");
      const preview = cell.querySelector(".budget-cell-preview div");
      input.value = value.dailyBudget / 100;
      select.value = value.templateId || "";

      const update = () => {
        const inheritedTemplate = platform === "饿了么" ? row.platforms["美团"][day].templateId : null;
        if (select.options[0].value === "") {
          select.options[0].textContent = inheritedTemplate ? "沿用美团模板" : "沿用原午晚比例";
        }
        input.setCustomValidity("");
        value.templateId = select.value || null;
        value.dailyBudget = input.valueAsNumber * 100;

        if (!input.validity.valid) {
          preview.textContent = "请输入 2–9999 元的整数。";
        } else {
          const template = saved.longxia.templates.find(item => item.id === (value.templateId || inheritedTemplate));
          value.lunchBudget = Math.max(100, Math.min(value.dailyBudget - 100,
            Math.round(original.lunchBudget * value.dailyBudget / original.dailyBudget / 100) * 100));
          const { amounts, lunch, dinner } = budgetDayAmounts(value, template);
          if (lunch < 100 || dinner < 100) {
            input.setCustomValidity("该模板的午餐和晚餐预算都须至少为 1 元，请调整总预算或更换模板。");
            preview.textContent = input.validationMessage;
          } else {
            value.lunchBudget = lunch;
            preview.innerHTML = `<p>午餐上限 ${biddingMoney(lunch)}<br>晚餐新增 ${biddingMoney(dinner)}<br>下午累计 ${biddingMoney(value.dailyBudget)}</p>${
              amounts.length ? `<dl>${budgetPeriods.map((period, index) => `<dt>${period}</dt><dd>${biddingMoney(amounts[index])}</dd>`).join("")}</dl>` : ""
            }`;
          }
        }

        const changed = value.dailyBudget !== original.dailyBudget || value.templateId !== original.templateId;
        cell.classList.toggle("budget-cell-dirty", changed);
        if (changed) dirtyCells.add(cell);
        else dirtyCells.delete(cell);
      };
      return { cell, day, update };
    });

    for (const { cell, day, update } of cells) {
      update();
      cell.addEventListener("input", () => {
        for (const matching of cells.filter(item => item.day === day)) matching.update();
        button.disabled = fields.disabled || !dirtyCells.size;
        status.className = "save-status";
        status.textContent = "";
      });
    }
  });

  form.onsubmit = event => {
    event.preventDefault();
    if (fields.disabled || !dirtyCells.size || !form.reportValidity()) return;
    saveBudgetEditor(saved, draft, fields, button, status);
  };
}

// Rebase only edited cells. Keep the server's bid limits, calendar and revisions.
function mergeBudgetDraft(saved, draft, latest) {
  if (!latest?.longxia?.revision || !latest.budgetSettings?.revision) {
    throw new Error("无法确认最新配置，已保留输入，请稍后重试。");
  }
  const rows = new Map(latest.budgetSettings.entries.map(r => [r.sourceStore, r]));
  const shares = (config, id) => JSON.stringify(config.longxia.templates.find(t => t.id === id)?.shares);
  for (const row of draft.entries) {
    const original = saved.budgetSettings.entries.find(r => r.sourceStore === row.sourceStore);
    const remote = rows.get(row.sourceStore);
    if (!remote || remote.name !== original.name) throw new Error("门店清单已变化，请核对后刷新。");
    for (const day of Object.keys(budgetDays)) {
      const before = budgetPlatforms.map(p => original.platforms[p][day]);
      const edits = budgetPlatforms.map(p => row.platforms[p][day]);
      const current = budgetPlatforms.map(p => remote.platforms[p][day]);
      for (const [i, platform] of budgetPlatforms.entries()) {
        const a = before[i], b = edits[i], c = current[i];
        if (a.dailyBudget === b.dailyBudget && a.templateId === b.templateId) continue;
        const label = row.name + " " + platform + " " + budgetDays[day];
        if (c.dailyBudget !== a.dailyBudget || c.templateId !== a.templateId || c.lunchBudget !== a.lunchBudget) {
          throw new Error(label + "已更新，云端 " + c.dailyBudget / 100 + " 元，输入 " + b.dailyBudget / 100 + " 元。请核对金额和模板后刷新重填。");
        }
        const id = b.templateId || edits[0].templateId;
        if ((id && (!shares(latest,id) || shares(saved,id) !== shares(latest,id))) ||
            (!b.templateId && current[0].templateId !== before[0].templateId)) {
          throw new Error(label + "的分时比例已变化，请刷新核对后重填。");
        }
        remote.platforms[platform][day] = { ...c, dailyBudget:b.dailyBudget, templateId:b.templateId, lunchBudget:b.lunchBudget };
      }
    }
  }
  return latest;
}

async function saveBudgetEditor(saved, draft, fields, button, status) {
  fields.disabled = true;
  button.disabled = true;
  button.textContent = "保存中…";
  status.className = "save-status pending";
  status.textContent = "正在同步云端预算配置。";
  try {
    const post = config => fetch(PROMO_BUDGET_OVERRIDES_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    let response = await post({ ...saved, budgetSettings:draft });
    if (response.status === 409) {
      status.textContent = "云端有更新，正在核对修改项…";
      const fresh = await fetch(PROMO_BUDGET_OVERRIDES_URL, { cache:"no-store" });
      if (!fresh.ok) throw new Error("读取最新配置失败，输入已保留。");
      response = await post(mergeBudgetDraft(saved, draft, await fresh.json()));
      if (response.status === 409) throw new Error("配置再次更新，输入已保留，请重新点击保存。");
    }
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "保存失败");
    applyBudgetOverrides(payload, new Date().toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false }));
    renderBudget();
    status.className = "save-status success";
    status.textContent = "已保存到云端。平台预算按午晚餐任务执行结果更新。";
  } catch (error) {
    status.className = "save-status error";
    status.textContent = `保存失败：${error.message || "请稍后重试"}`;
    fields.disabled = false;
    button.disabled = false;
  } finally {
    button.textContent = "保存并同步";
  }
}

function renderBudget() {
  const budget = data.budget || {};
  const retry = data.promo_budget_retry || {};
  const summary = budget.summary || {};
  const retrySummary = retry.summary || {};
  const saved = budget.overrides || {};
  const eleme = budget.eleme_lunch || [];
  const meituan = budget.meituan_lunch || [];
  text("metricBudget", `${summary.total_initial_budget_items || eleme.length + meituan.length} 项`);
  text("metricBudgetMeta", `饿了么 ${eleme.length} 自动 · 美团 ${meituan.length} 自动`);
  text("budgetCount", saved.budgetSettings ? `${saved.budgetSettings.entries.length} 家门店 · 2 个平台` : `${eleme.length + meituan.length} 项`);
  const affectedByLatestRun = retrySummary.affected_by_latest_run_count || 0;
  const retryGuide = (retry.repair_guides || [])[0] || {};
  const retryGuideStep = (retryGuide.checklist || [])[0] || "";
  const retryText = retry.status === "ready" ? `门店级重试：${retrySummary.safe_retry_count || 0} 项可重试，${retrySummary.manual_count || 0} 项需人工${affectedByLatestRun ? `，最近执行影响 ${affectedByLatestRun} 项` : ""}${retryGuide.title ? `，修复向导 ${retrySummary.repair_guide_count || (retry.repair_guides || []).length} 个` : ""}。` : "门店级重试策略待生成。";
  const configReadAt = budget.overrides_refreshed_at || budget.generated_at || "-";
  const loadErrorText = budget.overrides_load_error ? `云端预算实时读取失败：${budget.overrides_load_error}。` : "";
  text("budgetSummary", `云端预算配置读取时间：${configReadAt}。${loadErrorText}${retryText}`);
  renderBudgetEditor(budget, saved);
  hydrateBudgetOverrides();
  rows(
    "budgetRows",
    budgetStoreNames(budget, saved),
    (store) => {
      const cfg = saved.stores?.[store] || {};
      const managed = saved.longxia?.stores.find(r => canonicalStoreName(r.sourceStore) === canonicalStoreName(store));
      const detail = ["饿了么", "美团"].map((platform) => {
        const item = cfg[platform] || {};
        if (platform === "美团" && managed) return `美团：午餐上限 ${yuan(item.lunchBudget)} / 晚餐新增 ${yuan(item.dinnerBudget - item.lunchBudget)} / 全天累计上限 ${yuan(item.dinnerBudget)}`;
        const parts = [
          item.lunchBudget ? `工作日午 ${yuan(item.lunchBudget)}` : "",
          item.dinnerBudget ? `工作日晚 ${yuan(item.dinnerBudget)}` : "",
          item.weekendLunchBudget ? `周末午 ${yuan(item.weekendLunchBudget)}` : "",
          item.weekendDinnerBudget ? `周末晚 ${yuan(item.weekendDinnerBudget)}` : "",
        ].filter(Boolean).join(" / ");
        return parts ? `${platform}：${parts}` : "";
      }).filter(Boolean).join("；");
      return `<div class="${detail ? "good-row" : "warn-row"}"><span>${escapeHtml(shortStore(store))}</span><strong>${detail ? "已保存" : "未配置"}</strong><em>${escapeHtml(detail || "云端暂无该门店预算配置")}</em></div>`;
    }
  );
  const retryRows = retry.status === "ready"
    ? [
        ...(affectedByLatestRun || retry.latest_run?.status ? [{ label: "最近执行影响", value: `${affectedByLatestRun || 0} 项`, detail: retry.latest_run?.failure_type || retry.latest_run?.status || "无" }] : []),
        ...(retryGuide.title ? [{ label: "修复向导", value: `${retrySummary.repair_guide_count || (retry.repair_guides || []).length} 个`, detail: `${retryGuide.title}：${retryGuideStep}` }] : []),
        { label: "可安全重试", value: `${retrySummary.safe_retry_count || 0} 项`, detail: "仅超时/普通执行失败" },
        { label: "需人工处理", value: `${retrySummary.manual_count || 0} 项`, detail: "登录/权限/页面/映射/预算安全" },
      ]
    : [{ label: "重试策略", value: "待生成", detail: "先生成预算预览" }];
  rows(
    "budgetRetryRows",
    retryRows,
    (item) => `<div class="${(item.label === "需人工处理" || item.label === "最近执行影响") && Number.parseInt(item.value, 10) ? "warn-row" : "good-row"}"><span>${escapeHtml(item.label)}</span><strong>${escapeHtml(item.value)}</strong><em>${escapeHtml(item.detail)}</em></div>`
  );
}

let biddingSnapshot = null, biddingFetchBusy = false, biddingFetchError = '', biddingLogStore = '';
const biddingMoney = n => Number.isSafeInteger(n) ? `¥${(n / 100).toFixed(2)}` : '—';
const biddingTime = n => Number.isFinite(n) ? new Date(n).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}) : '尚未采集';
const biddingStatusLabels = {queue_wait:'账号排队中',inspection_paused:'本店巡检暂停',pending:'保存待核对',error:'需要处理',lunch_paused:'午餐达标停投',promotion_paused:'推广已暂停',running:'巡检中',stopped:'巡检未启动'};
function renderBidding() {
  const s = biddingSnapshot, available = !!s?.available;
  const online = available && s.online && Date.now() - s.generatedAt <= 90000 && !biddingFetchError;
  text('biddingStatus', biddingFetchError ? '看板连接异常' : !available ? '等待回传' : online ? 'Mac mini 在线' : '回传已过期');
  const badge = document.querySelector('#biddingStatus');
  if (badge) badge.className = `tag ${online ? 'good' : 'planning'}`;
  text('biddingCount', available ? `${s.summary.storeCount} 家门店 · ${s.on ? s.readOnly ? '只读巡检' : '真实调价' : '巡检已停止'}` : '龙虾店长 · 门店总览');
  text('biddingSummary', biddingFetchError || (!available ? s?.message || '正在连接 Mac mini…' : `${online ? 'Mac mini 正常回传' : '回传已过期，以下为最后一次状态'} · 状态时间 ${biddingTime(s.generatedAt)}。看板每 15 秒刷新；消耗与出价以各店回读时间为准，午餐达标后等待晚餐期间保留最后读数。`));
  document.querySelector('#bidding')?.classList.toggle('alert', !!available && (!online || s.summary.errors > 0));
  const root = document.querySelector('#biddingRows');
  if (!root) return;
  if (!available) { root.innerHTML = '<div class="fleet-empty">等待 Mac mini 回传真实门店数据</div>'; return; }
  const current = s.stores.find(x => x.id === s.current)?.name;
  root.innerHTML = `<div class="remote-fleet-stats">
    <article><span>已配置 / 已绑定</span><strong>${s.summary.storeCount} / ${s.summary.boundCount}</strong><small>龙虾店长同一份门店清单</small></article>
    <article><span>今日已花 · 有效读数</span><strong>${biddingMoney(s.summary.spend)}</strong><small>${s.summary.coverage} / ${s.summary.storeCount} 家有今日回读</small></article>
    <article><span>巡检状态</span><strong>${s.on ? s.readOnly ? '只读巡检' : '真实调价中' : '已停止'}</strong><small>${escapeHtml(s.busy ? `正在检查：${current || '门店'}` : '逐店检查；通常每店 5 分钟')}</small></article>
    <article><span>需处理 / 午餐达标停投</span><strong>${s.summary.errors + s.summary.inspectionPaused} / ${s.summary.lunchPaused}</strong><small>午餐达标停投按规则于 17:00 恢复</small></article>
  </div><div class="remote-fleet-toolbar"><h3>门店与分时模板</h3><a href="#budget">修改门店预算 / 模板 →</a></div>
  <div class="remote-fleet-table-wrap"><table class="remote-fleet-table"><thead><tr><th>门店 / 身份</th><th>预算 / 已花</th><th>模板 / 授权范围</th><th>最近回读出价</th><th>当前结果</th></tr></thead><tbody>
    ${s.stores.map(x => `<tr class="fleet-row-${escapeHtml(x.status)}">
      <td data-label="门店"><strong>${escapeHtml(x.name)}</strong><small>${escapeHtml(x.storeName || (x.bound ? '身份已绑定' : '尚未绑定'))}</small><small>${x.accountType === 'chain' ? '连锁账号' : '独立账号'}</small></td>
      <td data-label="预算与消耗"><strong>${biddingMoney(x.spend)} 已花</strong><small>平台当前上限 ${biddingMoney(x.platformBudget)}</small><small>全天 ${biddingMoney(x.dailyBudget)} · 午餐 ${biddingMoney(x.lunchBudget)} · 晚餐新增 ${biddingMoney(x.dinnerBudget)}</small><small>当前累计目标 ${biddingMoney(x.expected)} · 已花−目标 ${x.gap === null ? '暂无可比读数' : `${x.gap >= 0 ? '+' : '−'}${biddingMoney(Math.abs(x.gap))}`}</small></td>
      <td data-label="模板"><strong>${escapeHtml(x.templateName || '未配置模板')}</strong><small>${biddingMoney(x.minBid)}–${biddingMoney(x.maxBid)}</small><small>${x.amounts ? x.amounts.map(biddingMoney).join(' / ') : '等待模板换算'}</small></td>
      <td data-label="最近出价"><strong>${biddingMoney(x.bid)}</strong><small>${escapeHtml(x.bidScope || '出价时段未回读')}</small><small>${escapeHtml(biddingTime(x.snapshotAt))}</small></td>
      <td data-label="状态"><span class="remote-fleet-pill ${['error','pending'].includes(x.status) ? 'warning' : ''}">${escapeHtml(biddingStatusLabels[x.status] || '等待检查')}</span><p>${escapeHtml(x.message)}</p><small>${x.resultAt ? `检查时间 ${escapeHtml(biddingTime(x.resultAt))}` : ''}</small>${x.nextDue ? `<small>下次检查 ${escapeHtml(biddingTime(x.nextDue))}</small>` : ''}</td>
    </tr>`).join('')}
  </tbody></table></div><div class="remote-fleet-toolbar"><h3>真实巡检记录</h3><label>门店 <select id="biddingLogStore"><option value="">全部门店</option>${s.stores.map(x=>`<option value="${escapeHtml(x.name)}" ${biddingLogStore===x.name?'selected':''}>${escapeHtml(x.name)}</option>`).join('')}</select></label></div>
  <div class="remote-fleet-log">${s.log.slice().reverse().filter(e=>!biddingLogStore||e.name===biddingLogStore).map(e=>`<article><small>${escapeHtml(biddingTime(e.at))} · ${escapeHtml(e.name)}</small><p>${escapeHtml(e.message)}</p></article>`).join('') || '<p>暂无该门店的近期记录</p>'}</div>`;
  document.querySelector('#biddingLogStore').onchange = e => { biddingLogStore=e.target.value; renderBidding(); };
}
async function hydrateBidding() {
  if (biddingFetchBusy) return;
  biddingFetchBusy = true;
  const controller = new AbortController(), timeout = setTimeout(()=>controller.abort(),10000);
  try {
    const response = await fetch('/api/longxia-fleet-status', {cache:'no-store',signal:controller.signal});
    if (!response.ok) throw new Error(response.status===401 ? '登录已过期，请重新登录看板。' : '暂时无法读取 Mac mini 状态，保留最后一次回传。');
    biddingSnapshot = await response.json();
    biddingFetchError = '';
  } catch (e) { biddingFetchError = e.name==='AbortError' ? '状态读取超时，显示最后一次回传。' : e.message || '状态读取失败'; }
  finally { clearTimeout(timeout); biddingFetchBusy=false; renderBidding(); if (typeof renderHomeDashboard === 'function') renderHomeDashboard(); }
}

function orderSuggestionGroups(orderSuggestions) {
  const groups = Array.isArray(orderSuggestions.groups) ? orderSuggestions.groups : [];
  if (groups.length) return groups;
  const grouped = new Map();
  (orderSuggestions.items || []).forEach((item) => {
    const channel = item.warehouse || "未配置供应渠道";
    const group = grouped.get(channel) || {
      channel,
      status: "待人工确认",
      item_count: 0,
      items: [],
    };
    group.items.push(item);
    group.item_count += 1;
    grouped.set(channel, group);
  });
  return [...grouped.values()].sort((a, b) => b.item_count - a.item_count);
}

function orderItemsPreview(group) {
  const items = group.items || [];
  if (!items.length) return "暂无品项";
  return items
    .slice(0, 4)
    .map((item) => `${item.name || item.sku || "未命名商品"} ${num(item.suggested_quantity, 2)}${item.unit || ""}`)
    .join("；");
}

function checklistText(orderSuggestions, groups) {
  const summary = orderSuggestions.summary || {};
  const confirmation = orderSuggestions.confirmation || {};
  const lines = [
    "熊小小订货建议人工确认清单",
    `生成时间：${orderSuggestions.generated_at || data.generated_at || "-"}`,
    `建议品项：${summary.suggestion_count || 0} 项`,
    `供应渠道：${summary.channel_count || groups.length || 0} 个`,
    `确认状态：${confirmation.status === "pending" ? "待人工确认" : "当前无需订货"}`,
    "",
    "确认前禁止动作：",
    ...(confirmation.required_before || ["生成渠道下单清单", "远控安卓下单", "付款"]).map((item) => `- ${item}`),
    "",
    "渠道明细：",
  ];

  groups.forEach((group) => {
    lines.push("");
    lines.push(`[${group.channel || "未配置供应渠道"}] ${group.item_count || 0} 项`);
    (group.items || []).forEach((item) => {
      lines.push(
        `- ${item.name || item.sku || "未命名商品"}｜规格 ${item.spec || "-"}｜库存 ${num(item.balance, 2)}${item.unit || ""}｜预警 ${num(item.warning_threshold, 2)}｜建议 ${num(item.suggested_quantity, 2)}${item.unit || ""}`
      );
    });
  });
  lines.push("");
  lines.push("人工确认：品项、数量、供应渠道和替代品均确认无误后，再生成渠道下单清单；付款金额只在供应渠道平台最终页面核对。");
  return lines.join("\n");
}

function openOrderingChecklist(orderSuggestions, groups) {
  const text = checklistText(orderSuggestions, groups);
  const win = window.open("", "_blank", "noopener,noreferrer");
  if (!win) return;
  win.document.write(`<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8">
    <title>订货建议人工确认清单</title>
    <style>
      body { margin: 32px; color: #111827; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", Arial, sans-serif; }
      pre { white-space: pre-wrap; font-size: 14px; line-height: 1.75; }
      button { margin-bottom: 18px; padding: 9px 13px; border: 1px solid #d1d5db; border-radius: 8px; background: #0f766e; color: #fff; font-weight: 800; }
      @media print { button { display: none; } body { margin: 18mm; } }
    </style>
  </head>
  <body>
    <button onclick="window.print()">打印 / 保存 PDF</button>
    <pre>${escapeHtml(text)}</pre>
  </body>
</html>`);
  win.document.close();
}

function orderListStatusText(status) {
  if (status === "ready") return "已生成";
  if (status === "waiting_confirmation") return "等待确认";
  if (status === "not_required") return "无需订货";
  if (status === "failed") return "生成失败";
  return "未生成";
}

function executionPreviewStatusText(status) {
  if (status === "payment_confirmed") return "付款已确认";
  if (status === "waiting_payment_confirmation") return "等待付款确认";
  if (status === "waiting_order_lists") return "等待清单";
  if (status === "not_required") return "无需订货";
  if (status === "failed") return "生成失败";
  return "未生成";
}

function androidPlanStatusText(status) {
  if (status === "ready") return "只读计划";
  if (status === "waiting_payment_confirmation") return "等待付款确认";
  if (status === "not_required") return "无需订货";
  if (status === "failed") return "生成失败";
  return "未生成";
}

function androidConfigStatusText(status) {
  if (status === "ready") return "配置可用";
  if (status === "missing_config") return "待补配置";
  return "未检查";
}

function orderListPreview(orderList) {
  const lines = orderList.lines || [];
  if (!lines.length) return orderList.next_action || "暂无品项";
  return lines
    .slice(0, 4)
    .map((item) => `${item.name || item.sku || "未命名商品"} ${num(item.quantity, 2)}${item.unit || ""}`)
    .join("；");
}

function executionPreviewText(preview) {
  const blocked = preview.blocked_actions || [];
  if (blocked.length) return `禁止：${blocked.slice(0, 3).join("、")}`;
  const steps = preview.execution_steps || [];
  return steps.slice(0, 3).join("；") || "暂无执行步骤";
}

function androidPlanText(job) {
  const stops = job.stop_before || [];
  if (stops.length) return `停止于：${stops.slice(0, 3).join("、")}`;
  const checks = job.preflight_checks || [];
  return checks.slice(0, 3).join("；") || "等待人工接管";
}

function androidConfigRows(config) {
  const missing = config.missing || [];
  const warnings = config.warnings || [];
  const setupChecklist = config.setup_checklist || [];
  return [
    ...missing.slice(0, 5).map((item) => ({ type: "缺少", detail: item })),
    ...warnings.slice(0, 3).map((item) => ({ type: "提示", detail: item })),
    ...setupChecklist.slice(0, 4).map((item) => ({ type: item.label || "配置步骤", detail: item.command || item.detail || "", note: item.detail || "Mac mini 生产环境执行" })),
  ];
}

function renderOrdering() {
  const orderSuggestions = data.order_suggestions || {};
  const orderLists = data.order_lists || {};
  const executionPreview = data.order_execution_preview || {};
  const androidPlan = data.android_execution_plan || {};
  const androidConfig = data.android_config || {};
  const summary = orderSuggestions.summary || {};
  const confirmation = orderSuggestions.confirmation || {};
  const groups = orderSuggestionGroups(orderSuggestions);
  const listSummary = orderLists.summary || {};
  const listRows = orderLists.order_lists || [];
  const executionSummary = executionPreview.summary || {};
  const executionRows = executionPreview.channel_previews || [];
  const androidSummary = androidPlan.summary || {};
  const androidRows = androidPlan.android_jobs || [];
  const androidConfigSummary = androidConfig.summary || {};
  const deviceRows = androidConfigRows(androidConfig);
  const suggestionCount = Number(summary.suggestion_count || groups.reduce((sum, group) => sum + Number(group.item_count || 0), 0));
  const channelCount = Number(summary.channel_count || groups.length);
  const pending = confirmation.status === "pending" && suggestionCount > 0;
  const hasOrderLists = orderLists.status === "ready" && listRows.length > 0;
  const statusText = orderSuggestions.status === "failed" ? "生成失败" : hasOrderLists ? "待下单" : pending ? "待确认" : "无需订货";
  const statusEl = document.querySelector("#orderingStatus");

  text("orderingStatus", statusText);
  if (statusEl) {
    statusEl.className = `tag ${orderSuggestions.status === "failed" ? "danger" : pending ? "planning" : "ready"}`;
  }
  text("orderingSuggestionCount", `${suggestionCount} 项`);
  text(
    "orderingSummary",
    orderSuggestions.status === "failed"
      ? orderSuggestions.message || "订货建议生成失败，请查看运行日志。"
      : `按库存预警生成订货建议，当前 ${channelCount} 个供应渠道。`
  );
  text("orderingConfirmStatus", pending ? "需人工确认" : "当前无需处理");
  text("orderingConfirmMessage", confirmation.message || "订货建议只用于人工确认；确认前不会自动下单或付款。");
  text("orderingListStatus", orderListStatusText(orderLists.status));
  text("orderingListMessage", orderLists.message || orderLists.confirmation?.message || "人工确认后生成渠道下单清单。");
  text("orderingListCount", `${Number(listSummary.order_list_count || listRows.length)} 个渠道`);
  text("orderingExecutionStatus", executionPreviewStatusText(executionPreview.status));
  text("orderingExecutionMessage", executionPreview.message || executionPreview.payment_confirmation?.message || "远控安卓下单前生成执行预览。");
  text("orderingExecutionCount", `${Number(executionSummary.channel_count || executionRows.length)} 个渠道`);
  text("orderingAndroidStatus", androidPlanStatusText(androidPlan.status));
  text("orderingAndroidMessage", androidPlan.message || androidPlan.operator?.message || "只读计划，真实执行前人工接管。");
  text("orderingAndroidCount", `${Number(androidSummary.channel_count || androidRows.length)} 个渠道`);
  text("orderingDeviceStatus", androidConfigStatusText(androidConfig.status));
  text("orderingDeviceMessage", androidConfig.message || "按配置模板补齐远控安卓真实设备信息。");
  text("orderingDeviceCount", `${Number(androidConfigSummary.missing_count || 0)} 项缺失`);
  document.querySelector("#ordering")?.classList.toggle(
    "alert",
    pending || hasOrderLists || executionPreview.status === "waiting_payment_confirmation" || androidPlan.status === "ready" || androidConfig.status === "missing_config" || orderSuggestions.status === "failed" || orderLists.status === "failed" || executionPreview.status === "failed" || androidPlan.status === "failed"
  );

  rows(
    "orderingRows",
    groups.slice(0, 8),
    (group) => `<div class="${pending ? "warn-row" : "good-row"}"><span>${escapeHtml(group.channel || "未配置供应渠道")}</span><strong>${num(group.item_count)} 项</strong><em>${escapeHtml(orderItemsPreview(group))}</em></div>`
  );

  rows(
    "orderingListRows",
    listRows.slice(0, 8),
    (item) => `<div class="warn-row"><span>${escapeHtml(item.channel || "未配置供应渠道")}</span><strong>${num(item.item_count)} 项</strong><em>${escapeHtml(orderListPreview(item))}</em></div>`
  );

  rows(
    "orderingExecutionRows",
    executionRows.slice(0, 8),
    (item) => `<div class="warn-row"><span>${escapeHtml(item.channel || "未配置供应渠道")}</span><strong>${num(item.item_count)} 项</strong><em>${escapeHtml(executionPreviewText(item))}</em></div>`
  );

  rows(
    "orderingAndroidRows",
    androidRows.slice(0, 8),
    (item) => `<div class="warn-row"><span>${escapeHtml(item.channel || "未配置供应渠道")}</span><strong>${escapeHtml(item.target_app || "供应渠道 App")}</strong><em>${escapeHtml(androidPlanText(item))}</em></div>`
  );

  rows(
    "orderingDeviceRows",
    deviceRows,
    (item) => `<div class="warn-row"><span>${escapeHtml(item.type)}</span><strong>${escapeHtml(item.detail)}</strong><em>${escapeHtml(item.note || "真实执行前处理")}</em></div>`
  );

  const button = document.querySelector("#orderingChecklistButton");
  if (button) {
    button.disabled = !suggestionCount;
    button.textContent = suggestionCount ? "生成确认清单" : "暂无订货建议";
    button.onclick = () => openOrderingChecklist(orderSuggestions, groups);
  }
}

function renderInventory() {
  const inventory = data.inventory || {};
  const warningsReliable = inventory.warnings_reliable !== false && inventory.status !== "unavailable";
  const warnings = warningsReliable ? (inventory.items || []).filter((item) => Number(item.balance || 0) <= Number(item.warning_threshold || 0)) : [];
  const warningCount = warningsReliable ? Number(inventory.warning_count ?? warnings.length) : 0;
  const sourceText = inventory.source === "cloud" ? "云端" : inventory.source === "local_fallback_empty" ? "本地空库" : "本地";
  text("metricInventory", warningsReliable ? `${warningCount} 个` : "待同步");
  text("metricInventoryValue", `来源：${sourceText}`);
  text("inventoryProductCount", `${inventory.product_count || 0} 项`);
  text("inventorySummary", warningsReliable ? `当前库存预警 ${warningCount} 项，来源：${sourceText}。` : (inventory.message || "库存数据待同步，暂不展示低库存预警。"));
  cls("inventoryMetricCard", "alert", warnings.length > 0);
  document.querySelector("#inventory")?.classList.toggle("alert", warnings.length > 0);
  document.querySelector("#metricInventoryValue")?.classList.toggle("danger", warnings.length > 0);
  if (warningsReliable) {
    rows(
      "inventoryRows",
      warnings.slice(0, 6),
      (item) => `<div class="warn-row"><span>${item.name}</span><strong>${num(item.balance, 2)} ${item.unit || ""}</strong><em>预警 ${num(item.warning_threshold, 2)}</em></div>`
    );
  } else {
    html("inventoryRows", `<div class="empty-line">${escapeHtml(inventory.message || "库存数据待同步，暂不展示低库存预警。")}</div>`);
  }
}

function renderTools() {
  const warehouse = data.tool_warehouse || {};
  const sales = warehouse.sales_receipt || {};
  const salesChecks = sales.checks || [];
  const printCheck = sales.print_check || {};
  const salesReadyCount = salesChecks.filter((item) => item.exists).length;
  text("salesReceiptStatus", sales.status_text || (sales.status === "ready" ? "已接入" : "待检查"));
  text("salesReceiptCount", sales.status === "ready" ? "可用" : sales.status === "needs_print_check" ? "待校验" : `${salesReadyCount}/${salesChecks.length || 4}`);
  text("salesReceiptSummary", sales.message || "销售单生成器等待状态检查。");
  document.querySelector(".module-receipt")?.classList.toggle("alert", sales.status && sales.status !== "ready");
  rows(
    "salesReceiptRows",
    [
      ...(salesChecks.length ? salesChecks : [
        { label: "页面", exists: false, path: "sales-receipt-generator/index.html" },
        { label: "脚本", exists: false, path: "sales-receipt-generator/app.js" },
      ]),
      ...(printCheck.status ? [{
        label: "打印校验",
        exists: printCheck.status === "ok",
        path: printCheck.screenshot || "",
        detail: printCheck.message || "",
      }] : []),
    ],
    (item) => `<div class="${item.exists ? "good-row" : "warn-row"}"><span>${escapeHtml(item.label)}</span><strong>${item.exists ? "通过" : "缺失"}</strong><em>${escapeHtml(item.detail || item.path || "")}</em></div>`
  );
}

function navLinkLabel(link) {
  if (!link) return "";
  const labelEl = link.querySelector(".nav-label");
  if (labelEl) return labelEl.textContent.trim();
  const clone = link.cloneNode(true);
  clone.querySelectorAll(".nav-icon").forEach((el) => el.remove());
  return clone.textContent.trim();
}

const brandPlatformShops = ["中关村","清河","安贞","金融街","丽泽","双井","五一广场","光谷","望京","滨江","万松园"];
const brandDirectShops = ["万象城","保利中心","金融城","银泰城","朝阳门"];
const brandShopKey = name => String(name || "").replace(/丽泽门店$/, "丽泽").replace(/店$/, "");
const brandMoney = value => "¥" + value.toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
function brandDay(ago = 0) {
  return new Date(Date.now() + 8*3600000 - ago*86400000).toISOString().slice(0,10);
}
function isWeekendDay(dayText) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(dayText || ""))) return false;
  const dow = new Date(`${dayText}T00:00:00Z`).getUTCDay();
  return dow === 0 || dow === 6;
}

function brandTotals(rows, shops) {
  const seen = new Set();
  let cents = 0, orders = 0;
  for (const row of rows) {
    const name = brandShopKey(row.store);
    if (!shops.includes(name) || seen.has(name) || !Number.isFinite(row.income) || !Number.isInteger(row.orders)) return null;
    seen.add(name);
    cents += Math.round(row.income * 100);
    orders += row.orders;
  }
  return seen.size === shops.length ? {income:cents/100, orders} : null;
}

// One complete pair of platform records per shop and calendar day. Never substitute an older day.
function brandReports(daily, direct) {
  const periods = Array.from({length:14}, (_,i)=>brandDay(i+1));
  function group(report, shops) {
    const days = new Map(periods.map(date=>[date, new Map()]));
    for (const row of report?.records || []) {
      const day = days.get(row.date), name = brandShopKey(row.store);
      if (!day || !shops.includes(name)) continue;
      const platform = row.platform === "淘宝闪购" ? "饿了么" : row.platform;
      if (!["美团","饿了么"].includes(platform)) continue;
      const key = name + platform;
      day.set(key, day.has(key) || !Number.isFinite(row.income) || !Number.isInteger(row.orders) ? null : row);
    }
    return periods.map(date=>{
      const rows = [...days.get(date).values()];
      return rows.length === shops.length*2 && rows.every(Boolean) ? rows : null;
    });
  }
  const regular = group(daily, brandPlatformShops), managed = group(direct, brandDirectShops);
  const days = regular.map((rows,i)=>rows && managed[i] ? rows.concat(managed[i]) : null);
  const changes = new Map();
  if (days.every(Boolean)) days.forEach((rows,i)=>{
    for (const row of rows) {
      const name = brandShopKey(row.store);
      const entry = changes.get(name) || {name, orders:0, cents:0};
      const sign = i<7 ? 1 : -1;
      entry.orders += sign*row.orders;
      entry.cents += sign*Math.round(row.income*100);
      changes.set(name,entry);
    }
  });
  return {periods, records:days[0] || [], previous:regular[0] && brandTotals(dailyStoreCards(regular[0]),brandPlatformShops),
    changes:[...changes.values()].sort((a,b)=>b.orders-a.orders)};
}

function brandPromotion(mt, el, today, closed = new Set()) {
  function feed(snapshot, isMt) {
    const valid = snapshot?.day === today && !snapshot.error && (!isMt || snapshot.available);
    const shops = valid && Array.isArray(snapshot.stores) ? snapshot.stores : [];
    const amounts = new Map(), issues = new Set(), seen = new Set();
    for (const item of shops) {
      const key = brandShopKey(item.name);
      if (!brandPlatformShops.includes(key) && !brandDirectShops.includes(key)) continue;
      seen.add(key);
      const paused = isMt ? item.status === "inspection_paused" : item.paused === true || item.reason === "已暂停，跳过调价";
      if (!paused && !closed.has(key) && (isMt ? ["pending","error"].includes(item.status) : item.state !== "ok")) issues.add(key);
      if (Number.isSafeInteger(item.spend) && (!isMt || item.day === today)) amounts.set(key,item.spend);
    }
    const fresh = valid && Date.now()-snapshot.generatedAt <= (isMt ? 90000 : 900000) && (!isMt || snapshot.online);
    return {issues, count:amounts.size, cents:amounts.size ? [...amounts.values()].reduce((a,b)=>a+b,0) : null,
      known:seen.size===16, fresh};
  }
  const m=feed(mt,true), e=feed(el,false);
  return {m,e, unique:new Set([...m.issues,...e.issues]).size,
    spend:m.cents == null || e.cents == null ? null : m.cents + e.cents};
}

function brandCard(key, value, stamp, lines) {
  text("brand"+key,value);
  text("brand"+key+"Time",stamp);
  document.getElementById("brand"+key+"Parts").innerHTML = lines.map(([label,detail,link])=>{
    const contents = `<span>${escapeHtml(label)}</span><b>${escapeHtml(detail)}</b>`;
    return link ? `<a href="#${link}">${contents}</a>` : `<div>${contents}</div>`;
  }).join("");
}

let brandStock = null;
async function loadBrandStock() {
  try {
    const response = await fetch("/api/summary",{cache:"no-store"});
    if (!response.ok) throw new Error();
    const {items} = await response.json();
    if (!Array.isArray(items) || !items.length) throw new Error();
    const low = item => item.balance <= item.warning_threshold;
    brandStock = {count:items.filter(x=>low(x)||x.forecast?.due).length,
      low:items.filter(low).length, due:items.filter(x=>x.forecast?.due).length};
  } catch { brandStock = null; }
  renderHomeDashboard();
}

function renderHomeDashboard() {
  if (!homeDashboard) return;
  const today = brandDay(), yesterday = brandDay(1);
  const rt = data.realtime || {}, pos = rt.pospal || {};
  const valid = realtimeDateText(rt) === today && !rt.summary?.daily_reset && !rt.summary?.realtime_anomaly &&
    !rt.summary?.missing_count && !rt.summary?.income_missing_count && !rt.summary?.account_out_count && rt.status === "ok";
  const regular = valid ? brandTotals(rt.stores || [], brandPlatformShops) : null;
  const synced = pos.today?.date === today && Math.abs(timestampValue(pos.generated_at)-timestampValue(rt.generated_at)) <= 120000;
  const direct = synced && regular ? brandTotals(pos.today.stores || [],brandDirectShops) : null;
  const prevDirect = pos.yesterday?.date === yesterday ? brandTotals(pos.yesterday.stores || [],brandDirectShops) : null;
  const report = brandReports(data.daily, data.direct_daily);
  const rtStores = [...(regular ? rt.stores : []), ...(direct ? pos.today.stores : [])];
  const stamp = regular ? (direct ? "16 店 · " : "待补齐 · ") + rt.generated_at.slice(11,16) : "待同步";
  const posWait = pos.status === "login" ? "待登录" : "待同步";
  function split(key, a, b, metric, time) {
    const fmt = metric==="income" ? brandMoney : n=>num(n)+" 单";
    brandCard(key, a && b ? fmt(a[metric]+b[metric]) : "—", time,
      [["11 店 · 两平台",a ? fmt(a[metric]) : "待同步",key==="Yesterday"?"daily":"overview"],
       ["直营 5 店 · 全渠道",b ? fmt(b[metric]) : posWait]]);
  }
  split("Income",regular,direct,"income",stamp);
  split("Orders",regular,direct,"orders",stamp);
  split("Yesterday",report.previous,prevDirect,"income",yesterday.slice(5));
  text("brandYesterdayOrders", report.previous && prevDirect
    ? num(report.previous.orders + prevDirect.orders) + " 单" : "—");
  const closed = new Set();
  if (regular && rt.generated_at.slice(11,16)>="20:00") {
    for (const r of rt.stores) if (r.orders===0 && r.platforms?.美团?.orders===0 && r.platforms?.饿了么?.orders===0) closed.add(brandShopKey(r.store));
    if (direct && pos.status==="ok" && pos.generated_at.slice(11,16)>="20:00")
      for (const r of pos.today.stores) if (r.orders===0) closed.add(brandShopKey(r.store));
  }
  const {m,e,unique,spend} = brandPromotion(biddingSnapshot,data.eleme_bid_dashboard,today,closed);
  const partial = m.count!==16 || e.count!==16;
  const stale = !m.fresh || !e.fresh || biddingFetchError || data.elemeFeedFailed;
  brandCard("Promo",spend==null ? "—" : brandMoney(spend/100),spend==null ? "待同步" : stale ? "上次数据" : partial ? "部分门店" : "今日累计",
    [["美团 "+m.count+"/16",m.cents == null ? "—" : brandMoney(m.cents/100),"bidding"],["淘宝闪购 "+e.count+"/16",e.cents == null ? "—" : brandMoney(e.cents/100),"eleme-bidding"]]);

  const alerts = priorityItems();
  alerts[0].type = "余额预警";
  alerts[2].type = "未处理订单";
  if (brandStock) Object.assign(alerts[1],{title:brandStock.count+" 项",level:brandStock.count?"warning":"ok",
    detail:`库存偏低 ${brandStock.low} · 该备货了 ${brandStock.due}`});
  const issues = x=>x.known ? x.issues.size+" 家" : "待同步";
  alerts.push({type:"调价待核对",title:m.known && e.known ? unique+" 家" : "待核对",
    level:unique || !m.known || !e.known ? "warning":"ok", href:!m.issues.size && e.issues.size ? "#eleme-bidding":"#bidding",
    detail:`美团 ${issues(m)} · 淘宝闪购 ${issues(e)}${stale ? " · 上次数据":""}`,
    names:[...new Set([...m.issues,...e.issues])].join("、")});
  const activeAlerts = alerts.filter((a) => a.level !== "ok");
  const alertTag = document.getElementById("homeAlertSummaryTag");
  if (alertTag) {
    alertTag.textContent = activeAlerts.length ? `${activeAlerts.length} 项待查看` : "暂无待办";
    alertTag.className = activeAlerts.some(a => a.level === "danger") ? "urgent" : "";
  }
  const alertContainer = document.getElementById("homeAlertCards");
  if (alertContainer) {
    alertContainer.innerHTML = alerts.map(item => `
      <a class="home-alert-card tone-${item.level}" href="${item.href}" title="${escapeHtml(item.names || item.detail)}">
        <span class="home-alert-type">${escapeHtml(item.type)}</span>
        <strong class="home-alert-val">${escapeHtml(item.title)}</strong>
        <span class="home-alert-detail">${escapeHtml(item.detail)}</span>
      </a>`).join("");
  }

  const weekend = isWeekendDay(today);
  const lastWeekDay = brandDay(7);
  const activeCmp = weekend ? data.realtime_comparison?.last_week : data.realtime_comparison;
  const baseTime = activeCmp?.matched_time?.slice(11,16);
  const baseline = weekend
    ? (baseTime ? `较上周 ${baseTime}` : "较上周同期")
    : (baseTime ? `较昨 ${baseTime}` : "较昨同期");
  const comparison = weekend
    ? new Map((activeCmp?.stores || []).map((item) => [item.store || item.store_name || item.name, item]))
    : yesterdayStoreMap(data.daily || {});
  const targetDay = weekend ? lastWeekDay : yesterday;
  const previous = (Array.isArray(data.realtime_history) ? data.realtime_history : []).find(x=>x.generated_at === activeCmp?.matched_time);
  if (previous?.generated_at?.startsWith(targetDay) && brandTotals(previous.pospal_stores || [],brandDirectShops)) {
    for (const row of previous.pospal_stores) comparison.set(row.store,row);
  }
  renderHomeFocusBody(rtStores,comparison,baseline,report.records,
    data.realtime_collection?.platform_failures || [],closed);

  const quickCenters = document.getElementById("homeQuickCenters");
  if (quickCenters) {
    const centers = [
      { title: "直营店运营", desc: "日报 · 评价 · 消息 · 毛利 · 菜品", href: "#direct-daily" },
      { title: "门店实时日报", desc: `11 店实时单量 · 完整经营日报`, href: "#overview" },
      { title: "推广与预算", desc: "龙虾调价 · 淘宝闪购 · 预算 · ROI", href: "#budget" },
      { title: "毛利与菜品", desc: "当日毛利率 · 主餐销量分析", href: "#direct-order-margin" },
      { title: "订货与库存", desc: "直营订货处理 · 成都仓库存", href: "#ordering" },
      { title: "小工具仓库", desc: "平面图设计 · 销售单据生成", href: "#floor-plan" },
    ];
    quickCenters.innerHTML = centers
      .map(
        (c) => `
      <a class="quick-center-card" href="${c.href}">
        <div class="quick-center-head">
          <strong>${escapeHtml(c.title)}</strong>
        </div>
        <p>${escapeHtml(c.desc)}</p>
      </a>`
      )
      .join("");
  }

  const week = document.getElementById("homeWeekBrief");
  const {changes,periods} = report;
  const range = (a,b)=>periods[a].slice(5)+" 至 "+periods[b].slice(5);
  if (!changes.length) {
    week.innerHTML = '<p class="empty-line">等待 16 店近 14 天双平台日报齐全后对比。</p>';
    return;
  }
  const amount = changes.reduce((sum,x)=>sum+x.cents,0)/700;
  const orders = changes.reduce((sum,x)=>sum+x.orders,0)/7;
  const peak = Math.max(1,...changes.map(x=>Math.abs(x.orders)));
  const signed = value => (value>0?"+":"")+num(value,1);
  week.innerHTML = `
    <p class="brand-caption">${range(6,0)} 对比 ${range(13,7)}</p>
    <div class="week-brief-kpi">
      <div><span>日均单量</span><strong class="${trendClass(orders)}">${signed(orders)} 单</strong></div>
      <div><span>日均营业额</span><strong class="${trendClass(amount)}">${amount>0?"+":amount<0?"−":""}${yuan(Math.abs(amount))}</strong></div>
    </div>
    <div class="brand-change-head"><span>全 16 店</span><span>日均单量变化</span></div>
    ${changes.map(x=>`<div class="brand-change-row">
      <strong>${escapeHtml(x.name)}</strong>
      <div class="movement"><i class="${trendClass(x.orders)}" style="width:${Math.abs(x.orders)*50/peak}%"></i></div>
      <span class="${trendClass(x.orders)}">${signed(x.orders/7)} 单</span>
    </div>`).join("")}`;
}

function renderHomeFocusBody(rtStores, compareMap, baseline, latestRecords, rtFailures, closed = new Set()) {
  const container = document.getElementById("homeFocusBody");
  if (!container) return;

  if (homeFocusTab === "yesterday") {
    const cards = dailyStoreCards(latestRecords);
    if (!cards.length) {
      container.innerHTML = '<div class="empty-line">等待昨日 16 店双平台日报齐全。</div>';
      return;
    }
    container.innerHTML = `
      <p class="focus-hint">${brandDay(1)} · 16 家门店 · 只算美团和淘宝闪购</p>
      <div class="clean-table-wrap">
        <table class="clean-table daily-focus">
          <thead>
            <tr>
              <th>门店</th>
              <th class="num">日报营业额</th>
              <th class="num">总单量</th>
              <th class="num th-mt">美团</th>
              <th class="num th-el">淘宝闪购</th>
            </tr>
          </thead>
          <tbody>
            ${cards
              .map((s) => {
                const mt = s.platforms.find((p) => p.key === "meituan");
                const el = s.platforms.find((p) => p.key === "eleme");
                return `<tr>
                  <td><strong>${escapeHtml(shortStore(s.store))}</strong></td>
                  <td class="num"><strong>${yuan(s.income)}</strong></td>
                  <td class="num">${num(s.orders)} 单</td>
                  <td class="num">${mt ? `<span class="plat-tag mt">${yuan(mt.income)} (${num(mt.orders)}单)</span>` : '<span class="muted-inline">—</span>'}</td>
                  <td class="num">${el ? `<span class="plat-tag el">${yuan(el.income)} (${num(el.orders)}单)</span>` : '<span class="muted-inline">—</span>'}</td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
    return;
  }

  function platformCell({income, orders}) {
    const amount = Number.isFinite(income) ? yuan(income) : "—";
    const count = Number.isInteger(orders) ? num(orders)+" 单" : "—";
    return `<td class="num"><span class="channel-pair">${amount}<small>${count}</small></span></td>`;
  }
  const enriched = rtStores.map(item => {
    const name = item.store || item.store_name || item.name || "未命名门店";
    const income = realtimeStoreIncome(item);
    const orders = realtimeStoreOrders(item);
    const previous = compareMap.get(name);
    const cmpDelta = previous?.orders?.delta ?? previous?.orders_delta ??
      (Number.isFinite(previous?.orders) ? orders - previous.orders : null);
    const platforms = item.platforms || {};
    const mt = platforms["美团"] || item.meituan || {};
    const el = platforms["饿了么"] || platforms["淘宝闪购"] || item.eleme || {};
    return { name, income, orders, cmpDelta, direct:item.source==="pospal",
      mt: {income:item.meituan_income ?? mt.income, orders:item.meituan_orders ?? mt.orders},
      el: {income:item.eleme_income ?? el.income, orders:item.eleme_orders ?? el.orders} };
  });
  const drops = enriched.filter(s => !closed.has(brandShopKey(s.name)) && (s.cmpDelta < 0 || s.orders === 0))
    .sort((a,b) => (a.cmpDelta ?? 0) - (b.cmpDelta ?? 0));
  const focus = homeFocusTab === "attention";
  const displayList = focus ? drops : enriched.sort((a,b) => b.income - a.income);
  const hint = focus ? `${drops.length} 家单量下滑或零单 · 按减少单量排序` :
    `${displayList.length} 家店，按营业额排序`;

  const failBanner = rtFailures.length
    ? `<div class="inline-alert-bar">⚠ ${escapeHtml(rtFailures.map((f) => `${f.platform} 采集缺失 ${num(f.missing_count || 0)} 店`).join("；"))} <a href="#overview">查看详情 →</a></div>`
    : "";

  if (!displayList.length) {
    container.innerHTML = `${failBanner}<div class="empty-line">${rtStores.length ? "没有掉单或零单的门店" : "等待今天的数据"}</div>`;
    return;
  }

  container.innerHTML = `
    ${failBanner}
    <p class="focus-hint">${escapeHtml(hint)} · 直营店总额含堂食、京东等收入</p>
    <div class="clean-table-wrap">
      <table class="clean-table live-focus">
        <thead>
          <tr>
            <th>门店</th>
            <th class="num">实时营业额</th>
            <th class="num">实时单量</th>
            <th class="num">${escapeHtml(baseline)}</th>
            <th class="num th-mt">美团</th>
            <th class="num th-el">淘宝闪购</th>
          </tr>
        </thead>
        <tbody>
          ${displayList
            .map((s) => {
              return `<tr class="${s.direct ? 'brand-direct' : ''}">
                <td><strong>${escapeHtml(shortStore(s.name))}</strong>${s.direct ? '<small class="direct-mark">直营</small>' : ""}</td>
                <td class="num"><strong>${yuan(s.income)}</strong></td>
                <td class="num">${num(s.orders)} 单</td>
                <td class="num ${trendClass(s.cmpDelta)}">${s.cmpDelta == null ? "—" : signedNumber(s.cmpDelta) + " 单"}</td>
                ${platformCell(s.mt)}
                ${platformCell(s.el)}
              </tr>`;
            })
            .join("")}
        </tbody>
      </table>
    </div>`;
}

function sectionForHash(hash) {
  if (!hash || hash === "home" || hash === "overview") return null;
  if (HUB_HASH_TABS[hash]) return document.getElementById("hub");
  const target = document.getElementById(hash);
  if (!target) return null;
  return target.classList.contains("center-section") ? target : target.closest(".center-section");
}

// Navigation labels are the source of truth for section and embedded-page titles.
function syncNavigationLabels() {
  navLinks.forEach((link) => {
    const href = link.getAttribute("href") || "";
    if (!href.startsWith("#")) return;
    const label = navLinkLabel(link);
    const section = sectionForHash(href.slice(1));
    if (!section) {
      if (href === "#overview") commandBoard?.setAttribute("aria-label", label);
      return;
    }
    const heading = section.querySelector(".section-head h2");
    const center = section.querySelector(".section-head p");
    const groupTitle = link.closest(".nav-section")?.querySelector(".nav-group-toggle > span:first-child")
      || link.closest(".nav-section")?.querySelector("h2");
    if (heading) heading.textContent = label;
    if (center && groupTitle) center.textContent = groupTitle.textContent.trim();
    section.querySelectorAll("iframe").forEach((frame) => { frame.title = label; });
  });
}

syncNavigationLabels();

const loadedFrameSet = new WeakSet();

function ensureSectionFramesLoaded(section) {
  if (!section || (location.hash === "#hub-bot" && !isOwnerAccount)) return;
  section.querySelectorAll("iframe").forEach((frame) => {
    if (loadedFrameSet.has(frame)) return;
    loadedFrameSet.add(frame);
    if (frame.classList.contains("ordering-admin-frame")) {
      const orderingAdminSrc = frame.dataset.orderingAdminSrc || "/daily-order/admin?token=daily-order-admin";
      frame.src = resolveEmbeddedUrl(orderingAdminSrc);
    } else if (frame.classList.contains("daily-report-frame")) {
      const reportSrc = frame.dataset.reportSrc || "/business-report-dashboard/";
      const title = frame.getAttribute("title") || "经营日报";
      loadEmbeddedFrame(frame, reportSrc, `正在加载${title}...`, `${title}加载失败`, `打开${title}`);
    } else if (frame.classList.contains("inventory-board-frame")) {
      const inventorySrc = frame.dataset.inventorySrc || "/";
      loadEmbeddedFrame(frame, inventorySrc, "正在加载成都仓库存管理...", "成都仓库存管理加载失败", "打开成都仓库存管理");
    } else if (frame.dataset.toolSrc) {
      frame.src = resolveEmbeddedUrl(frame.dataset.toolSrc);
    }
  });
}

function renderSubNavForLink(activeLink, activeHash) {
  if (!subNavBar) return;
  const navSection = activeLink?.closest(".nav-section");
  if (!navSection) {
    subNavBar.hidden = true;
    subNavBar.innerHTML = "";
    return;
  }
  const siblings = [...navSection.querySelectorAll(".nav-subgroup a[href^='#']")];
  if (siblings.length <= 1) {
    subNavBar.hidden = true;
    subNavBar.innerHTML = "";
    return;
  }
  subNavBar.hidden = false;
  subNavBar.innerHTML = siblings
    .map((a) => {
      const href = a.getAttribute("href");
      const label = navLinkLabel(a);
      const isAct = href === `#${activeHash}`;
      return `<a class="subnav-tab${isAct ? " active" : ""}" href="${href}">${escapeHtml(label)}</a>`;
    })
    .join("");
}

function closeMobileSidebar() {
  document.body.classList.remove("sidebar-open");
  const backdrop = document.getElementById("sidebarBackdrop");
  if (backdrop) backdrop.hidden = true;
}

function activatePage() {
  const anchorLinks = navLinks.filter((link) => (link.getAttribute("href") || "").startsWith("#"));
  const requestedHash = window.location.hash.replace("#", "");
  if (requestedHash === "hub-bot" && ownerChecked && !isOwnerAccount) {
    location.replace("#home");
    return;
  }
  const isHubTab = Boolean(HUB_HASH_TABS[requestedHash]);
  const activeSection = sectionForHash(requestedHash);
  const showHome = !requestedHash || requestedHash === "home" || (!activeSection && requestedHash !== "overview");
  const showOverview = requestedHash === "overview";
  const activeHash = showHome ? "home" : showOverview ? "overview" : (requestedHash === "hub" ? "hub-stores" : requestedHash);
  const parentHash = (activeHash === "business-recap" || isHubTab) ? "home" : activeHash;
  const activeLink = anchorLinks.find((link) => link.getAttribute("href") === `#${parentHash}`);
  let childLabel = "";
  document.querySelectorAll(".workspace-switch").forEach((nav) => {
    nav.hidden = nav.dataset.workspace !== parentHash;
    nav.querySelectorAll("a").forEach((link) => {
      if (link.hash === "#" + activeHash) {
        link.setAttribute("aria-current","page");
        childLabel = link.textContent.trim();
      } else link.removeAttribute("aria-current");
    });
  });
  mainView?.classList.toggle("is-ai-workspace", isHubTab || activeHash === "skills");
  mainView?.classList.toggle("is-recap", activeHash === "business-recap");
  if (isHubTab) {
    const storeToOpen = pendingHubStore;
    pendingHubStore = "";
    syncHubFrameTab(HUB_HASH_TABS[requestedHash], storeToOpen !== "" ? storeToOpen : undefined);
  }
  loadOwnerEmbedFrames();
  const activeLabel = navLinkLabel(activeLink) || "AI 驾驶舱";
  const groupName = activeLink?.closest(".nav-section")?.querySelector(".nav-group-toggle > span:first-child")?.textContent?.trim();

  document.title = `${activeHash !== parentHash ? childLabel : activeLabel} · 熊小小AI管理系统`;
  if (topbarTitle) topbarTitle.textContent = activeLabel;
  if (topbarBreadcrumb) topbarBreadcrumb.textContent = groupName ? `熊小小 AI 管理 / ${groupName}` : "熊小小 AI 管理系统";
  if (backToHomeBtn) backToHomeBtn.hidden = parentHash === "home";

  if (homeDashboard) homeDashboard.hidden = !showHome;
  if (commandBoard) commandBoard.hidden = !showOverview;
  if (overviewAlert) overviewAlert.hidden = !showOverview;
  pageSections.forEach((section) => {
    section.hidden = section !== activeSection;
  });
  mainView?.classList.toggle("is-home", showHome);
  mainView?.classList.toggle("is-overview", showOverview);
  mainView?.classList.toggle("is-detail", !showHome && !showOverview);

  // Auto-expand sidebar group containing active page
  const activeGroup = activeLink?.closest(".nav-section");
  if (activeGroup) {
    activeGroup.classList.remove("is-collapsed");
    activeGroup.querySelector(".nav-group-toggle")?.setAttribute("aria-expanded", "true");
  }

  if (reportLoading) reportLoading.hidden = isWorkspace() || reportsReady;
  if (!isWorkspace() && !reportsReady) {
    if (homeDashboard) homeDashboard.hidden = true;
    if (commandBoard) commandBoard.hidden = true;
    if (overviewAlert) overviewAlert.hidden = true;
    if (activeSection) activeSection.hidden = true;
    loadReports();
  }
  renderSubNavForLink(activeLink, activeHash);
  ensureSectionFramesLoaded(activeSection);

  document.querySelectorAll(".module.is-focused").forEach((module) => {
    module.classList.remove("is-focused");
  });
  if (activeSection && requestedHash && requestedHash !== activeSection.id) {
    document.getElementById(requestedHash)?.classList.add("is-focused");
  }

  anchorLinks.forEach((link) => {
    link.classList.toggle("active", link === activeLink);
    if (link === activeLink) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  });

  closeMobileSidebar();
  if (typeof window.scrollTo === "function") {
    window.scrollTo({ top: 0, behavior: "instant" });
  }
}

function bindInteractiveControls() {
  // Sidebar group collapsible toggles
  document.querySelectorAll(".nav-group-toggle").forEach((btn) => {
    const sec = btn.closest(".nav-section");
    if (btn.getAttribute("aria-expanded") === "false") {
      sec?.classList.add("is-collapsed");
    }
    btn.addEventListener("click", () => {
      const collapsed = sec?.classList.toggle("is-collapsed");
      btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
    });
  });

  // Mobile sidebar toggle
  const menuBtn = document.getElementById("menuToggleBtn");
  const closeBtn = document.getElementById("sideCloseBtn");
  const backdrop = document.getElementById("sidebarBackdrop");
  menuBtn?.addEventListener("click", () => {
    document.body.classList.add("sidebar-open");
    if (backdrop) backdrop.hidden = false;
  });
  closeBtn?.addEventListener("click", closeMobileSidebar);
  backdrop?.addEventListener("click", closeMobileSidebar);

  // Home main tabs (keeps Today within 1.5 screens: Issues | Promo Spend | Store Ranking | 7-Day Compare)
  document.querySelectorAll("[data-home-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      homeMainTab = btn.dataset.homeTab || "issues";
      applyHomeMainTab();
    });
  });

  // Home store ranking sub-filters
  document.querySelectorAll("[data-home-focus]").forEach((btn) => {
    btn.addEventListener("click", () => {
      homeFocusTab = btn.dataset.homeFocus || "top";
      document.querySelectorAll("[data-home-focus]").forEach(b => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderHomeDashboard();
    });
  });

  // Business recap dual-mode switch (keeps each view within 2 screens)
  document.querySelectorAll("[data-recap-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      recapMode = btn.dataset.recapMode || "overview";
      document.querySelectorAll("[data-recap-mode]").forEach(b => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-pressed", String(b === btn));
      });
      applyRecapMode();
    });
  });

  // Realtime filter / sort / search / view
  document.querySelectorAll("[data-rt-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      realtimeFilterState.filter = btn.dataset.rtFilter || "all";
      document.querySelectorAll("[data-rt-filter]").forEach(b => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-pressed", String(b === btn));
      });
      if (lastRealtimeRenderArgs) renderRealtimeCard(...lastRealtimeRenderArgs);
    });
  });
  document.querySelectorAll("[data-rt-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      realtimeFilterState.view = btn.dataset.rtView || "cards";
      document.querySelectorAll("[data-rt-view]").forEach(b => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-pressed", String(b === btn));
      });
      if (lastRealtimeRenderArgs) renderRealtimeCard(...lastRealtimeRenderArgs);
    });
  });
  document.getElementById("realtimeSearch")?.addEventListener("input", (e) => {
    realtimeFilterState.search = e.target.value || "";
    if (lastRealtimeRenderArgs) renderRealtimeCard(...lastRealtimeRenderArgs);
  });
  document.getElementById("realtimeSort")?.addEventListener("change", (e) => {
    realtimeFilterState.sort = e.target.value || "income";
    if (lastRealtimeRenderArgs) renderRealtimeCard(...lastRealtimeRenderArgs);
  });
}

async function loadDailyOrderAdminFrame() {
  const frame = document.querySelector(".ordering-admin-frame");
  if (!frame || loadedFrameSet.has(frame)) return;
  loadedFrameSet.add(frame);
  const orderingAdminSrc = frame.dataset.orderingAdminSrc || "/daily-order/admin?token=daily-order-admin";
  frame.src = resolveEmbeddedUrl(orderingAdminSrc);
}

async function loadDailyReportFrame() {
  // Frames are now lazily loaded on section visit via ensureSectionFramesLoaded.
}

async function loadInventoryBoardFrame() {
  // Loaded on demand via ensureSectionFramesLoaded.
}

async function loadEmbeddedFrame(frame, source, loadingText, failureTitle, linkText) {
  const reportUrl = resolveEmbeddedUrl(source);
  frame.srcdoc = `<!doctype html><html lang="zh-CN"><body style="margin:0;padding:24px;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,PingFang SC,sans-serif;color:#667085;">${escapeHtml(loadingText)}</body></html>`;
  try {
    const response = await fetch(reportUrl, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    let html = await response.text();
    const baseTag = `<base href="${escapeHtml(reportUrl)}">`;
    if (/<head[^>]*>/i.test(html)) {
      html = html.replace(/<head([^>]*)>/i, `<head$1>${baseTag}`);
    } else {
      html = `<!doctype html><html lang="zh-CN"><head>${baseTag}</head><body>${html}</body></html>`;
    }
    frame.srcdoc = html;
  } catch (error) {
    frame.srcdoc = `<!doctype html><html lang="zh-CN"><body style="margin:0;padding:24px;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,PingFang SC,sans-serif;color:#667085;">
      <strong style="display:block;color:#172033;margin-bottom:8px;">${escapeHtml(failureTitle)}</strong>
      <span>请刷新页面，或临时打开独立页面。</span>
      <a style="display:inline-block;margin-left:8px;color:#2563eb;" href="${escapeHtml(reportUrl)}" target="_blank" rel="noreferrer">${escapeHtml(linkText)}</a>
    </body></html>`;
    console.warn("Failed to load embedded frame", error);
  }
}

function resolveEmbeddedUrl(source) {
  try {
    return new URL(source, document.baseURI || window.location.href).href;
  } catch (error) {
    return source;
  }
}

// Keep the AI workspace independent of the large store report and its renderers.
function loadReports() {
  if (reportsLoading || reportsReady) return;
  reportsLoading = true;
  const sources = reportAssets?.content.querySelectorAll("script");
  const failed = () => {
    reportsLoading = false;
    if (!reportLoading) return;
    reportLoading.querySelector("span").textContent = "经营报表加载失败，请检查网络或登录状态。";
    reportLoading.querySelector("button").hidden = false;
  };
  const ready = () => {
    if (sources && !window.WORKBENCH_DATA) return failed();
    data = window.WORKBENCH_DATA || data;
    normalizeRealtimeForToday(data);
    reportsLoading = false;
    reportsReady = true;
    if (reportLoading) reportLoading.hidden = true;
    text("generatedAt", data.generated_at ? `更新于 ${data.generated_at.slice(5, 16)}` : "等待更新");
    renderDaily();
    renderDirectDaily();
    renderPriority();
    renderReviews();
    renderDirectReviews();
    renderBalances();
    renderBudget();
    renderBidding();
    renderOrdering();
    renderInventory();
    renderTools();
    renderHomeDashboard();
    loadBrandStock();
    loadDailyOrderPendingSummary();
    loadPromoRoi();
    hydrateBidding();
    if (sources?.[1]) {
      const bidding = document.createElement("script");
      bidding.src = sources[1].getAttribute("src");
      document.body.appendChild(bidding);
    }
    if (!isWorkspace()) activatePage();
  };
  if (!sources || window.WORKBENCH_DATA) return queueMicrotask(ready);
  reportLoading.querySelector("button").hidden = true;
  reportLoading.querySelector("span").textContent = "正在加载经营报表…";
  const script = document.createElement("script");
  script.onload = ready;
  script.onerror = failed;
  script.src = sources[0].getAttribute("src");
  document.body.appendChild(script);
}
reportLoading?.querySelector("button").addEventListener("click", loadReports);
bindInteractiveControls();
window.addEventListener("hashchange", activatePage);
setInterval(() => {
  if (!reportsReady || document.hidden || homeDashboard?.hidden) return;
  loadBrandStock();
  loadDailyOrderPendingSummary();
  refreshBrandSnapshot();
}, 60000);

// Keep an open overview current without resetting the selected tab or other editors.
async function refreshBrandSnapshot() {
  try {
    const response = await fetch("./outputs/realtime_order_income/latest.json",{cache:"no-store"});
    if (!response.ok) return;
    const latest = await response.json();
    if (!latest.generated_at || latest.generated_at <= data.realtime?.generated_at) return;
    const file = await fetch("./workbench-data.js",{cache:"no-store"});
    if (!file.ok) return;
    const next = JSON.parse((await file.text()).replace(/^\s*window\.WORKBENCH_DATA\s*=\s*/,"").trim().replace(/;$/,""));
    if (next.realtime?.generated_at !== latest.generated_at || next.realtime.generated_at <= data.realtime?.generated_at) return;
    for (const key of ["realtime","realtime_comparison","realtime_history","realtime_collection","daily","daily_trends","direct_daily","balances","promo_balance_status","generated_at"]) {
      if (next[key]) data[key]=next[key];
    }
    text("generatedAt", data.generated_at ? `更新于 ${data.generated_at.slice(5,16)}` : "等待更新");
    renderDaily();
    renderDirectDaily();
    renderBalances();
    renderHomeDashboard();
  } catch { /* Keep the last dated snapshot if publication is in progress. */ }
}

activatePage();

// A separate runtime feed keeps hourly dashboard publishing from erasing ROI history.
let roiHistory = [];
const roiValue = (v, digits = 2) => v === null || v === undefined || !Number.isFinite(Number(v)) ? "—" : Number(v).toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });

let roiWarnings = [];
const roiKey = (r) => [r.date, r.platform, r.store.replace(/店$/, "")].join("|");
const roiRatio = (x) => Number.isFinite(x) ? roiValue(x) + "倍" : "—";
const roiMoney = (x) => Number.isFinite(x) ? "¥" + roiValue(x) : "—";

function mergeRoiFeeds(mt, tb, margins) {
  const rates = new Map();
  for (const d of margins) for (const r of d.rows || []) {
    if (r.status !== "ok" || !Number.isFinite(r.margin) || r.margin > 1 || !(+r.income > 0)) continue;
    const key = roiKey({...r, date:d.date});
    rates.set(key, rates.has(key) ? null : r.margin);
  }
  const dates = new Map();
  for (const [platform, days] of [["美团", mt], ["淘宝闪购", tb]]) {
    for (const day of days) {
      if (!dates.has(day.date)) dates.set(day.date, {date:day.date, items:[]});
      for (const item of day.items || []) {
        const r = {...item, platform, date:day.date, period:day.period || "实时"};
        dates.get(day.date).items.push({...r, margin:rates.get(roiKey(r))});
      }
    }
  }
  return [...dates.values()].sort((a,b)=>b.date.localeCompare(a.date));
}

function roiTotals(rows) {
  const valid = rows.filter(r=>r.status === "ok" && r.spend > 0 && Number.isFinite(r.estimated_income));
  const sum = (list, key) => list.reduce((n,r)=>n + (r[key] || 0), 0);
  const matched = valid.filter(r=>Number.isFinite(r.margin));
  const spend = sum(valid,"spend"), income = sum(valid,"estimated_income");
  const cost = sum(matched,"spend"), base = sum(matched,"estimated_income");
  const gross = matched.reduce((n,r)=>n + r.margin*r.estimated_income, 0);
  return {n:valid.length, m:matched.length, spend, income, cost, roi:income/spend,
    visits:sum(valid,"promo_visits"), orders:sum(valid,"estimated_orders"),
    contribution:cost ? gross-cost : null, payback:gross/cost, breakEven:gross>0 ? base/gross : null};
}

function roiAdvice(week, today) {
  if (!today.n || week.n < 5) return "样本不足";
  if (week.n !== week.m) return "待补毛利";
  return week.payback >= 1.3 ? "试增预算" : week.payback < 1 ? "降低预算" : "维持预算";
}

function renderPromoRoi() {
  const get = id=>document.getElementById(id)?.value;
  const selected = get("roiDate") || localDateText();
  const count = Number(get("roiRange")) || 1;
  const end = Date.parse(selected+"T00:00:00Z");
  const since = n=>new Date(end-(n-1)*86400000).toISOString().slice(0,10);
  const all = roiHistory.filter(d=>d.date<=selected && d.date>=since(30))
    .flatMap(d=>d.items.map(r=>({...r,date:d.date})))
    .filter(r=>(!get("roiStore") || get("roiStore")===r.store) && (!get("roiPlatform") || get("roiPlatform")===r.platform));
  const rows = all.filter(r=>r.date>=since(count));
  const total = roiTotals(rows);
  const platforms = [...new Set(rows.map(r=>r.platform))];
  const issues = [...roiWarnings];
  if (!get("roiPlatform")) for (const p of ["美团","淘宝闪购"]) {
    if (!all.some(r=>r.platform===p && r.date===selected)) issues.push(p+"所选日暂无记录");
  }
  text("roiStatus", !rows.length ? "暂无记录" : issues.length || rows.some(r=>["failed","pending"].includes(r.status)) ? "部分待核实" : "已采集");
  text("roiMeta", [selected, platforms.join(" / "), "有效样本 "+total.n+" / "+rows.length, ...issues].filter(Boolean).join(" · "));
  text("roiCoverage", "毛利已匹配 "+total.m+" / "+total.n+" 个有效门店日期，毛利回报和贡献仅按匹配样本计算。金额单位为元。");
  const summary = document.getElementById("roiSummary");
  if (summary) summary.innerHTML = [["有效推广消耗",total.n ? roiMoney(total.spend) : "—"],["估算收入 ROI",roiRatio(total.roi)],["估算毛利回报率",roiRatio(total.payback)],["扣推广后估算贡献",roiMoney(total.contribution)]]
    .map(([k,v])=>`<div><span>${k}</span><strong>${v}</strong></div>`).join("");
  const groups = new Map();
  for (const r of all) {
    const key = r.store+"|"+r.platform;
    if (!groups.has(key)) groups.set(key,[]);
    groups.get(key).push(r);
  }
  const labels = {ok:"已采集",failed:"采集失败",pending:"等待采集",no_spend:"零消耗",no_orders:"无订单",paused:"已暂停"};
  const body = document.getElementById("roiRows");
  if (!body) return;
  body.innerHTML = [...groups.values()].sort(([a],[b])=>a.store.localeCompare(b.store,"zh") || String(a.platform).localeCompare(String(b.platform)))
    .map(group=>{
      const part = group.filter(r=>r.date>=since(count));
      if (!part.length) return "";
      const r = part[0], t = roiTotals(part);
      const trend = [1,7,30].map(n=>roiTotals(group.filter(x=>x.date>=since(n))));
      const complete = t.n && t.n === t.m;
      const advice = roiAdvice(trend[1],trend[0]);
      const tone = complete ? t.payback<1 ? "metric-pill-warn" : "metric-pill-good" : "";
      const details = part.map(x=>{
        const rate = Number.isFinite(x.conversion_rate) ? roiValue(x.conversion_rate*100)+"%" : "—";
        const margin = Number.isFinite(x.margin) ? roiValue(x.margin*100)+"%" : "待补";
        return `<small>${escapeHtml(x.date)} · ${escapeHtml(labels[x.status] || "待核实")} · ${escapeHtml(x.income_source || x.period || "")} · ${escapeHtml(x.error || x.collected_at || "")}<br>转化 ${rate} · 客单 ${roiMoney(x.average_ticket)} · 毛利率 ${margin} · ROI ${roiRatio(x.roi)}<br>消耗 ${roiMoney(x.spend)} · 进店 ${roiValue(x.promo_visits,0)} · 估算收入 ${roiMoney(x.estimated_income)}</small>`;
      }).join("");
      return `<tr><td><strong>${escapeHtml(r.store)}</strong><small>${escapeHtml(r.platform||"美团")}</small></td>
        <td><strong class="${tone}">${roiRatio(t.roi)}</strong></td><td>${complete ? roiRatio(t.breakEven) : "—"}</td>
        <td>${complete ? roiRatio(t.payback) : "—"}</td><td>${complete ? roiMoney(t.contribution) : t.n ? "待补毛利" : "—"}</td>
        <td>${advice}</td><td>${trend.map(v=>v.n ? roiValue(v.roi) : "—").join(" / ")}<small>${trend.map(v=>v.n).join(" / ")} 天</small></td>
        <td>${t.n ? roiMoney(t.spend)+" / "+roiMoney(t.income) : "—"}</td><td>${t.n ? roiValue(t.visits,0)+" / "+roiValue(t.orders,1) : "—"}</td>
        <td><details><summary>${t.n}/${count} 天 · ${escapeHtml(labels[r.status]||"待核实")} · 明细</summary>${details}</details></td></tr>`;
    }).join("") || '<tr><td colspan="10">尚无记录，请查看其他日期或平台。</td></tr>';
}

async function loadPromoRoi() {
  const button = document.getElementById("roiRefresh");
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try {
    const feeds = await Promise.allSettled(["promo_roi","eleme_roi","order_margin"].map(async key=>{
      const response = await fetch(new URL("./outputs/"+key+"/history.json",document.baseURI),{cache:"no-store"});
      if (!response.ok) throw new Error("读取失败");
      const data = await response.json();
      if (!Array.isArray(data.days)) throw new Error("数据格式异常");
      return data.days;
    }));
    roiWarnings = feeds.flatMap((v,i)=>v.status==="rejected" ? [["美团","淘宝闪购","订单毛利"][i]+"读取失败"] : []);
    const last = roiHistory[0]?.date;
    roiHistory = mergeRoiFeeds(...feeds.map(v=>v.value || []));
    const select = document.getElementById("roiDate");
    if (select) {
      const old = select.value;
      select.innerHTML = roiHistory.map(d=>`<option>${escapeHtml(d.date)}</option>`).join("");
      if (old!==last && roiHistory.some(d=>d.date===old)) select.value=old;
    }
    const store = document.getElementById("roiStore");
    if (store) {
      const old = store.value;
      const names = [...new Set(roiHistory.flatMap(d=>d.items.map(r=>r.store)))].sort((a,b)=>a.localeCompare(b,"zh"));
      store.innerHTML = '<option value="">全部门店</option>'+names.map(s=>`<option>${escapeHtml(s)}</option>`).join("");
      if (names.includes(old)) store.value=old;
    }
    renderPromoRoi();
  } catch (error) {
    text("roiStatus","读取失败");
    text("roiMeta","复盘数据异常，请刷新重试。");
  } finally {
    if (button) button.disabled=false;
  }
}
for (const id of ["roiPlatform","roiStore","roiDate","roiRange"]) document.getElementById(id)?.addEventListener("change",renderPromoRoi);
document.getElementById("roiRefresh")?.addEventListener("click", loadPromoRoi);
setInterval(() => { if (window.location.hash === "#promo-roi") loadPromoRoi(); }, 60000);

setInterval(async()=>{const el=document.querySelector('#longxiaSyncStatus');if(!el||!data.budget?.overrides?.longxia)return;try{const response=await fetch(PROMO_BUDGET_OVERRIDES_URL,{cache:'no-store'});if(!response.ok)return;const p=await response.json();el.textContent=longxiaSyncText(data.budget.overrides.longxia,p.longxiaSync);}catch{}},15000);

setInterval(() => {
  if (!reportsReady || isWorkspace()) return;
  renderBidding();
  if (!document.hidden) hydrateBidding();
}, 15000);

// Recheck freshness even when an open page has received no new data.
setInterval(() => { if(!reportsReady)return;renderBalances(); renderPriority(); }, 60000);
detectOwnerAccess();
