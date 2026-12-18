/**
 * Kirana Insight Frontend Application
 * Vanilla JS interacting with FastAPI JSON endpoints.
 */

// Application State
const state = {
  activeTab: "insights",
  reorderItems: [],
  cart: [],
  stockProducts: [],
  selectedSection: "all",
  selectedStatus: "all",
  unmetSubTab: "not_in_catalog",
  groupsSubTab: "fast",
  groupsData: null,
  demandData: null,
  alertsExpanded: false,
  allAlerts: [],
  adjustModal: {
    productId: null,
    delta: 0,
    reason: "Damage"
  },
  purchaseModal: {
    productId: null,
    qty: 10
  },
  activeUndoTimer: null,
  activeUndoOrderId: null,
  lastSearchTerm: ""
};

// Category Icons Mapping
const CATEGORY_ICONS = {
  "Biscuits": "cookie",
  "Instant Food": "ramen_dining",
  "Snacks": "bakery_dining",
  "Bakery": "breakfast_dining",
  "Dairy": "local_drink",
  "Staples": "grain",
  "Personal Care": "sanitizer",
  "Beverages": "emoji_food_beverage",
  "General": "inventory_2"
};

function getCategoryIcon(cat) {
  return CATEGORY_ICONS[cat] || "inventory_2";
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  }[ch]));
}

// ---------------------------------------------------------------- Navigation
function switchTab(tabName) {
  state.activeTab = tabName;

  // Toggle views
  const views = ["insights", "stock", "new-order", "unmet", "demand", "groups"];
  views.forEach(v => {
    const el = document.getElementById(`view-${v}`);
    if (el) el.classList.toggle("hidden", v !== tabName);
  });

  // Toggle active styling on bottom navigation (<1024px)
  document.querySelectorAll(".nav-btn").forEach(btn => {
    const bTab = btn.getAttribute("data-tab");
    if (bTab === tabName) {
      btn.classList.add("text-primary", "font-bold");
      btn.classList.remove("text-slate-500", "font-normal");
    } else {
      btn.classList.remove("text-primary", "font-bold");
      btn.classList.add("text-slate-500", "font-normal");
    }
  });

  // Toggle active styling on desktop sidebar (>=1024px)
  document.querySelectorAll(".sidebar-nav-btn").forEach(btn => {
    const bTab = btn.getAttribute("data-tab");
    if (bTab === "new-order") {
      // New Order button is permanently highlighted teal
      return;
    }
    if (bTab === tabName) {
      btn.classList.add("text-primary", "bg-teal-50");
      btn.classList.remove("text-slate-600", "hover:bg-slate-100");
    } else {
      btn.classList.remove("text-primary", "bg-teal-50");
      btn.classList.add("text-slate-600", "hover:bg-slate-100");
    }
  });

  // Load view data
  if (tabName === "insights") loadInsights();
  if (tabName === "stock") loadStock();
  if (tabName === "new-order") {
    loadQuickpicks();
    renderCart();
    loadLastCustomerOrder();
    loadSalesHistory();
    focusPosBarcodeInputIfDesktop();
  }
  if (tabName === "unmet") loadUnmet();
  if (tabName === "demand") loadDemandIntelligence();
  if (tabName === "groups") loadGroups();
}

// ---------------------------------------------------------------- Toast System
function showToast(message, isError = false, undoOrderId = null, undoSeconds = 60) {
  const container = document.getElementById("toast-container");
  if (!container) return;

  const toast = document.createElement("div");
  toast.className = `toast pointer-events-auto p-3.5 rounded-xl shadow-lg border text-sm font-semibold flex items-center justify-between gap-3 ${
    isError 
      ? "bg-red-50 text-red-800 border-red-200" 
      : "bg-white text-slate-900 border-slate-200"
  }`;

  const textSpan = document.createElement("span");
  textSpan.textContent = message;
  toast.appendChild(textSpan);

  if (undoOrderId) {
    const undoBtn = document.createElement("button");
    undoBtn.className = "px-3 py-1.5 bg-primary text-white rounded-lg text-xs font-bold tap-active flex items-center gap-1 shadow-sm";
    undoBtn.innerHTML = `Undo (<span id="undo-timer-count">${undoSeconds}</span>s)`;
    
    let remaining = undoSeconds;
    state.activeUndoOrderId = undoOrderId;

    if (state.activeUndoTimer) clearInterval(state.activeUndoTimer);
    state.activeUndoTimer = setInterval(() => {
      remaining -= 1;
      const countEl = document.getElementById("undo-timer-count");
      if (countEl) countEl.textContent = remaining;
      if (remaining <= 0) {
        clearInterval(state.activeUndoTimer);
        state.activeUndoTimer = null;
        state.activeUndoOrderId = null;
        undoBtn.remove();
      }
    }, 1000);

    undoBtn.onclick = () => {
      if (state.activeUndoTimer) clearInterval(state.activeUndoTimer);
      triggerUndoOrder(undoOrderId, toast);
    };

    toast.appendChild(undoBtn);
  } else {
    // Auto remove non-undo toast after 4s
    setTimeout(() => {
      toast.remove();
    }, 4000);
  }

  container.appendChild(toast);
}

// ---------------------------------------------------------------- API Helpers
async function apiFetch(endpoint, options = {}) {
  try {
    const res = await fetch(endpoint, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {})
      }
    });

    // Hide offline pill if visible
    const offPill = document.getElementById("offline-pill");
    if (offPill) offPill.classList.add("hidden");
    const deskOffPill = document.getElementById("desktop-offline-pill");
    if (deskOffPill) deskOffPill.classList.add("hidden");

    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: "API call failed" }));
      throw new Error(err.detail || "Request failed");
    }
    return await res.json();
  } catch (err) {
    const offPill = document.getElementById("offline-pill");
    if (offPill) offPill.classList.remove("hidden");
    const deskOffPill = document.getElementById("desktop-offline-pill");
    if (deskOffPill) deskOffPill.classList.remove("hidden");
    showToast(err.message || "Failed to reach server", true);
    throw err;
  }
}

// Update header store name and timestamp across all screens (desktop & mobile)
function updateHeaderBranding(storeName, lastUpdated) {
  document.querySelectorAll(".header-store-name").forEach(el => {
    el.textContent = storeName;
  });
  document.querySelectorAll(".header-last-updated").forEach(el => {
    el.textContent = `Last updated: ${lastUpdated}`;
  });
}

// ---------------------------------------------------------------- TAB 1: INSIGHTS
async function loadInsights() {
  try {
    const data = await apiFetch("/api/insights");
    updateHeaderBranding(data.store_name, data.last_updated);

    // Today's Pulse KPI Tiles
    document.getElementById("stat-sales").textContent = `₹${data.today.sales.toLocaleString('en-IN')}`;
    document.getElementById("stat-orders").textContent = data.today.orders;
    document.getElementById("stat-risk").textContent = data.today.items_at_risk;
    document.getElementById("stat-top-item").textContent = data.today.top_item;

    // Breakdown under Stock Risk
    const outCount = (data.all_alerts || []).filter(a => a.stock === 0).length;
    const lowCount = (data.all_alerts || []).filter(a => a.stock > 0 && (a.risk === "urgent" || a.risk === "soon")).length;
    const breakdownEl = document.getElementById("stat-risk-breakdown");
    if (breakdownEl) breakdownEl.textContent = `${outCount} Out of stock · ${lowCount} Low stock`;

    // Stock-Out Alerts — compact rows
    state.allAlerts = data.all_alerts || [];
    // "at risk" = urgent or soon items with stock >= 0 (consistent with backend)
    const atRiskCount = (data.all_alerts || []).filter(a => a.stock >= 0 && (a.risk === "urgent" || a.risk === "soon")).length;
    document.getElementById("alerts-count-badge").textContent = `${atRiskCount} items`;
    renderAlerts(state.alertsExpanded ? state.allAlerts : data.alerts);

    // Supplier Reorder List
    state.reorderItems = data.reorder || [];
    document.getElementById("reorder-count-badge").textContent = `${state.reorderItems.length} items to reorder`;
    renderReorderList();

    // Reorder budget box
    if (data.total_reorder_cost !== undefined) {
      const budgetBox = document.getElementById("reorder-budget-box");
      const totalCostEl = document.getElementById("reorder-total-cost");
      if (budgetBox && totalCostEl) {
        if (state.reorderItems.length > 0) {
          budgetBox.classList.remove("hidden");
          totalCostEl.textContent = `₹${data.total_reorder_cost.toLocaleString('en-IN')}`;
        } else {
          budgetBox.classList.add("hidden");
        }
      }
    }

    // Forecast Product Dropdown
    const select = document.getElementById("forecast-product-select");
    const currentVal = select.value;
    select.innerHTML = "";
    data.products_dropdown.forEach(p => {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name;
      select.appendChild(opt);
    });
    if (currentVal && select.querySelector(`option[value="${currentVal}"]`)) {
      select.value = currentVal;
    } else if (data.products_dropdown.length > 0) {
      select.value = data.products_dropdown[0].id;
    }
    loadForecast(select.value);

    // Load feedback stats badge
    loadFeedbackStats();

  } catch (err) {
    console.error("Failed to load insights:", err);
  }
}

async function loadFeedbackStats() {
  try {
    const data = await apiFetch("/api/feedback-stats");
    const badge = document.getElementById("feedback-stat-badge");
    const text = document.getElementById("feedback-stat-text");
    if (badge && text) {
      if (data.total_feedback > 0) {
        badge.classList.remove("hidden");
        badge.classList.add("flex");
        text.textContent = data.label;
      } else {
        badge.classList.add("hidden");
        badge.classList.remove("flex");
      }
    }
  } catch (err) {}
}

function renderAlerts(alerts) {
  const container = document.getElementById("alerts-list");
  container.innerHTML = "";

  if (!alerts || alerts.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-600 py-4 text-center font-medium">No stock alerts right now. All items are well-stocked.</p>`;
    return;
  }

  alerts.forEach(a => {
    const stockVal = Math.max(0, a.stock);
    const isZero = stockVal === 0;
    const isUrgent = a.risk === "urgent";
    const safeName = (a.name || "").replace(/'/g, "\\'");

    // Status chip colors and text
    let chipBg = "bg-amber-100 text-amber-900 border-amber-300";
    let chipText = "Low Stock";
    let dotColor = "bg-amber-500";

    if (isZero) {
      chipBg = "bg-red-100 text-red-800 border-red-200";
      chipText = "Out of Stock";
      dotColor = "bg-red-600";
    } else if (isUrgent) {
      chipBg = "bg-red-100 text-red-800 border-red-200";
      chipText = "Urgent";
      dotColor = "bg-red-600";
    }

    // Factual, truthful subtitle
    let desc = "";
    if (isZero) {
      desc = "0 units left · high stockout risk";
    } else {
      desc = `${stockVal} units left · ~${a.daily_demand} sold/day`;
    }

    const card = document.createElement("div");
    card.className = "p-3.5 rounded-xl bg-slate-50 border border-slate-200 flex flex-col gap-2.5";
    card.innerHTML = `
      <div class="flex items-start justify-between gap-2">
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-2 flex-wrap">
            <span class="font-bold text-sm text-slate-900">${a.name}</span>
            <span class="inline-flex items-center gap-1 text-[11px] font-bold px-2 py-0.5 rounded-full border ${chipBg} flex-shrink-0">
              <span class="w-1.5 h-1.5 rounded-full ${dotColor}"></span>${chipText}
            </span>
          </div>
          <p class="text-xs text-slate-600 font-medium mt-1">${desc}</p>
        </div>
      </div>
      <div class="flex items-center justify-between pt-2 border-t border-slate-200/70 flex-wrap gap-2">
        <div class="flex items-center gap-2 flex-wrap">
          <button type="button" onclick="openAdjustModal('${a.product_id}', '${safeName}', ${stockVal})" class="text-xs font-bold text-slate-700 bg-white hover:bg-slate-100 border-slate-300 px-2.5 py-1.5 rounded-lg border transition-colors flex items-center gap-1.5 tap-active shadow-sm">
            <span class="material-symbols-outlined text-[15px] text-slate-600">tune</span>
            Count &amp; Adjust
          </button>
          <button type="button" onclick="openPurchaseModal('${a.product_id}', '${safeName}')" class="text-xs font-bold text-white bg-primary hover:bg-primary-hover px-2.5 py-1.5 rounded-lg transition-colors flex items-center gap-1 tap-active shadow-sm">
            <span class="material-symbols-outlined text-[15px]">add</span>
            Add Stock
          </button>
        </div>
        <div class="flex items-center gap-1 feedback-action-group ml-auto">
          <button type="button" onclick="recordAlertFeedback('${a.product_id}', 1, this)" title="Alert was helpful" class="text-slate-400 hover:text-emerald-600 p-1 rounded tap-active transition-colors">
            <span class="material-symbols-outlined text-[16px]">thumb_up</span>
          </button>
          <button type="button" onclick="recordAlertFeedback('${a.product_id}', 0, this)" title="Alert was not helpful" class="text-slate-400 hover:text-red-500 p-1 rounded tap-active transition-colors">
            <span class="material-symbols-outlined text-[16px]">thumb_down</span>
          </button>
        </div>
      </div>
    `;
    container.appendChild(card);
  });
}

async function recordAlertFeedback(productId, useful, btnEl) {
  try {
    await apiFetch("/api/feedback", {
      method: "POST",
      body: JSON.stringify({
        alert_id: `alert_${productId}`,
        product_id: productId,
        useful: useful
      })
    });
    const parent = btnEl.closest(".feedback-action-group");
    if (parent) {
      parent.innerHTML = `<span class="text-xs font-bold text-primary">Feedback recorded!</span>`;
    }
    loadFeedbackStats();
  } catch (err) {
    showToast("Could not record feedback", true);
  }
}

// Reorder List Render — with "covers X days" and cost per item
function renderReorderList() {
  const container = document.getElementById("reorder-items-list");
  container.innerHTML = "";

  if (state.reorderItems.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-600 py-3 text-center font-medium">Stock levels are optimal. Nothing to reorder right now.</p>`;
    return;
  }

  state.reorderItems.forEach((item, index) => {
    const isUrgent = item.risk === "urgent" || item.stock <= 0;
    const badgeText = isUrgent ? "Urgent" : "Soon";
    const badgeClass = isUrgent ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-900";

    // Coverage label: "covers ~X days"
    const coversDays = item.covers_days || Math.round(item.suggested_reorder_qty / Math.max(0.1, item.daily_demand || 1));
    const coverLabel = coversDays ? `covers ~${coversDays} days` : "";

    // Cost label
    const costLabel = item.reorder_cost ? `est. ₹${item.reorder_cost.toLocaleString('en-IN')}` : "";

    const row = document.createElement("div");
    row.className = "bg-slate-50 rounded-xl p-3 border border-slate-200 flex flex-col gap-2";
    row.innerHTML = `
      <div class="flex items-start justify-between gap-2">
        <div class="flex-1 min-w-0">
          <h4 class="font-bold text-sm text-slate-900 truncate">${item.name}</h4>
          <div class="flex items-center flex-wrap gap-1.5 mt-0.5">
            <span class="text-[11px] font-bold px-2 py-0.5 rounded-full ${badgeClass}">${badgeText}</span>
            <span class="text-xs text-slate-700 font-semibold">Stock: ${item.stock}</span>
            ${coverLabel ? `<span class="text-[11px] text-primary font-bold">${coverLabel}</span>` : ''}
            ${costLabel ? `<span class="text-[11px] text-slate-600 font-semibold">${costLabel}</span>` : ''}
          </div>
        </div>
        <div class="flex items-center gap-1 bg-white border border-slate-200 rounded-lg p-1 shadow-sm flex-shrink-0">
          <button type="button" onclick="changeReorderItemQty(${index}, -1)" class="w-7 h-7 rounded bg-slate-100 font-bold text-sm flex items-center justify-center hover:bg-slate-200 active:scale-95 transition-all">-</button>
          <span class="w-8 text-center font-bold text-sm text-slate-900 tabular-nums">${item.suggested_reorder_qty}</span>
          <button type="button" onclick="changeReorderItemQty(${index}, 1)" class="w-7 h-7 rounded bg-primary text-white font-bold text-sm flex items-center justify-center hover:bg-primary-hover active:scale-95 transition-all">+</button>
        </div>
      </div>
    `;
    container.appendChild(row);
  });
}

function changeReorderItemQty(index, delta) {
  if (state.reorderItems[index]) {
    state.reorderItems[index].suggested_reorder_qty = Math.max(1, state.reorderItems[index].suggested_reorder_qty + delta);
    renderReorderList();
  }
}

// WhatsApp & CSV Actions
function generateReorderText() {
  const lines = state.reorderItems.map(i => `• ${i.name}: ${i.suggested_reorder_qty} units`);
  return `Reorder List for Kirana Insight:\n${lines.join("\n")}`;
}

document.getElementById("btn-whatsapp-order")?.addEventListener("click", () => {
  if (state.reorderItems.length === 0) {
    showToast("Reorder list is empty — nothing to send", true);
    return;
  }
  const lines = state.reorderItems.map(i => `• ${i.name}: ${i.suggested_reorder_qty} units (covers ~${i.covers_days || Math.round(i.suggested_reorder_qty / Math.max(0.1, i.daily_demand || 1))} days)`);
  const text = encodeURIComponent(`Supplier Reorder — Kirana Insight:\n${lines.join("\n")}\nTotal est. cost: ₹${state.reorderItems.reduce((s,i) => s + (i.reorder_cost||0), 0).toLocaleString('en-IN')}`);
  window.open(`https://wa.me/?text=${text}`, "_blank");
});

document.getElementById("btn-export-csv")?.addEventListener("click", () => {
  if (state.reorderItems.length === 0) {
    showToast("Reorder list is empty", true);
    return;
  }
  let csv = "Product Name,Category,Current Stock,Suggested Reorder Quantity\n";
  state.reorderItems.forEach(i => {
    csv += `"${i.name}","${i.category}",${i.stock},${i.suggested_reorder_qty}\n`;
  });
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `kirana_reorder_list.csv`;
  a.click();
  URL.revokeObjectURL(url);
});

// See all alerts toggle
document.getElementById("btn-see-all-alerts")?.addEventListener("click", (e) => {
  state.alertsExpanded = !state.alertsExpanded;
  const span = e.currentTarget.querySelector("span");
  if (span) span.textContent = state.alertsExpanded ? "Show fewer alerts" : "See all alerts";
  renderAlerts(state.alertsExpanded ? state.allAlerts : state.allAlerts.slice(0, 3));
});

// Forecast Dropdown & Chart
document.getElementById("forecast-product-select")?.addEventListener("change", (e) => {
  loadForecast(e.target.value);
});

async function loadForecast(productId) {
  if (!productId) return;
  try {
    const data = await apiFetch(`/api/forecast?product_id=${productId}`);
    document.getElementById("forecast-expected-label").textContent = `Expected: ${data.expected_total} units`;
    document.getElementById("forecast-range-label").textContent = `${data.range_label}: ${data.range_low}–${data.range_high} units`;

    renderForecastChart(data.forecast_7d, data.range_low, data.range_high, data.expected_total);
  } catch (err) {
    console.error("Forecast load error:", err);
  }
}

// Bug 4: Scale y-axis to the data (min to max with 10% padding, not from 0), value labels, visible range band
function renderForecastChart(days, rangeLowTotal, rangeHighTotal, expectedTotal) {
  const svg = document.getElementById("forecast-svg");
  if (!svg || !days || days.length === 0) return;

  const width = 500;
  const height = 240;
  const padLeft = 45;
  const padRight = 35;
  const padTop = 32;
  const padBottom = 45;

  const plotWidth = width - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;

  // Compute daily range offsets from 7-day total residuals
  const expTot = expectedTotal || days.reduce((sum, d) => sum + d.units, 0);
  const diffLow = ((rangeLowTotal !== undefined ? rangeLowTotal : expTot * 0.8) - expTot) / days.length;
  const diffHigh = ((rangeHighTotal !== undefined ? rangeHighTotal : expTot * 1.2) - expTot) / days.length;

  const dataSeries = days.map(d => {
    const mid = d.units;
    const low = Math.max(0, mid + diffLow);
    const high = Math.max(low, mid + diffHigh);
    return { day: d.day, mid, low, high };
  });

  // Calculate min & max with 10% padding
  const allMins = dataSeries.map(d => d.low);
  const allMaxs = dataSeries.map(d => d.high);
  const rawMin = Math.min(...allMins);
  const rawMax = Math.max(...allMaxs);
  const span = Math.max(2.0, rawMax - rawMin);

  // 10% padding applied to data range (not forced to zero)
  const yMin = Math.max(0, rawMin - span * 0.10);
  const yMax = rawMax + span * 0.10;
  const yRange = yMax - yMin;

  const stepX = plotWidth / (days.length - 1);

  const points = dataSeries.map((d, i) => {
    const x = padLeft + i * stepX;
    const y = padTop + plotHeight - ((d.mid - yMin) / yRange) * plotHeight;
    const yLow = padTop + plotHeight - ((d.low - yMin) / yRange) * plotHeight;
    const yHigh = padTop + plotHeight - ((d.high - yMin) / yRange) * plotHeight;
    return { x, y, yLow, yHigh, day: d.day, mid: d.mid };
  });

  // Trend line points
  const linePointsStr = points.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");

  // Confidence band polygon (top path then reverse bottom path)
  const bandTopStr = points.map(p => `${p.x.toFixed(1)},${p.yHigh.toFixed(1)}`).join(" ");
  const bandBottomStr = [...points].reverse().map(p => `${p.x.toFixed(1)},${p.yLow.toFixed(1)}`).join(" ");
  const bandPolygonStr = `${bandTopStr} ${bandBottomStr}`;

  // Grid lines
  const gridCount = 4;
  let gridLinesHtml = "";
  for (let g = 0; g <= gridCount; g++) {
    const gridYVal = yMin + (g / gridCount) * yRange;
    const gy = padTop + plotHeight - (g / gridCount) * plotHeight;
    gridLinesHtml += `
      <line x1="${padLeft}" y1="${gy.toFixed(1)}" x2="${width - padRight}" y2="${gy.toFixed(1)}" stroke="#E2E8F0" stroke-dasharray="3 3" stroke-width="1" />
      <text x="${padLeft - 8}" y="${(gy + 4).toFixed(1)}" font-size="11" font-weight="600" text-anchor="end" fill="#94A3B8">${gridYVal.toFixed(0)}</text>
    `;
  }

  let svgHtml = `
    <defs>
      <linearGradient id="forecastBandGradient" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#3B82F6" stop-opacity="0.25"/>
        <stop offset="100%" stop-color="#3B82F6" stop-opacity="0.08"/>
      </linearGradient>
    </defs>
    <!-- Background Grid Lines -->
    ${gridLinesHtml}
    <!-- Confidence Range Band -->
    <polygon points="${bandPolygonStr}" fill="url(#forecastBandGradient)" stroke="rgba(59, 130, 246, 0.4)" stroke-width="1" stroke-dasharray="3 3" />
    <!-- Forecast Trend Line -->
    <polyline fill="none" stroke="#2563EB" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" points="${linePointsStr}" />
  `;

  // Draw points, day labels and value labels directly above points
  points.forEach(p => {
    svgHtml += `
      <!-- Data Point Circle -->
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4.5" fill="#FFFFFF" stroke="#2563EB" stroke-width="2.5" />
      <!-- Value Label on Point -->
      <text x="${p.x.toFixed(1)}" y="${(p.y - 9).toFixed(1)}" font-size="11" font-weight="700" text-anchor="middle" fill="#1E40AF">${p.mid.toFixed(1)}</text>
      <!-- Weekday Label below -->
      <text x="${p.x.toFixed(1)}" y="${(height - 12).toFixed(1)}" font-size="12" font-weight="600" text-anchor="middle" fill="#64748B">${p.day}</text>
    `;
  });

  svg.innerHTML = svgHtml;
}


// ---------------------------------------------------------------- TAB 2: STOCK
async function loadStock() {
  try {
    const section = state.selectedSection;
    const status = state.selectedStatus;
    const data = await apiFetch(`/api/stock?section=${section}&status=${status}`);
    state.stockProducts = data.products;

    // Update filter counts
    document.getElementById("count-pill-all").textContent = data.counts.all;
    document.getElementById("count-pill-out").textContent = data.counts.out;
    document.getElementById("count-pill-low").textContent = data.counts.low;
    document.getElementById("count-pill-ok").textContent = data.counts.ok;

    // Update summary counts
    const outSummary = document.getElementById("summary-out-count");
    if (outSummary) outSummary.textContent = `${data.counts.out} items`;
    const lowSummary = document.getElementById("summary-low-count");
    if (lowSummary) lowSummary.textContent = `${data.counts.low} items`;
    const okSummary = document.getElementById("summary-ok-count");
    if (okSummary) okSummary.textContent = `${data.counts.ok} items`;

    // Check for negative stock discrepancy (Bug 3)
    const negativeItem = data.products.find(p => p.stock < 0);
    const discBanner = document.getElementById("stock-discrepancy-banner");
    if (negativeItem) {
      discBanner.classList.remove("hidden");
      document.getElementById("discrepancy-badge").textContent = `Count: ${negativeItem.stock}`;
      document.getElementById("discrepancy-desc").innerHTML = `<strong>${negativeItem.name}</strong> shows negative stock (${negativeItem.stock}). Stock is below zero. Count it and adjust.`;
      document.getElementById("btn-resolve-discrepancy").onclick = () => openAdjustModal(negativeItem.product_id, negativeItem.name, negativeItem.stock);
    } else {
      discBanner.classList.add("hidden");
    }

    renderStockProducts();
  } catch (err) {
    console.error("Stock load error:", err);
  }
}

function renderStockProducts() {
  const mobileContainer = document.getElementById("stock-products-container");
  const tableBody = document.getElementById("stock-products-table-body");
  
  if (mobileContainer) mobileContainer.innerHTML = "";
  if (tableBody) tableBody.innerHTML = "";

  const query = (document.getElementById("stock-search-input")?.value || "").toLowerCase().trim();
  const filtered = state.stockProducts.filter(p => {
    if (!query) return true;
    return p.name.toLowerCase().includes(query) || p.product_id.toLowerCase().includes(query) || p.category.toLowerCase().includes(query);
  });

  if (filtered.length === 0) {
    const emptyMsg = `<div class="p-8 text-center text-slate-400 text-sm font-medium">No products found matching filters.</div>`;
    if (mobileContainer) mobileContainer.innerHTML = emptyMsg;
    if (tableBody) tableBody.innerHTML = `<tr><td colspan="6" class="p-8 text-center text-slate-400 text-sm font-medium">No products found matching filters.</td></tr>`;
    return;
  }

  // Group by shelf section
  const sectionNames = {
    "counter": "Counter & Front Rack",
    "aisle": "Main Aisle (Grains)",
    "backroom": "Backroom Storage"
  };

  const grouped = {};
  filtered.forEach(p => {
    const sec = p.shelf_section || "counter";
    if (!grouped[sec]) grouped[sec] = [];
    grouped[sec].push(p);
  });

  Object.keys(grouped).forEach(secKey => {
    const items = grouped[secKey];
    const secTitle = sectionNames[secKey] || secKey;

    // --- 1. Render Mobile Cards (<1024px) ---
    if (mobileContainer) {
      const sectionBlock = document.createElement("div");
      sectionBlock.className = "flex flex-col gap-3";

      sectionBlock.innerHTML = `
        <div class="flex items-center justify-between px-1">
          <h3 class="font-bold text-sm text-slate-800 flex items-center gap-1.5">
            <span class="material-symbols-outlined text-primary text-[18px]">inventory</span>
            ${secTitle}
          </h3>
          <span class="text-xs text-slate-500 font-semibold">${items.length} items</span>
        </div>
      `;

      const itemsList = document.createElement("div");
      itemsList.className = "flex flex-col gap-2.5";

      items.forEach(p => {
        const stockVal = Math.max(0, p.stock);
        const isZero = stockVal === 0;

        let badgeBg = "bg-emerald-100 text-emerald-800 border border-emerald-200";
        let badgeDot = "bg-emerald-600";
        let badgeText = "OK • In Stock";

        if (isZero) {
          badgeBg = "bg-red-100 text-red-700 border border-red-200";
          badgeDot = "bg-red-600";
          badgeText = "Out of Stock";
        } else if (p.status === "low") {
          badgeBg = "bg-amber-100 text-amber-800 border border-amber-200";
          badgeDot = "bg-amber-600";
          badgeText = "Low Stock";
        }

        const card = document.createElement("article");
        card.className = "bg-white rounded-xl p-4 border border-slate-200 shadow-sm flex flex-col gap-3";
        card.innerHTML = `
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-10 h-10 rounded-xl bg-slate-100 flex items-center justify-center text-primary flex-shrink-0">
                <span class="material-symbols-outlined text-[20px]">${getCategoryIcon(p.category)}</span>
              </div>
              <div class="min-w-0">
                <h4 class="font-bold text-sm text-slate-900 truncate">${p.name}</h4>
                <span class="text-xs text-slate-500">${p.category} • ₹${p.selling_price}</span>
              </div>
            </div>
            <span class="text-xs px-2.5 py-1 rounded-full font-bold flex items-center gap-1.5 flex-shrink-0 ${badgeBg}">
              <span class="w-2 h-2 rounded-full ${badgeDot}"></span>
              ${badgeText}
            </span>
          </div>

          <div class="flex items-center justify-between bg-slate-50 px-3 py-2 rounded-lg text-xs border border-slate-100">
            <div>
              <span class="text-slate-500 block">Current Stock</span>
              <span class="font-bold text-[16px] ${isZero ? 'text-red-600' : 'text-slate-900'} tabular-nums">${stockVal} <span class="text-xs font-normal text-slate-400">units</span></span>
            </div>
            <div class="text-right">
              <span class="text-slate-500 block">Runway</span>
              <span class="font-bold text-sm ${stockVal <= 0 ? 'text-red-600' : (p.status === 'low' ? 'text-amber-600' : 'text-primary')}">
                ${stockVal <= 0 ? '0 days' : `${Math.round(p.days_left)} days left`}
              </span>
            </div>
          </div>

          <div class="flex items-center gap-2 pt-1">
            <button type="button" onclick="openAdjustModal('${p.product_id}', '${p.name.replace(/'/g, "\\'")}', ${stockVal})" class="flex-1 min-h-[44px] rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-800 font-bold text-xs tap-active flex items-center justify-center gap-1.5 border border-slate-200 transition-colors">
              <span class="material-symbols-outlined text-[16px] text-slate-500">tune</span>
              Adjust
            </button>
            <button type="button" onclick="openPurchaseModal('${p.product_id}', '${p.name.replace(/'/g, "\\'")}')" class="flex-1 min-h-[44px] rounded-xl bg-primary hover:bg-primary-hover text-white font-bold text-xs tap-active shadow-sm flex items-center justify-center gap-1.5 transition-colors">
              <span class="material-symbols-outlined text-[16px]">add</span>
              + Add Stock
            </button>
          </div>
        `;
        itemsList.appendChild(card);
      });

      sectionBlock.appendChild(itemsList);
      mobileContainer.appendChild(sectionBlock);
    }

    // --- 2. Render Desktop Table Rows (1024px+) ---
    if (tableBody) {
      // Shelf section divider header
      const secHeaderRow = document.createElement("tr");
      secHeaderRow.className = "bg-slate-50/80 border-y border-slate-200";
      secHeaderRow.innerHTML = `
        <td colspan="6" class="py-2.5 px-4 font-bold text-xs text-slate-700 uppercase tracking-wider">
          <div class="flex items-center justify-between">
            <span class="flex items-center gap-1.5 text-primary">
              <span class="material-symbols-outlined text-[18px]">inventory</span>
              ${secTitle}
            </span>
            <span class="text-slate-400 font-normal lowercase">${items.length} items</span>
          </div>
        </td>
      `;
      tableBody.appendChild(secHeaderRow);

      items.forEach(p => {
        const stockVal = Math.max(0, p.stock);
        const isZero = stockVal === 0;

        let badgeBg = "bg-emerald-100 text-emerald-800 border border-emerald-200";
        let badgeDot = "bg-emerald-600";
        let badgeText = "OK";

        if (isZero) {
          badgeBg = "bg-red-100 text-red-700 border border-red-200";
          badgeDot = "bg-red-600";
          badgeText = "Out of Stock";
        } else if (p.status === "low") {
          badgeBg = "bg-amber-100 text-amber-800 border border-amber-200";
          badgeDot = "bg-amber-600";
          badgeText = "Low Stock";
        }

        const tr = document.createElement("tr");
        tr.className = "hover:bg-slate-50/60 transition-colors";
        tr.innerHTML = `
          <td class="py-3 px-4">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-lg bg-slate-100 flex items-center justify-center text-primary flex-shrink-0">
                <span class="material-symbols-outlined text-[18px]">${getCategoryIcon(p.category)}</span>
              </div>
              <div>
                <span class="font-bold text-slate-900 block">${p.name}</span>
                <span class="text-xs text-slate-500">${p.category} • ₹${p.selling_price}</span>
              </div>
            </div>
          </td>
          <td class="py-3 px-4 text-xs font-semibold text-slate-600">${secTitle}</td>
          <td class="py-3 px-4 text-center font-bold tabular-nums ${isZero ? 'text-red-600' : 'text-slate-900'}">
            ${stockVal}
          </td>
          <td class="py-3 px-4 text-center text-xs font-bold ${stockVal <= 0 ? 'text-red-600' : (p.status === 'low' ? 'text-amber-600' : 'text-primary')}">
            ${stockVal <= 0 ? '0 days' : `${Math.round(p.days_left)} days`}
          </td>
          <td class="py-3 px-4 text-center">
            <span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-bold ${badgeBg}">
              <span class="w-1.5 h-1.5 rounded-full ${badgeDot}"></span>
              ${badgeText}
            </span>
          </td>
          <td class="py-3 px-4 text-right">
            <div class="flex items-center justify-end gap-2">
              <button type="button" onclick="openAdjustModal('${p.product_id}', '${p.name.replace(/'/g, "\\'")}', ${stockVal})" class="px-2.5 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-800 text-xs font-bold flex items-center gap-1 border border-slate-200 transition-colors">
                <span class="material-symbols-outlined text-[15px]">tune</span>
                Adjust
              </button>
              <button type="button" onclick="openPurchaseModal('${p.product_id}', '${p.name.replace(/'/g, "\\'")}')" class="px-2.5 py-1.5 rounded-lg bg-primary hover:bg-primary-hover text-white text-xs font-bold flex items-center gap-1 shadow-sm transition-colors">
                <span class="material-symbols-outlined text-[15px]">add</span>
                + Add Stock
              </button>
            </div>
          </td>
        `;
        tableBody.appendChild(tr);
      });
    }

  });
}

// Section & Status Filters listeners
document.getElementById("stock-section-select")?.addEventListener("change", (e) => {
  state.selectedSection = e.target.value;
  loadStock();
});

document.querySelectorAll(".stock-pill").forEach(pill => {
  pill.addEventListener("click", () => {
    document.querySelectorAll(".stock-pill").forEach(p => {
      p.classList.remove("bg-primary", "text-white");
      p.classList.add("bg-slate-100", "hover:bg-slate-200");
    });
    pill.classList.remove("bg-slate-100", "hover:bg-slate-200");
    pill.classList.add("bg-primary", "text-white");

    state.selectedStatus = pill.getAttribute("data-filter") || "all";
    loadStock();
  });
});

document.getElementById("stock-search-input")?.addEventListener("input", renderStockProducts);


// ---------------------------------------------------------------- TAB 3: NEW ORDER (POS)
async function loadQuickpicks() {
  try {
    // Fetch all products (not just top-12) for the full quick-picks grid
    const data = await apiFetch("/api/stock");
    const allProducts = data.products || [];
    const grid = document.getElementById("pos-quickpicks-grid");
    if (!grid) return;
    grid.innerHTML = "";

    if (allProducts.length === 0) {
      grid.innerHTML = `<p class="col-span-full text-xs text-slate-400 text-center py-4">No products found.</p>`;
      return;
    }

    allProducts.forEach(item => {
      const stockVal = Math.max(0, item.stock || 0);
      const isOut = stockVal === 0;
      const card = document.createElement("button");
      card.type = "button";
      card.className = `bg-slate-50 hover:bg-teal-50/50 hover:border-teal-300 border border-slate-200 p-2.5 rounded-xl text-left shadow-sm tap-active flex flex-col justify-between h-20 transition-all${isOut ? " opacity-50 cursor-not-allowed" : ""}`;
      card.disabled = isOut;
      card.innerHTML = `
        <span class="font-bold text-xs text-slate-800 line-clamp-2 leading-tight">${item.name}</span>
        <div class="flex items-center justify-between w-full mt-1">
          <span class="text-xs font-bold text-primary">₹${item.selling_price}</span>
          <span class="text-[10px] ${isOut ? 'text-red-500 font-bold' : 'text-slate-400'}">Stock: ${stockVal}</span>
        </div>
      `;
      if (!isOut) {
        card.onclick = () => addToCart(item);
      }
      grid.appendChild(card);
    });
  } catch (err) {
    console.error("Quickpicks load error:", err);
  }
}

// Autocomplete Search
const posSearchInput = document.getElementById("pos-search-input");
const posAutocompleteDropdown = document.getElementById("pos-autocomplete-dropdown");

posSearchInput?.addEventListener("input", async (e) => {
  const query = e.target.value.trim();
  state.lastSearchTerm = query;

  if (!query) {
    posAutocompleteDropdown?.classList.add("hidden");
    return;
  }

  try {
    const products = await apiFetch(`/api/products?q=${encodeURIComponent(query)}`);
    if (products.length === 0) {
      if (posAutocompleteDropdown) {
        posAutocompleteDropdown.innerHTML = `
          <div class="p-3 text-xs text-slate-500 text-center flex flex-col gap-1.5">
            <span>No item matching "${query}"</span>
            <button type="button" onclick="logUnmetDirect('${query}')" class="text-primary font-bold underline">Log as unmet request?</button>
          </div>
        `;
        posAutocompleteDropdown.classList.remove("hidden");
      }
      return;
    }

    if (posAutocompleteDropdown) {
      posAutocompleteDropdown.innerHTML = "";
      products.forEach(p => {
        const row = document.createElement("div");
        row.className = "px-3.5 py-2.5 hover:bg-slate-50 flex items-center justify-between cursor-pointer border-b border-slate-100 last:border-0";
        row.innerHTML = `
          <div>
            <span class="font-bold text-xs text-slate-900 block">${p.name}</span>
            <span class="text-[11px] text-slate-400">${p.category} • Stock: ${p.stock}</span>
          </div>
          <span class="font-bold text-xs text-primary">₹${p.selling_price}</span>
        `;
        row.onclick = () => {
          addToCart(p);
          posSearchInput.value = "";
          posAutocompleteDropdown.classList.add("hidden");
        };
        posAutocompleteDropdown.appendChild(row);
      });
      posAutocompleteDropdown.classList.remove("hidden");
    }
  } catch (err) {
    console.error("Autocomplete error:", err);
  }
});

// Close dropdown on click outside
document.addEventListener("click", (e) => {
  if (!posSearchInput?.contains(e.target) && !posAutocompleteDropdown?.contains(e.target)) {
    posAutocompleteDropdown?.classList.add("hidden");
  }
});

function addToCart(product) {
  const existing = state.cart.find(it => it.product_id === product.product_id);
  if (existing) {
    existing.qty += 1;
  } else {
    state.cart.push({
      product_id: product.product_id,
      name: product.name,
      unit_price: product.selling_price,
      stock: product.stock,
      qty: 1
    });
  }
  renderCart();
}

// Bug 2: Disable SAVE ORDER (greyed out) while basket is empty. Replace empty bill with short empty state ("Tap an item or scan a barcode to add it")
function renderCart() {
  const container = document.getElementById("pos-cart-items");
  const totalEl = document.getElementById("pos-total-amount");
  const countEl = document.getElementById("pos-items-count-label");
  const saveBtnMobile = document.getElementById("btn-save-order");
  const saveBtnDesktop = document.getElementById("btn-save-order-desktop");

  const isCartEmpty = state.cart.length === 0;

  // Toggle button disabled state and styling for both mobile & desktop
  [saveBtnMobile, saveBtnDesktop].forEach(btn => {
    if (!btn) return;
    btn.disabled = isCartEmpty;
    if (isCartEmpty) {
      btn.className = "w-full h-14 rounded-xl bg-slate-200 text-slate-400 cursor-not-allowed font-bold text-[16px] tracking-wide flex items-center justify-center gap-2 transition-all opacity-60";
    } else {
      btn.className = "w-full h-14 rounded-xl bg-primary text-white hover:bg-primary-hover active:scale-[0.99] cursor-pointer font-bold text-[16px] tracking-wide flex items-center justify-center gap-2 shadow-lg transition-all";
    }
  });

  if (isCartEmpty) {
    if (container) {
      container.innerHTML = `
        <div id="pos-empty-cart" class="py-4 text-center text-slate-400 text-sm font-medium">
          Tap an item or scan a barcode to add it
        </div>
      `;
    }
    if (totalEl) totalEl.textContent = "₹0.00";
    if (countEl) countEl.textContent = "0 items";
    return;
  }

  if (container) container.innerHTML = "";
  let totalAmount = 0;
  let totalUnits = 0;

  state.cart.forEach((item, index) => {
    const itemTotal = item.qty * item.unit_price;
    totalAmount += itemTotal;
    totalUnits += item.qty;

    const isExceeding = item.qty > item.stock;

    const row = document.createElement("div");
    row.className = "bg-slate-50 rounded-xl p-2.5 border border-slate-200 flex flex-col gap-1.5";
    row.innerHTML = `
      <div class="flex items-start justify-between gap-2">
        <div class="min-w-0">
          <span class="font-bold text-xs text-slate-900 truncate block">${item.name}</span>
          <span class="text-[11px] text-slate-500">₹${item.unit_price} each</span>
        </div>
        <button type="button" onclick="removeFromCart(${index})" class="text-slate-400 hover:text-red-600 transition-colors">
          <span class="material-symbols-outlined text-[18px]">delete</span>
        </button>
      </div>

      ${isExceeding ? `<div class="text-[11px] font-bold text-red-700 bg-red-100 px-2 py-0.5 rounded border border-red-200">Warning: Low stock (Stock: ${item.stock})</div>` : ''}

      <div class="flex items-center justify-between mt-1">
        <div class="flex items-center gap-1 bg-white border border-slate-300 rounded-lg p-0.5 shadow-sm">
          <button type="button" onclick="changeCartQty(${index}, -1)" class="w-8 h-8 rounded bg-slate-100 font-bold text-sm flex items-center justify-center hover:bg-slate-200 active:scale-95 transition-all">-</button>
          <span class="w-8 text-center font-bold text-sm text-slate-900 tabular-nums">${item.qty}</span>
          <button type="button" onclick="changeCartQty(${index}, 1)" class="w-8 h-8 rounded bg-primary text-white font-bold text-sm flex items-center justify-center hover:bg-primary-hover active:scale-95 transition-all">+</button>
        </div>
        <span class="font-bold text-sm text-slate-900 tabular-nums">₹${itemTotal.toFixed(2)}</span>
      </div>
    `;
    if (container) container.appendChild(row);
  });

  if (totalEl) totalEl.textContent = `₹${totalAmount.toFixed(2)}`;
  if (countEl) countEl.textContent = `${totalUnits} items (${state.cart.length} distinct)`;
}

function changeCartQty(index, delta) {
  if (state.cart[index]) {
    state.cart[index].qty += delta;
    if (state.cart[index].qty <= 0) {
      state.cart.splice(index, 1);
    }
    renderCart();
  }
}

function removeFromCart(index) {
  state.cart.splice(index, 1);
  renderCart();
}

document.getElementById("btn-clear-cart")?.addEventListener("click", () => {
  state.cart = [];
  showPosScanStatus("");
  renderCart();
});

// Repeat Last Order
document.getElementById("btn-repeat-last-order")?.addEventListener("click", async () => {
  try {
    const data = await apiFetch("/api/repeat-order");
    if (!data || !data.items || data.items.length === 0) {
      showToast("No previous order to repeat", true);
      return;
    }
    state.cart = data.items.map(it => ({
      product_id: it.product_id,
      name: it.name,
      unit_price: it.unit_price,
      stock: 99,
      qty: it.qty
    }));
    renderCart();
    showToast(`Loaded basket from Order #${data.order_id}`);
  } catch (err) {
    showToast("Could not repeat last order", true);
  }
});

// Not in stock -> Switch to Unmet tab with typed text prefilled
document.getElementById("btn-log-unmet-from-pos")?.addEventListener("click", () => {
  const query = (posSearchInput?.value || state.lastSearchTerm || "").trim();
  switchTab("unmet");
  if (query) {
    const unmetInput = document.getElementById("unmet-input-text");
    if (unmetInput) {
      unmetInput.value = query;
      unmetInput.focus();
    }
  }
});

function logUnmetDirect(text) {
  switchTab("unmet");
  const unmetInput = document.getElementById("unmet-input-text");
  if (unmetInput) {
    unmetInput.value = text;
    unmetInput.focus();
  }
}

// ---------------------------------------------------------------- POS BARCODE SCANNING
const POS_SCAN_DEFAULT_HINT = "Point the camera at a product barcode. Each scan adds one unit.";

const posScan = {
  scanner: null,
  scanning: false,
  starting: false,
  pausedByUnknown: false,
  audioCtx: null,
  unknownCode: "",
  openedForCamera: false,
  creating: false,
  lastCode: "",
  lastCodeAt: 0
};

function ensurePosScanAudio() {
  try {
    if (!posScan.audioCtx && (window.AudioContext || window.webkitAudioContext)) {
      posScan.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (posScan.audioCtx && posScan.audioCtx.state === "suspended") posScan.audioCtx.resume();
  } catch (_) {
    /* audio is optional */
  }
}

function posScanBeep(success = true) {
  try {
    const ctx = posScan.audioCtx;
    if (!ctx) return;
    if (ctx.state === "suspended") ctx.resume();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = success ? 880 : 240;
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.16);
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.17);
  } catch (_) {
    /* audio is optional */
  }
}

function posScanVibrate(ms = 25) {
  if (navigator.vibrate) {
    try { navigator.vibrate(ms); } catch (_) { /* ignore */ }
  }
}

function posScanFormats() {
  const F = window.Html5QrcodeSupportedFormats;
  if (!F) return undefined;
  return [F.EAN_13, F.EAN_8, F.UPC_A, F.UPC_E, F.CODE_128, F.CODE_39, F.ITF].filter(v => typeof v !== "undefined");
}

function showPosScanStatus(message, isError = false) {
  const el = document.getElementById("pos-scan-feedback");
  if (!el) return;
  if (!message) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = message;
  el.className = `mt-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold ${
    isError ? "border-red-200 bg-red-50 text-red-700" : "border-emerald-200 bg-emerald-50 text-emerald-800"
  }`;
}

function showPosScanModalStatus(message, isError = false) {
  const el = document.getElementById("pos-scan-last");
  if (!el) return;
  if (!message) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = message;
  el.className = `rounded-xl border px-3.5 py-2.5 text-xs font-semibold ${
    isError ? "border-red-200 bg-red-50 text-red-700" : "border-emerald-200 bg-emerald-50 text-emerald-800"
  }`;
}

function setPosScanCameraHint(message) {
  const el = document.getElementById("pos-scan-camera-hint");
  if (el) el.textContent = message;
}

function focusPosBarcodeInputIfDesktop() {
  try {
    if (window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
      document.getElementById("pos-barcode-input")?.focus({ preventScroll: true });
    }
  } catch (_) {
    /* ignore */
  }
}

async function posJsonRequest(url, options = {}) {
  let res;
  try {
    res = await fetch(url, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) }
    });
  } catch (_) {
    throw new Error("Could not reach the server. Check the connection and try again.");
  }
  let body = null;
  try { body = await res.json(); } catch (_) { body = null; }
  if (!res.ok) {
    const message = (body && (body.detail || body.message)) || `Request failed (${res.status})`;
    const error = new Error(message);
    error.status = res.status;
    error.body = body;
    throw error;
  }
  return body;
}

async function lookupPosBarcode(rawCode) {
  const code = String(rawCode || "").trim();
  try {
    const data = await posJsonRequest(`/api/barcode/${encodeURIComponent(code)}`);
    if (data && data.found && data.product) {
      return {
        found: true,
        code,
        product: data.product,
        live_stock: Math.max(0, Number(data.live_stock ?? data.product.stock ?? 0))
      };
    }
    return { found: false, code };
  } catch (err) {
    if (err.status === 404) return { found: false, code };
    throw err;
  }
}

function updatePosScanCameraUi() {
  const startBtn = document.getElementById("btn-pos-scan-start");
  if (startBtn) {
    startBtn.hidden = !window.isSecureContext || typeof Html5Qrcode === "undefined";
  }
}

function pausePosCamera() {
  if (!posScan.scanner || !posScan.scanning) return;
  try {
    posScan.scanner.pause(true);
    posScan.pausedByUnknown = true;
  } catch (_) {
    /* ignore */
  }
}

function resumePosCamera() {
  if (!posScan.scanner || !posScan.scanning || !posScan.pausedByUnknown) return;
  try {
    posScan.scanner.resume();
  } catch (_) {
    /* ignore */
  }
  posScan.pausedByUnknown = false;
}

async function startPosCamera() {
  if (posScan.scanning || posScan.starting) return;
  if (typeof Html5Qrcode === "undefined") {
    setPosScanCameraHint("Camera scanner failed to load. Use a USB scanner or type the barcode below.");
    return;
  }
  if (!window.isSecureContext) {
    setPosScanCameraHint("Camera access needs HTTPS on LAN (or open localhost). You can still use a USB scanner or type the barcode below.");
    return;
  }

  posScan.starting = true;
  setPosScanCameraHint(POS_SCAN_DEFAULT_HINT);
  try {
    ensurePosScanAudio();
    if (posScan.audioCtx && posScan.audioCtx.state === "suspended") {
      await posScan.audioCtx.resume();
    }
    if (!posScan.scanner) {
      posScan.scanner = new Html5Qrcode("pos-scan-reader", {
        formatsToSupport: posScanFormats(),
        experimentalFeatures: { useBarCodeDetectorIfSupported: true },
        verbose: false
      });
    }
    const qrbox = (vw, vh) => ({
      width: Math.floor(Math.min(vw * 0.85, 300)),
      height: Math.floor(Math.min(vh * 0.45, 160))
    });
    await posScan.scanner.start(
      { facingMode: "environment" },
      { fps: 10, qrbox, aspectRatio: 1.333 },
      onPosScanDecoded,
      () => {}
    );
    posScan.scanning = true;
    posScan.pausedByUnknown = false;
    document.getElementById("pos-scan-placeholder")?.classList.add("hidden");
    const stopBtn = document.getElementById("btn-pos-scan-stop");
    if (stopBtn) stopBtn.hidden = false;
    updatePosScanTorchVisibility();
  } catch (err) {
    console.error("POS camera start failed", err);
    const msg = String((err && err.message) || err);
    let hint = "Could not start the camera. You can still use a USB scanner or type the barcode below.";
    if (/permission|denied|notallowed/i.test(msg)) {
      hint = "Camera permission was denied. Allow camera access for this site and try again.";
    } else if (/notfound|devicesnotfound|no camera|requested device/i.test(msg)) {
      hint = "No camera was found on this device. Use a USB scanner or type the barcode below.";
    }
    setPosScanCameraHint(hint);
    document.getElementById("pos-scan-placeholder")?.classList.remove("hidden");
    const stopBtn = document.getElementById("btn-pos-scan-stop");
    if (stopBtn) stopBtn.hidden = true;
    const torchBtn = document.getElementById("btn-pos-scan-torch");
    if (torchBtn) torchBtn.hidden = true;
  } finally {
    posScan.starting = false;
  }
}

async function stopPosCamera() {
  if (!posScan.scanner || !posScan.scanning) return;
  try {
    await posScan.scanner.stop();
  } catch (_) {
    /* ignore */
  }
  posScan.scanning = false;
  posScan.pausedByUnknown = false;
  document.getElementById("pos-scan-placeholder")?.classList.remove("hidden");
  const stopBtn = document.getElementById("btn-pos-scan-stop");
  if (stopBtn) stopBtn.hidden = true;
  const torchBtn = document.getElementById("btn-pos-scan-torch");
  if (torchBtn) torchBtn.hidden = true;
}

function updatePosScanTorchVisibility() {
  const btn = document.getElementById("btn-pos-scan-torch");
  if (!btn) return;
  let caps = null;
  try {
    caps = posScan.scanner && posScan.scanner.getRunningTrackCapabilities
      ? posScan.scanner.getRunningTrackCapabilities()
      : null;
  } catch (_) {
    caps = null;
  }
  btn.hidden = !posScan.scanning || !caps || !("torch" in caps);
}

async function togglePosScanTorch() {
  if (!posScan.scanner || !posScan.scanning) return;
  const current = posScan.scanner.getRunningTrackSettings
    ? posScan.scanner.getRunningTrackSettings()
    : {};
  try {
    await posScan.scanner.applyVideoConstraints({ advanced: [{ torch: !current.torch }] });
  } catch (_) {
    showPosScanModalStatus("Torch is not available on this camera.", true);
  }
}

function onPosScanDecoded(text) {
  const code = String(text || "").trim();
  if (!code || posScan.pausedByUnknown) return;
  const now = Date.now();
  if (code === posScan.lastCode && now - posScan.lastCodeAt < 1400) return;
  posScan.lastCode = code;
  posScan.lastCodeAt = now;
  posScanVibrate(25);
  handlePosBarcode(code, { source: "camera" });
}

function updatePosScanSuccessStatus(product, qty, target) {
  const stock = Number(product.stock ?? 0);
  const low = qty > stock;
  const message = `Added ${product.name} ×${qty} · ₹${Number(product.selling_price || 0).toFixed(2)} each${low ? ` · Low stock (${stock})` : ""}`;
  if (target === "modal") showPosScanModalStatus(message, false);
  else showPosScanStatus(message, false);
}

async function handlePosBarcode(rawCode, options = {}) {
  const code = String(rawCode || "").trim();
  if (!code) return { found: false };
  const inModal = options.source === "camera" || options.source === "modal";

  try {
    const data = await lookupPosBarcode(code);
    if (data && data.found) {
      const product = {
        ...data.product,
        stock: Math.max(0, Number(data.live_stock ?? data.product.stock ?? 0))
      };
      addToCart(product);
      const cartItem = state.cart.find(it => it.product_id === product.product_id);
      const qty = cartItem ? cartItem.qty : 1;
      posScanBeep(true);
      posScanVibrate(25);
      updatePosScanSuccessStatus(product, qty, inModal ? "modal" : "panel");
      return { found: true, product, qty };
    }

    openPosUnknownProduct(code, { fromCamera: inModal });
    return { found: false };
  } catch (err) {
    const msg = (err && err.message) || "Could not look up barcode";
    if (inModal) showPosScanModalStatus(msg, true);
    else showPosScanStatus(msg, true);
    showToast(msg, true);
    return { error: true };
  }
}

function openPosScanner() {
  const dialog = document.getElementById("modal-pos-scan");
  if (!dialog) return;
  posScan.openedForCamera = true;
  posScan.lastCode = "";
  const manualInput = document.getElementById("pos-scan-manual-input");
  if (manualInput) manualInput.value = "";
  document.getElementById("pos-unknown-form")?.classList.add("hidden");
  document.getElementById("pos-scan-camera-panel")?.classList.remove("hidden");
  showPosScanModalStatus("");
  setPosScanCameraHint(POS_SCAN_DEFAULT_HINT);
  document.getElementById("pos-scan-placeholder")?.classList.remove("hidden");
  const stopBtn = document.getElementById("btn-pos-scan-stop");
  if (stopBtn) stopBtn.hidden = true;
  const torchBtn = document.getElementById("btn-pos-scan-torch");
  if (torchBtn) torchBtn.hidden = true;
  updatePosScanCameraUi();
  if (!dialog.open) openModal("modal-pos-scan");
  if (!window.isSecureContext) {
    setPosScanCameraHint("Camera access needs HTTPS on LAN (or open localhost). You can still use a USB scanner or type the barcode below.");
  } else if (typeof Html5Qrcode === "undefined") {
    setPosScanCameraHint("Camera scanner failed to load. Use a USB scanner or type the barcode below.");
  } else {
    startPosCamera();
  }
}

function openPosUnknownProduct(code, options = {}) {
  const dialog = document.getElementById("modal-pos-scan");
  if (!dialog) return;
  const fromCamera = !!options.fromCamera;
  posScan.unknownCode = code;
  posScan.openedForCamera = fromCamera;
  pausePosCamera();
  document.getElementById("pos-unknown-code").textContent = code;
  document.getElementById("pos-new-name").value = "";
  document.getElementById("pos-new-price").value = "40";
  document.getElementById("pos-new-stock").value = "1";
  document.getElementById("pos-new-category").value = "General";
  document.getElementById("pos-new-section").value = "counter";
  showPosScanModalStatus("");
  document.getElementById("pos-scan-camera-panel")?.classList.add("hidden");
  document.getElementById("pos-unknown-form")?.classList.remove("hidden");
  if (!dialog.open) openModal("modal-pos-scan");
  setTimeout(() => document.getElementById("pos-new-name")?.focus(), 50);
}

function cancelPosUnknownProduct() {
  document.getElementById("pos-unknown-form")?.classList.add("hidden");
  document.getElementById("pos-scan-camera-panel")?.classList.remove("hidden");
  posScan.unknownCode = "";
  showPosScanModalStatus("");
  if (posScan.openedForCamera) {
    resumePosCamera();
  } else {
    closeModal("modal-pos-scan");
    document.getElementById("pos-barcode-input")?.focus();
  }
}

async function createPosUnknownProduct() {
  if (posScan.creating) return;
  const code = posScan.unknownCode;
  if (!code) return;
  const nameInput = document.getElementById("pos-new-name");
  const priceInput = document.getElementById("pos-new-price");
  const stockInput = document.getElementById("pos-new-stock");
  const name = nameInput ? nameInput.value.trim() : "";
  const price = parseFloat(priceInput ? priceInput.value : "0");
  let stock = parseInt(stockInput ? stockInput.value : "0", 10);
  const category = document.getElementById("pos-new-category")?.value || "General";
  const shelfSection = document.getElementById("pos-new-section")?.value || "counter";

  if (!name) {
    showPosScanModalStatus("Enter a product name to register this barcode.", true);
    nameInput?.focus();
    return;
  }
  if (!Number.isFinite(price) || price <= 0) {
    showPosScanModalStatus("Enter a valid selling price (greater than 0).", true);
    priceInput?.focus();
    return;
  }
  if (!Number.isFinite(stock) || stock < 0) stock = 0;

  const btn = document.getElementById("btn-pos-unknown-create");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Registering…";
  }
  posScan.creating = true;
  try {
    const created = await posJsonRequest("/api/catalog", {
      method: "POST",
      body: JSON.stringify({
        name,
        price,
        stock,
        category,
        shelf_section: shelfSection,
        barcode: code
      })
    });

    let product = null;
    try {
      const lookup = await lookupPosBarcode(code);
      if (lookup && lookup.found) {
        product = { ...lookup.product, stock: Math.max(0, Number(lookup.live_stock ?? lookup.product.stock ?? 0)) };
      }
    } catch (_) {
      /* fall back to the create response below */
    }
    if (!product) {
      product = {
        product_id: created.product_id,
        name,
        selling_price: price,
        stock,
        barcode: code
      };
    }

    addToCart(product);
    const cartItem = state.cart.find(it => it.product_id === product.product_id);
    const qty = cartItem ? cartItem.qty : 1;
    posScanBeep(true);
    posScanVibrate(30);
    posScan.unknownCode = "";

    document.getElementById("pos-unknown-form")?.classList.add("hidden");
    document.getElementById("pos-scan-camera-panel")?.classList.remove("hidden");

    if (posScan.openedForCamera) {
      updatePosScanSuccessStatus(product, qty, "modal");
      resumePosCamera();
    } else {
      closeModal("modal-pos-scan");
      showPosScanStatus(`Registered & added: ${product.name} ×${qty} · ₹${Number(product.selling_price || 0).toFixed(2)} each`, false);
      showToast(`${name} registered and added to bill`);
      document.getElementById("pos-barcode-input")?.focus();
    }
    loadQuickpicks();
  } catch (err) {
    showPosScanModalStatus((err && err.message) || "Could not register product", true);
  } finally {
    posScan.creating = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Register & add";
    }
  }
}

document.getElementById("btn-pos-scan-camera")?.addEventListener("click", openPosScanner);
document.getElementById("btn-pos-scan-close")?.addEventListener("click", () => closeModal("modal-pos-scan"));
document.getElementById("btn-pos-scan-start")?.addEventListener("click", startPosCamera);
document.getElementById("btn-pos-scan-stop")?.addEventListener("click", stopPosCamera);
document.getElementById("btn-pos-scan-torch")?.addEventListener("click", togglePosScanTorch);
document.getElementById("btn-pos-scan-manual")?.addEventListener("click", () => {
  const input = document.getElementById("pos-scan-manual-input");
  const code = input ? input.value.trim() : "";
  if (!code) {
    showPosScanModalStatus("Enter a barcode number.", true);
    input?.focus();
    return;
  }
  input.value = "";
  handlePosBarcode(code, { source: "modal" });
});
document.getElementById("pos-scan-manual-input")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    document.getElementById("btn-pos-scan-manual")?.click();
  }
});
document.getElementById("btn-pos-unknown-cancel")?.addEventListener("click", cancelPosUnknownProduct);
document.getElementById("btn-pos-unknown-create")?.addEventListener("click", createPosUnknownProduct);
document.getElementById("pos-new-name")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    createPosUnknownProduct();
  }
});
document.getElementById("pos-barcode-input")?.addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  e.preventDefault();
  const input = e.currentTarget;
  const code = input.value.trim();
  if (!code) return;
  input.value = "";
  ensurePosScanAudio();
  handlePosBarcode(code, { source: "panel" }).then((result) => {
    if (!result || result.found || result.error) input.focus();
  });
});
document.getElementById("modal-pos-scan")?.addEventListener("close", () => {
  stopPosCamera();
  document.getElementById("pos-unknown-form")?.classList.add("hidden");
  document.getElementById("pos-scan-camera-panel")?.classList.remove("hidden");
  showPosScanModalStatus("");
  posScan.unknownCode = "";
  posScan.openedForCamera = false;
  posScan.creating = false;
});
window.addEventListener("pagehide", () => {
  if (posScan.scanner && posScan.scanning) {
    posScan.scanner.stop().catch(() => {});
  }
});

// SAVE ORDER handler for both mobile & desktop
async function handleSaveOrder() {
  if (state.cart.length === 0) {
    showToast("Cannot save an empty order", true);
    return;
  }

  const customerInput = document.getElementById("pos-customer-input");
  const phoneInput   = document.getElementById("pos-customer-phone");
  const customerName  = customerInput ? customerInput.value.trim() : "";
  const customerPhone = phoneInput ? phoneInput.value.trim() : "";

  if (!customerName) {
    showToast("Customer name is required", true);
    customerInput?.focus();
    return;
  }
  if (!customerPhone) {
    showToast("Phone number is required", true);
    phoneInput?.focus();
    return;
  }

  const items = state.cart.map(it => ({
    product_id: it.product_id,
    qty: it.qty
  }));

  try {
    const res = await apiFetch("/api/orders", {
      method: "POST",
      body: JSON.stringify({ items, customer_name: customerName, customer_phone: customerPhone })
    });

    const orderId = res.order_id;
    state.cart = [];
    renderCart();
    showPosScanStatus("");
    focusPosBarcodeInputIfDesktop();

    if (customerInput) customerInput.value = "";
    if (phoneInput)    phoneInput.value   = "";

    // Display completed customer purchase card with name and itemized details
    renderLastCustomerReceipt(res);

    // Refresh the history panel immediately
    await loadSalesHistory();

    // Show warnings if any
    if (res.warnings && res.warnings.length > 0) {
      res.warnings.forEach(w => showToast(w, true));
    }

    // Success toast with Undo (60 seconds countdown)
    showToast(`Order #${orderId} saved!`, false, orderId, 60);

    // Bug 6: Refresh Insights, Stock and header last updated without page reload
    await loadStock();
    await loadInsights();

  } catch (err) {
    showToast(err.message || "Failed to save order", true);
  }
}

let stateLastOrder = null;

function renderLastCustomerReceipt(orderData) {
  const card = document.getElementById("last-customer-order-card");
  if (!card || !orderData || !orderData.order_id) {
    if (card) card.classList.add("hidden");
    return;
  }
  stateLastOrder = orderData;

  const nameEl = document.getElementById("receipt-customer-name");
  if (nameEl) nameEl.textContent = orderData.customer_name || "Walk-in Customer";

  const metaEl = document.getElementById("receipt-order-meta");
  if (metaEl) {
    let timeStr = "Just now";
    if (orderData.created_at) {
      try {
        timeStr = new Date(orderData.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      } catch (e) {
        timeStr = orderData.created_at;
      }
    }
    metaEl.textContent = `Bill #${orderData.order_id} • ${timeStr}`;
  }

  const totalEl = document.getElementById("receipt-total-amount");
  if (totalEl) {
    const total = Number(orderData.total_amount || 0);
    totalEl.textContent = `₹${total.toFixed(2)}`;
  }

  const itemsContainer = document.getElementById("receipt-items-list");
  if (itemsContainer) {
    itemsContainer.innerHTML = "";
    const items = orderData.items || [];
    if (items.length === 0) {
      itemsContainer.innerHTML = `<p class="text-xs text-slate-500 italic">No items listed</p>`;
    } else {
      items.forEach(it => {
        const itemRow = document.createElement("div");
        itemRow.className = "flex items-center justify-between text-xs py-1 border-b border-slate-100 last:border-b-0";
        const unitPrice = Number(it.unit_price || 0);
        const lineTotal = Number(it.line_total != null ? it.line_total : (it.qty * unitPrice));
        itemRow.innerHTML = `
          <div class="min-w-0 pr-2">
            <span class="font-semibold text-slate-800 block truncate">${it.name || it.product_id}</span>
            <span class="text-[10px] text-slate-400">${it.qty} × ₹${unitPrice.toFixed(2)}</span>
          </div>
          <span class="font-bold text-slate-900 tabular-nums flex-shrink-0">₹${lineTotal.toFixed(2)}</span>
        `;
        itemsContainer.appendChild(itemRow);
      });
    }
  }

  card.classList.remove("hidden");
}

async function loadLastCustomerOrder() {
  try {
    const res = await apiFetch("/api/orders/last");
    if (res && res.order_id) {
      renderLastCustomerReceipt(res);
    }
  } catch (err) {
    console.error("Could not fetch last order:", err);
  }
}

// ---------------------------------------------------------------- Sales History Panel
async function loadSalesHistory() {
  const container = document.getElementById("pos-sales-history-list");
  const countBadge = document.getElementById("pos-history-count");
  if (!container) return;

  try {
    const orders = await apiFetch("/api/orders");
    if (countBadge) {
      countBadge.textContent = `${orders.length} sale${orders.length !== 1 ? "s" : ""}`;
    }
    renderSalesHistory(orders, container);
  } catch (err) {
    container.innerHTML = `<p class="text-xs text-red-500 text-center py-6">Could not load history.</p>`;
    console.error("loadSalesHistory error:", err);
  }
}

function renderSalesHistory(orders, container) {
  container.innerHTML = "";

  if (!orders || orders.length === 0) {
    container.innerHTML = `
      <div class="py-10 text-center flex flex-col items-center gap-2">
        <span class="material-symbols-outlined text-slate-300 text-[36px]">receipt_long</span>
        <p class="text-xs text-slate-400 font-medium">No recorded sales yet.<br>Record your first sale using the bill panel.</p>
      </div>`;
    return;
  }

  orders.forEach(order => {
    const isNamed = order.customer_name && order.customer_name !== "Walk-in Customer";
    const hasPhone = order.customer_phone && order.customer_phone.trim() !== "";
    const total = Number(order.total_amount || 0);
    const itemCount = (order.items || []).length;

    // Format time safely across all browsers
    let timeLabel = "";
    try {
      const rawDate = (order.created_at || "").replace(" ", "T");
      const d = new Date(rawDate);
      if (!isNaN(d.getTime())) {
        const today = new Date();
        const isToday = d.toDateString() === today.toDateString();
        timeLabel = isToday
          ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
          : d.toLocaleDateString([], { day: "numeric", month: "short" }) + " · " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      } else {
        timeLabel = order.created_at || "";
      }
    } catch (e) {
      timeLabel = order.created_at || "";
    }

    // Build items summary (first 2 items + "and X more")
    const items = order.items || [];
    let itemsSummary = "";
    if (items.length > 0) {
      const shown = items.slice(0, 2).map(it => it.name || it.product_id).join(", ");
      itemsSummary = items.length > 2 ? `${shown} & ${items.length - 2} more` : shown;
    }

    // Avatar initials
    let initials = "?";
    if (isNamed) {
      const parts = order.customer_name.trim().split(/\s+/).filter(Boolean);
      initials = parts.map(w => w[0]).slice(0, 2).join("").toUpperCase() || "?";
    }

    const row = document.createElement("div");
    row.className = "flex items-center gap-3 p-3 rounded-xl border border-slate-100 bg-slate-50 hover:bg-white hover:border-slate-200 transition-colors cursor-pointer group";
    row.setAttribute("data-order-id", order.order_id);

    // Build inner HTML safely — no raw JSON in attributes
    const avatarDiv = document.createElement("div");
    avatarDiv.className = `w-10 h-10 rounded-full flex-shrink-0 flex items-center justify-center font-bold text-sm ${isNamed ? "bg-teal-100 text-primary" : "bg-slate-200 text-slate-500"}`;
    avatarDiv.textContent = initials;

    const detailsDiv = document.createElement("div");
    detailsDiv.className = "flex-1 min-w-0";

    const topRow = document.createElement("div");
    topRow.className = "flex items-baseline justify-between gap-2";
    topRow.innerHTML = `
      <span class="font-bold text-sm text-slate-900 truncate">${isNamed ? order.customer_name : "Walk-in Customer"}</span>
      <span class="font-bold text-sm text-primary tabular-nums flex-shrink-0">₹${total.toFixed(2)}</span>
    `;

    const midRow = document.createElement("div");
    midRow.className = "flex items-center gap-2 mt-0.5 flex-wrap";
    if (hasPhone) {
      midRow.innerHTML += `<span class="inline-flex items-center gap-1 text-[11px] text-slate-600 font-medium">
        <span class="material-symbols-outlined text-[13px] text-slate-400">call</span>${order.customer_phone}
      </span>`;
    }
    if (itemsSummary) {
      const summSpan = document.createElement("span");
      summSpan.className = "text-[11px] text-slate-400 font-medium truncate";
      summSpan.textContent = itemsSummary;
      midRow.appendChild(summSpan);
    }

    const metaRow = document.createElement("div");
    metaRow.className = "flex items-center gap-1.5 mt-1";
    metaRow.innerHTML = `
      <span class="text-[10px] text-slate-400">#${order.order_id}</span>
      <span class="text-[10px] text-slate-300">·</span>
      <span class="text-[10px] text-slate-400">${timeLabel}</span>
      ${itemCount > 0 ? `<span class="text-[10px] text-slate-300">·</span><span class="text-[10px] text-slate-400">${itemCount} item${itemCount !== 1 ? "s" : ""}</span>` : ""}
    `;

    detailsDiv.appendChild(topRow);
    detailsDiv.appendChild(midRow);
    detailsDiv.appendChild(metaRow);

    row.appendChild(avatarDiv);
    row.appendChild(detailsDiv);

    // WhatsApp quick-share button (visible on mobile and on hover on desktop)
    if (isNamed || hasPhone) {
      const waBtn = document.createElement("button");
      waBtn.type = "button";
      waBtn.title = "Share bill on WhatsApp";
      waBtn.className = "w-8 h-8 rounded-lg bg-emerald-50 hover:bg-emerald-100 text-emerald-700 flex items-center justify-center flex-shrink-0 opacity-90 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity";
      waBtn.innerHTML = `<span class="material-symbols-outlined text-[16px]">send</span>`;
      waBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        shareSaleReceipt(order);
      });
      row.appendChild(waBtn);
    }

    // Click row to load sale into the receipt panel on the right
    row.addEventListener("click", () => {
      renderLastCustomerReceipt(order);
      document.getElementById("last-customer-order-card")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });

    container.appendChild(row);
  });
}

function shareSaleReceipt(order) {
  const cust = order.customer_name || "Customer";
  const phone = order.customer_phone ? `\nPhone: ${order.customer_phone}` : "";
  const itemsText = (order.items || [])
    .map(it => `• ${it.name} (${it.qty}x) - ₹${Number(it.line_total != null ? it.line_total : it.qty * it.unit_price).toFixed(2)}`)
    .join("\n");
  const msg = `*Bill #${order.order_id} — Kirana Store*\nCustomer: ${cust}${phone}\n\n*Items Purchased:*\n${itemsText}\n\n*Total: ₹${Number(order.total_amount).toFixed(2)}*\nThank you for shopping with us!`;
  const cleanDigits = (order.customer_phone || "").replace(/\D/g, "");
  const waUrl = cleanDigits.length >= 10
    ? `https://wa.me/${cleanDigits.length === 10 ? '91' + cleanDigits : cleanDigits}?text=${encodeURIComponent(msg)}`
    : `https://wa.me/?text=${encodeURIComponent(msg)}`;
  window.open(waUrl, "_blank");
}
window.shareSaleReceipt = shareSaleReceipt;

function repeatLastCustomerOrder() {
  if (!stateLastOrder || !stateLastOrder.items || stateLastOrder.items.length === 0) {
    showToast("No previous items to repeat", true);
    return;
  }
  stateLastOrder.items.forEach(it => {
    const existing = state.cart.find(c => c.product_id === it.product_id);
    if (existing) {
      existing.qty += it.qty;
    } else {
      state.cart.push({
        product_id: it.product_id,
        name: it.name || it.product_id,
        selling_price: it.unit_price || 0,
        qty: it.qty
      });
    }
  });
  renderCart();
  showToast("Repeated items from last sale into cart");
}

function shareLastCustomerReceipt() {
  if (!stateLastOrder || !stateLastOrder.order_id) {
    showToast("No recent bill to share", true);
    return;
  }
  const cust = stateLastOrder.customer_name || "Customer";
  const itemsText = (stateLastOrder.items || [])
    .map(it => `• ${it.name} (${it.qty}x) - ₹${(it.line_total != null ? it.line_total : it.qty * it.unit_price).toFixed(2)}`)
    .join("\n");
  const msg = `*Bill #${stateLastOrder.order_id} - Kirana Store*\nCustomer: ${cust}\n\n*Items Purchased:*\n${itemsText}\n\n*Total: ₹${Number(stateLastOrder.total_amount).toFixed(2)}*\nThank you for shopping with us!`;
  
  const waUrl = `https://wa.me/?text=${encodeURIComponent(msg)}`;
  window.open(waUrl, "_blank");
}

window.repeatLastCustomerOrder = repeatLastCustomerOrder;
window.shareLastCustomerReceipt = shareLastCustomerReceipt;

document.getElementById("btn-save-order")?.addEventListener("click", handleSaveOrder);
document.getElementById("btn-save-order-desktop")?.addEventListener("click", handleSaveOrder);

// Undo Order handler
async function triggerUndoOrder(orderId, toastEl) {
  try {
    const res = await apiFetch(`/api/orders/${orderId}/undo`, { method: "POST" });
    if (toastEl) toastEl.remove();
    showToast(res.message || `Order #${orderId} reversed`);
    // Bug 6: Refresh Insights, Stock and header last updated without page reload
    await loadStock();
    await loadInsights();
    await loadLastCustomerOrder();
    await loadSalesHistory();
  } catch (err) {
    showToast(err.message || "Failed to undo order", true);
  }
}


// ---------------------------------------------------------------- TAB 4: UNMET DEMAND
function changeUnmetQty(delta) {
  const input = document.getElementById("unmet-input-qty");
  if (input) {
    input.value = Math.max(1, parseInt(input.value || "1", 10) + delta);
  }
}

document.getElementById("btn-submit-unmet")?.addEventListener("click", async () => {
  const textInput = document.getElementById("unmet-input-text");
  const qtyInput = document.getElementById("unmet-input-qty");
  const text = textInput?.value.trim();
  const qty = parseInt(qtyInput?.value || "1", 10);

  if (!text) {
    showToast("Please enter an item name", true);
    return;
  }

  try {
    await apiFetch("/api/unmet", {
      method: "POST",
      body: JSON.stringify({ text, qty })
    });
    textInput.value = "";
    qtyInput.value = "1";
    showToast("Customer request logged");
    loadUnmet();
  } catch (err) {
    showToast("Failed to log request", true);
  }
});

function switchUnmetSubTab(subTab) {
  state.unmetSubTab = subTab;
  const tabs = {
    not_in_catalog: document.getElementById("tab-unmet-not-in-catalog"),
    out_of_stock: document.getElementById("tab-unmet-out-of-stock"),
    in_stock: document.getElementById("tab-unmet-in-stock")
  };

  Object.entries(tabs).forEach(([key, btn]) => {
    if (!btn) return;
    if (key === subTab) {
      btn.classList.add("bg-white", "text-primary", "shadow-sm");
      btn.classList.remove("text-slate-600");
    } else {
      btn.classList.remove("bg-white", "text-primary", "shadow-sm");
      btn.classList.add("text-slate-600");
    }
  });

  loadUnmet();
}

async function loadUnmet() {
  try {
    const data = await apiFetch("/api/unmet");
    document.getElementById("unmet-not-in-catalog-count").textContent = data.not_in_catalog.length;
    document.getElementById("unmet-out-of-stock-count").textContent = data.out_of_stock.length;
    const inStockCount = document.getElementById("unmet-in-stock-count");
    if (inStockCount) inStockCount.textContent = (data.in_stock || []).length;

    // Update summary card on insights if exists
    const missedSummary = document.getElementById("missed-sales-summary");
    if (missedSummary) {
      const topUnmet = data.not_in_catalog[0] || data.out_of_stock[0];
      if (topUnmet) {
        missedSummary.innerHTML = `<strong>${escapeHtml(topUnmet.name)}</strong> asked ${topUnmet.request_count || topUnmet.count} times. Est. lost sales: <strong class="text-red-600">₹${topUnmet.estimated_lost_sales}</strong>`;
      }
    }

    const items = state.unmetSubTab === "not_in_catalog"
      ? data.not_in_catalog
      : (state.unmetSubTab === "out_of_stock" ? data.out_of_stock : (data.in_stock || []));
    renderUnmetList(items);
  } catch (err) {
    console.error("Unmet load error:", err);
  }
}

function renderUnmetList(items) {
  const container = document.getElementById("unmet-list-container");
  if (!container) return;
  container.innerHTML = "";

  if (!items || items.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-400 text-center py-8">No unmet requests recorded in this section.</p>`;
    return;
  }

  items.forEach(it => {
    const card = document.createElement("div");
    card.className = "bg-white rounded-xl p-4 border border-slate-200 shadow-sm flex flex-col gap-2.5";
    
    const isNotInCatalog = state.unmetSubTab === "not_in_catalog";
    const asks = it.request_count || it.count;
    const units = it.total_qty || it.count;
    const safeNameForJs = String(it.name || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    const actionHtml = isNotInCatalog
      ? `<button type="button" onclick="openCatalogModal('${safeNameForJs}', ${Number(it.estimated_price) || 40})" class="min-h-[44px] rounded-xl bg-primary hover:bg-primary-hover text-white font-bold text-xs tap-active flex items-center justify-center gap-1.5 shadow-sm mt-1 transition-colors">
           <span class="material-symbols-outlined text-[16px]">add_circle</span>
           Add to Catalog
         </button>`
      : `<button type="button" onclick="switchTab('stock')" class="min-h-[44px] rounded-xl bg-slate-100 hover:bg-slate-200 text-primary font-bold text-xs tap-active flex items-center justify-center gap-1.5 border border-slate-200 mt-1 transition-colors">
           <span class="material-symbols-outlined text-[16px]">inventory_2</span>
           ${state.unmetSubTab === "in_stock" ? "View in Stock" : "Manage in Stock"}
         </button>`;

    card.innerHTML = `
      <div class="flex items-start justify-between gap-2">
        <div class="min-w-0">
          <h4 class="font-bold text-sm text-slate-900 truncate">${escapeHtml(it.name)}</h4>
          <span class="text-xs text-slate-500">${escapeHtml(it.category || "General")} • Asked ${asks} time${asks === 1 ? "" : "s"}${units !== asks ? ` • ${units} units` : ""}</span>
        </div>
        <div class="text-right flex-shrink-0">
          <span class="text-xs text-slate-400 block">Est. Lost Sales</span>
          <span class="font-bold text-sm text-red-600 tabular-nums">₹${it.estimated_lost_sales}</span>
        </div>
      </div>
      <p class="text-xs text-slate-600 bg-slate-50 px-3 py-1.5 rounded-lg border border-slate-100">${escapeHtml(it.note || "")}</p>
      ${it.needs_review && !it.manual_override ? `<p class="text-[11px] font-semibold text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-1.5">Please check this match in Demand Intelligence.</p>` : ""}
      ${actionHtml}
    `;
    container.appendChild(card);
  });
}


// ---------------------------------------------------------------- DEMAND INTELLIGENCE
const DEMAND_STATUS_STYLES = {
  missing_from_catalog: {
    badge: "bg-amber-50 text-amber-800 border-amber-200",
    bar: "bg-amber-400",
    dot: "text-amber-500"
  },
  out_of_stock: {
    badge: "bg-red-50 text-red-700 border-red-200",
    bar: "bg-red-500",
    dot: "text-red-500"
  },
  in_stock: {
    badge: "bg-emerald-50 text-emerald-700 border-emerald-200",
    bar: "bg-primary",
    dot: "text-primary"
  }
};

async function loadDemandIntelligence() {
  try {
    const data = await apiFetch("/api/demand-intelligence");
    state.demandData = data;

    const emptyEl = document.getElementById("demand-empty");
    const contentEl = document.getElementById("demand-content");
    if (!data.has_data) {
      if (emptyEl) {
        emptyEl.classList.remove("hidden");
        emptyEl.classList.add("flex");
      }
      if (contentEl) contentEl.classList.add("hidden");
      return;
    }

    if (emptyEl) {
      emptyEl.classList.add("hidden");
      emptyEl.classList.remove("flex");
    }
    if (contentEl) contentEl.classList.remove("hidden");

    document.getElementById("demand-stat-total").textContent = data.total_requests;
    document.getElementById("demand-stat-total-sub").textContent = `${data.total_quantity} unit${data.total_quantity === 1 ? "" : "s"} asked`;

    document.getElementById("demand-stat-groups").textContent = data.total_groups;
    document.getElementById("demand-stat-groups-sub").textContent = `${data.total_requests} request${data.total_requests === 1 ? "" : "s"} grouped`;

    document.getElementById("demand-stat-missing").textContent = data.missing_groups;
    document.getElementById("demand-stat-missing-sub").textContent = data.missing_groups
      ? `${data.missing_requests} request${data.missing_requests === 1 ? "" : "s"} for missing items`
      : "nothing missing right now";

    document.getElementById("demand-stat-oos").textContent = data.out_of_stock_groups;
    document.getElementById("demand-stat-oos-sub").textContent = data.out_of_stock_groups
      ? `${data.out_of_stock_requests} request${data.out_of_stock_requests === 1 ? "" : "s"} while out of stock`
      : "no stock shortages reported";

    const generatedEl = document.getElementById("demand-generated-at");
    if (generatedEl && data.generated_at) {
      const updated = new Date(data.generated_at);
      generatedEl.textContent = isNaN(updated.getTime()) ? "" : `Updated ${updated.toLocaleString()}`;
    }

    renderDemandBarChart(data.most_requested || []);
    renderDemandTrendChart(data.demand_trend || []);
    renderDemandOpportunities(data.groups || []);
    renderDemandRecommendations(data.recommendations || []);
  } catch (err) {
    console.error("Demand intelligence load error:", err);
  }
}

function renderDemandBarChart(items) {
  const container = document.getElementById("demand-bar-chart");
  if (!container) return;
  container.innerHTML = "";

  if (!items || items.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-400 text-center py-8">No requests to chart yet.</p>`;
    return;
  }

  const maxCount = Math.max(...items.map(it => Number(it.request_count) || 0), 1);
  items.forEach(it => {
    const count = Number(it.request_count) || 0;
    const units = Number(it.total_qty) || count;
    const pct = Math.max(6, Math.round((count / maxCount) * 100));
    const style = DEMAND_STATUS_STYLES[it.status] || DEMAND_STATUS_STYLES.in_stock;
    const row = document.createElement("div");
    row.className = "flex flex-col gap-1";
    row.innerHTML = `
      <div class="flex items-center justify-between gap-2 text-xs">
        <span class="font-semibold text-slate-700 truncate" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</span>
        <span class="font-bold text-slate-900 tabular-nums flex-shrink-0">${count} ask${count === 1 ? "" : "s"}${units !== count ? ` <span class="text-slate-400 font-normal">(${units} units)</span>` : ""}</span>
      </div>
      <div class="h-2.5 rounded-full bg-slate-100 overflow-hidden">
        <div class="h-full rounded-full ${style.bar}" style="width: ${pct}%"></div>
      </div>
    `;
    container.appendChild(row);
  });
}

function renderDemandTrendChart(series) {
  const container = document.getElementById("demand-trend-chart");
  if (!container) return;
  container.innerHTML = "";

  const rangeEl = document.getElementById("demand-trend-range");
  if (rangeEl && series && series.length) {
    rangeEl.textContent = `last ${series.length} days`;
  }

  if (!series || series.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-400 text-center py-8">No dated requests yet.</p>`;
    return;
  }

  const counts = series.map(point => Number(point.count) || 0);
  const maxCount = Math.max(...counts, 1);
  const width = 500;
  const height = 210;
  const padLeft = 34;
  const padRight = 18;
  const padTop = 20;
  const padBottom = 34;
  const plotWidth = width - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;
  const lastIndex = Math.max(series.length - 1, 1);

  const points = series.map((point, index) => {
    const x = series.length === 1
      ? padLeft + plotWidth / 2
      : padLeft + (index / lastIndex) * plotWidth;
    const value = Number(point.count) || 0;
    const y = padTop + plotHeight - (value / maxCount) * plotHeight;
    return { x, y, value, label: point.label || point.date || "" };
  });

  let gridHtml = "";
  const gridSteps = 4;
  for (let g = 0; g <= gridSteps; g++) {
    const gy = padTop + plotHeight - (g / gridSteps) * plotHeight;
    const value = Math.round((g / gridSteps) * maxCount);
    gridHtml += `
      <line x1="${padLeft}" y1="${gy.toFixed(1)}" x2="${width - padRight}" y2="${gy.toFixed(1)}" stroke="#E2E8F0" stroke-dasharray="3 3" stroke-width="1" />
      <text x="${padLeft - 8}" y="${(gy + 4).toFixed(1)}" font-size="10" font-weight="600" text-anchor="end" fill="#94A3B8">${value}</text>
    `;
  }

  const linePoints = points.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const areaPoints = `${padLeft},${(padTop + plotHeight).toFixed(1)} ${linePoints} ${(padLeft + plotWidth).toFixed(1)},${(padTop + plotHeight).toFixed(1)}`;

  const labelEvery = Math.max(1, Math.ceil(series.length / 5));
  let xLabelsHtml = "";
  points.forEach((p, index) => {
    if (index % labelEvery === 0 || index === points.length - 1) {
      xLabelsHtml += `<text x="${p.x.toFixed(1)}" y="${(height - 10).toFixed(1)}" font-size="10" font-weight="600" text-anchor="middle" fill="#64748B">${escapeHtml(p.label)}</text>`;
    }
  });

  let pointsHtml = "";
  points.forEach(p => {
    const showValue = p.value > 0 || points.length <= 7;
    pointsHtml += `
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4" fill="#FFFFFF" stroke="#2563EB" stroke-width="2.5"><title>${escapeHtml(p.label)}: ${p.value} request${p.value === 1 ? "" : "s"}</title></circle>
      ${showValue && p.value > 0 ? `<text x="${p.x.toFixed(1)}" y="${(p.y - 9).toFixed(1)}" font-size="10" font-weight="700" text-anchor="middle" fill="#1E40AF">${p.value}</text>` : ""}
    `;
  });

  const svgHtml = `
    <svg viewBox="0 0 ${width} ${height}" class="w-full h-auto" role="img" aria-label="Customer request trend">
      <defs>
        <linearGradient id="demandTrendFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#3B82F6" stop-opacity="0.20"/>
          <stop offset="100%" stop-color="#3B82F6" stop-opacity="0.02"/>
        </linearGradient>
      </defs>
      ${gridHtml}
      <polygon points="${areaPoints}" fill="url(#demandTrendFill)" />
      ${points.length > 1 ? `<polyline fill="none" stroke="#2563EB" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" points="${linePoints}" />` : ""}
      ${pointsHtml}
      ${xLabelsHtml}
    </svg>
  `;
  container.innerHTML = svgHtml;
}

function renderDemandOpportunities(groups) {
  const container = document.getElementById("demand-opportunities-list");
  if (!container) return;
  container.innerHTML = "";

  if (!groups || groups.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-400 text-center py-8">No demand groups to show.</p>`;
    return;
  }

  const products = (state.demandData && state.demandData.catalog_products) || [];

  groups.forEach(group => {
    const statusStyle = DEMAND_STATUS_STYLES[group.status] || DEMAND_STATUS_STYLES.in_stock;
    const isInStock = group.status === "in_stock";
    const selectedId = group.product_id || "__missing__";
    const optionsHtml = [
      `<option value="__missing__" ${selectedId === "__missing__" ? "selected" : ""}>Not in catalogue</option>`,
      ...products.map(product => {
        const label = `${product.name}${Number(product.stock) <= 0 ? " (out of stock)" : ""}`;
        return `<option value="${escapeHtml(product.product_id)}" ${selectedId === product.product_id ? "selected" : ""}>${escapeHtml(label)}</option>`;
      })
    ].join("");

    const variants = (group.variants || []).slice(0, 3).map(v => `“${escapeHtml(v.text)}”`).join(", ");
    const lostSales = Number(group.estimated_lost_sales) || 0;
    const reviewLine = group.needs_review && !group.manual_override
      ? `<p class="text-[11px] font-semibold text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-1.5">Please confirm this match, or choose the right item below.</p>`
      : "";

    const card = document.createElement("div");
    card.className = `rounded-xl p-4 border shadow-sm flex flex-col gap-2.5 ${
      isInStock ? "bg-slate-50/80 border-slate-200" : "bg-white border-slate-200"
    }`;
    card.innerHTML = `
      <div class="flex items-start justify-between gap-2 flex-wrap">
        <div class="min-w-0">
          <div class="flex items-center gap-2 flex-wrap">
            <h4 class="font-bold text-sm text-slate-900">${escapeHtml(group.name)}</h4>
            <span class="text-[10px] font-bold px-2 py-0.5 rounded-full border ${statusStyle.badge}">${escapeHtml(group.status_label || "")}</span>
            ${group.manual_override ? `<span class="text-[10px] font-bold px-2 py-0.5 rounded-full border bg-teal-50 text-primary border-teal-200">Manual match</span>` : ""}
          </div>
          <span class="text-xs text-slate-500">Asked ${group.request_count} time${group.request_count === 1 ? "" : "s"} • ${group.total_qty} unit${group.total_qty === 1 ? "" : "s"} • ${escapeHtml(group.category || "General")}</span>
        </div>
        <div class="text-right flex-shrink-0">
          <span class="text-[11px] text-slate-400 block">Est. Lost Sales</span>
          <span class="font-bold text-sm ${lostSales > 0 ? "text-red-600" : "text-slate-400"} tabular-nums">₹${lostSales.toFixed(2)}</span>
        </div>
      </div>
      <p class="text-xs text-slate-600 bg-slate-50 px-3 py-1.5 rounded-lg border border-slate-100">${escapeHtml(group.note || "")}</p>
      ${variants ? `<p class="text-[11px] text-slate-400">Customer wording: ${variants}</p>` : ""}
      ${reviewLine}
      <div class="flex flex-col sm:flex-row sm:items-center gap-2 pt-0.5 print:hidden">
        <label class="text-[11px] font-bold text-slate-500 flex-shrink-0" for="demand-match-${group.group_key}">Match to catalogue:</label>
        <select id="demand-match-${group.group_key}" class="flex-1 min-w-0 h-9 px-2.5 bg-white text-xs font-semibold text-slate-800 rounded-lg border border-slate-300 focus:outline-none focus:border-primary">
          ${optionsHtml}
        </select>
        <button type="button" onclick="saveDemandMatch('${group.group_key}')" class="h-9 px-3 rounded-lg bg-primary hover:bg-primary-hover text-white text-xs font-bold tap-active transition-colors">Apply</button>
        ${group.manual_override ? `<button type="button" onclick="resetDemandMatch('${group.group_key}')" class="h-9 px-3 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold border border-slate-200 transition-colors">Reset</button>` : ""}
        ${group.status === "missing_from_catalog" ? `<button type="button" onclick="openCatalogModal('${String(group.name || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'")}', ${Number(group.estimated_price) || 40})" class="h-9 px-3 rounded-lg bg-amber-50 hover:bg-amber-100 text-amber-800 text-xs font-bold border border-amber-200 transition-colors">Add to Catalog</button>` : ""}
      </div>
    `;
    container.appendChild(card);
  });
}

function renderDemandRecommendations(recommendations) {
  const container = document.getElementById("demand-recommendations");
  if (!container) return;
  container.innerHTML = "";

  if (!recommendations || recommendations.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-400">No recommendations yet.</p>`;
    return;
  }

  recommendations.forEach((text, index) => {
    const row = document.createElement("div");
    row.className = "flex items-start gap-2.5 bg-slate-50 rounded-xl p-3 border border-slate-100";
    row.innerHTML = `
      <span class="material-symbols-outlined text-primary text-[18px] flex-shrink-0 mt-0.5">${index === 0 ? "priority_high" : "arrow_forward"}</span>
      <p class="text-xs text-slate-700 font-medium leading-relaxed">${escapeHtml(text)}</p>
    `;
    container.appendChild(row);
  });
}

function findDemandGroup(groupKey) {
  return ((state.demandData && state.demandData.groups) || []).find(g => g.group_key === groupKey);
}

async function saveDemandMatch(groupKey) {
  const select = document.getElementById(`demand-match-${groupKey}`);
  if (!select) return;
  const value = select.value;
  const group = findDemandGroup(groupKey);
  const action = value === "__missing__" ? "missing" : "match";
  try {
    await apiFetch("/api/demand/override", {
      method: "POST",
      body: JSON.stringify({
        group_key: groupKey,
        sample_text: group ? group.name : "",
        action,
        product_id: action === "match" ? value : null
      })
    });
    showToast(action === "missing" ? "Marked as not in catalogue" : "Match updated");
    await loadDemandIntelligence();
  } catch (err) {
    // apiFetch already surfaces the error toast
  }
}

async function resetDemandMatch(groupKey) {
  try {
    await apiFetch("/api/demand/override", {
      method: "POST",
      body: JSON.stringify({ group_key: groupKey, action: "clear" })
    });
    showToast("Automatic match restored");
    await loadDemandIntelligence();
  } catch (err) {
    // apiFetch already surfaces the error toast
  }
}

async function submitDemandQuickRequest() {
  const input = document.getElementById("demand-quick-input");
  const qtyInput = document.getElementById("demand-quick-qty");
  const text = input ? input.value.trim() : "";
  const qty = parseInt(qtyInput?.value || "1", 10) || 1;
  if (!text) {
    showToast("Please enter an item name", true);
    return;
  }
  try {
    await apiFetch("/api/unmet", {
      method: "POST",
      body: JSON.stringify({ text, qty })
    });
    if (input) input.value = "";
    if (qtyInput) qtyInput.value = "1";
    showToast("Customer request logged");
    await loadDemandIntelligence();
  } catch (err) {
    showToast("Failed to log request", true);
  }
}

document.getElementById("btn-demand-quick-log")?.addEventListener("click", submitDemandQuickRequest);
document.getElementById("demand-quick-input")?.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    submitDemandQuickRequest();
  }
});


// ---------------------------------------------------------------- TAB 5: GROUPS
function switchGroupsSubTab(subTab) {
  state.groupsSubTab = subTab;
  ["fast", "slow", "profit"].forEach(t => {
    const btn = document.getElementById(`subtab-${t}`);
    if (t === subTab) {
      btn?.classList.add("bg-white", "text-primary", "shadow-sm");
      btn?.classList.remove("text-slate-600");
    } else {
      btn?.classList.remove("bg-white", "text-primary", "shadow-sm");
      btn?.classList.add("text-slate-600");
    }
  });

  if (state.groupsData) renderGroupsList();
}

async function loadGroups() {
  try {
    const data = await apiFetch("/api/groups");
    state.groupsData = data;
    document.getElementById("groups-locked-capital").textContent = `₹${data.money_tied_up_slow_stock.toLocaleString('en-IN')}`;
    renderGroupsList();
    renderBusyHours(data.heatmap);
  } catch (err) {
    console.error("Groups load error:", err);
  }
}

function renderGroupsList() {
  const container = document.getElementById("groups-products-list");
  if (!container) return;
  container.innerHTML = "";

  const items = state.groupsSubTab === "fast" 
    ? state.groupsData.fast_sellers 
    : (state.groupsSubTab === "slow" ? state.groupsData.slow_movers : state.groupsData.most_profitable);

  if (!items || items.length === 0) {
    container.innerHTML = `<p class="text-sm text-slate-400 text-center py-6">No data available.</p>`;
    return;
  }

  items.forEach(it => {
    const card = document.createElement("div");
    card.className = "bg-white rounded-xl p-3.5 border border-slate-200 shadow-sm flex items-center justify-between gap-2";
    card.innerHTML = `
      <div class="flex items-center gap-2.5 min-w-0">
        <div class="w-10 h-10 rounded-xl bg-slate-100 flex items-center justify-center text-primary flex-shrink-0">
          <span class="material-symbols-outlined text-[20px]">${getCategoryIcon(it.category)}</span>
        </div>
        <div class="min-w-0">
          <h4 class="font-bold text-sm text-slate-900 truncate">${it.name}</h4>
          <span class="text-xs text-slate-500">${it.category} • Margin: ${it.margin_pct}%</span>
        </div>
      </div>
      <div class="text-right flex-shrink-0">
        <span class="font-bold text-sm text-slate-900 block tabular-nums">${it.units_per_day} <span class="text-xs font-normal text-slate-400">units/day</span></span>
        <span class="text-[11px] text-slate-500">Stock: ${it.stock}</span>
      </div>
    `;
    container.appendChild(card);
  });
}

// Bug 1: Busy-hours heatmap. Cells shaded by order count (lightest = quiet, darkest = busiest),
// weekday rows and hour columns, plus the tip line "Busiest <hours> on <days>" computed from the data.
function renderBusyHours(heatmap) {
  const container = document.getElementById("busy-hours-heatmap");
  const tipEl = document.getElementById("busy-hours-tip-text");
  if (!container) return;
  container.innerHTML = "";

  if (!heatmap || !heatmap.days || heatmap.days.length === 0) {
    container.innerHTML = `<div class="p-6 text-center text-slate-400 text-xs">No order volume data available.</div>`;
    return;
  }

  const hours = heatmap.hours || ["8a", "9a", "10a", "11a", "12p", "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p"];
  const maxCount = heatmap.max_count || 12;

  // Update tip text
  if (tipEl) {
    tipEl.textContent = heatmap.busiest_tip || "Busiest 6 PM to 8 PM on Sun & Sat";
  }

  // Create table grid structure
  const table = document.createElement("table");
  table.className = "w-full border-collapse select-none";

  // Table Header Row: Hour labels
  let theadHtml = `
    <thead>
      <tr>
        <th class="w-10 pb-2 text-left text-[11px] font-bold text-slate-400">Day</th>
  `;
  hours.forEach(h => {
    theadHtml += `<th class="pb-2 text-center text-[10px] sm:text-[11px] font-bold text-slate-500">${h}</th>`;
  });
  theadHtml += `</tr></thead>`;

  // Table Body Rows: Weekdays (Mon-Sun)
  let tbodyHtml = `<tbody class="divide-y divide-slate-100">`;
  heatmap.days.forEach(d => {
    tbodyHtml += `
      <tr class="hover:bg-slate-50/50">
        <td class="py-1 text-xs font-bold text-slate-600">${d.day}</td>
    `;

    d.counts.forEach((count, idx) => {
      const hr = hours[idx] || "";
      const ratio = maxCount > 0 ? count / maxCount : 0;

      // Color shading from lightest (quiet) to darkest (busiest)
      let cellBg = "bg-slate-100 text-slate-500";
      if (ratio >= 0.85) {
        cellBg = "bg-teal-700 text-white font-bold";
      } else if (ratio >= 0.65) {
        cellBg = "bg-teal-600 text-white font-semibold";
      } else if (ratio >= 0.45) {
        cellBg = "bg-teal-400 text-teal-950 font-semibold";
      } else if (ratio >= 0.25) {
        cellBg = "bg-teal-200 text-teal-900";
      } else if (ratio > 0.10) {
        cellBg = "bg-teal-50 text-teal-800";
      }

      tbodyHtml += `
        <td class="p-0.5 text-center">
          <div title="${d.day} at ${hr}: ${count} orders" class="h-6 sm:h-7 min-w-[20px] rounded flex items-center justify-center text-[10px] sm:text-xs transition-colors ${cellBg}">
            ${count}
          </div>
        </td>
      `;
    });

    tbodyHtml += `</tr>`;
  });
  tbodyHtml += `</tbody>`;

  table.innerHTML = theadHtml + tbodyHtml;
  container.appendChild(table);
}


// ---------------------------------------------------------------- MODALS LOGIC
function openModal(modalId) {
  const dialog = document.getElementById(modalId);
  if (dialog) dialog.showModal();
}

function closeModal(modalId) {
  const dialog = document.getElementById(modalId);
  if (dialog) dialog.close();
}

// Adjust Modal
function openAdjustModal(productId, productName, currentStock) {
  state.adjustModal.productId = productId;
  state.adjustModal.delta = 0;
  state.adjustModal.reason = "Count correction";

  document.getElementById("modal-adjust-title").textContent = `Adjust: ${productName}`;
  document.getElementById("modal-adjust-current-label").textContent = `Current stock: ${currentStock}`;
  document.getElementById("modal-adjust-delta").textContent = "0";

  document.querySelectorAll(".adjust-reason-btn").forEach((btn, idx) => {
    // Default highlight 'Count correction' if stock was negative, else 'Damage'
    const isCountCorrection = btn.textContent.includes("Count correction");
    btn.classList.toggle("bg-primary", isCountCorrection);
    btn.classList.toggle("text-white", isCountCorrection);
    btn.classList.toggle("bg-slate-100", !isCountCorrection);
    btn.classList.toggle("text-slate-800", !isCountCorrection);
  });

  openModal("modal-adjust");
}

function changeAdjustDelta(delta) {
  state.adjustModal.delta += delta;
  const label = document.getElementById("modal-adjust-delta");
  if (label) {
    const sign = state.adjustModal.delta > 0 ? "+" : "";
    label.textContent = `${sign}${state.adjustModal.delta}`;
  }
}

function selectAdjustReason(btn, reason) {
  state.adjustModal.reason = reason;
  document.querySelectorAll(".adjust-reason-btn").forEach(b => {
    b.classList.remove("bg-primary", "text-white");
    b.classList.add("bg-slate-100", "text-slate-800");
  });
  btn.classList.remove("bg-slate-100", "text-slate-800");
  btn.classList.add("bg-primary", "text-white");
}

async function submitAdjustStock() {
  const pid = state.adjustModal.productId;
  const delta = state.adjustModal.delta;
  const reason = state.adjustModal.reason;

  if (delta === 0) {
    closeModal("modal-adjust");
    return;
  }

  try {
    await apiFetch("/api/stock/adjust", {
      method: "POST",
      body: JSON.stringify({ product_id: pid, delta, reason })
    });
    closeModal("modal-adjust");
    showToast(`Stock adjusted (${delta > 0 ? '+' : ''}${delta})`);
    
    // Bug 6: Refresh Insights, Stock and header last updated without page reload
    await loadStock();
    await loadInsights();
  } catch (err) {
    showToast("Failed to adjust stock", true);
  }
}

// Purchase (Add Stock) Modal
function openPurchaseModal(productId, productName) {
  state.purchaseModal.productId = productId;
  state.purchaseModal.qty = 10;

  document.getElementById("modal-purchase-title").textContent = `+ Add Stock: ${productName}`;
  const qtyInput = document.getElementById("modal-purchase-qty");
  if (qtyInput) qtyInput.value = "10";

  openModal("modal-purchase");
}

function changePurchaseQty(delta) {
  const qtyInput = document.getElementById("modal-purchase-qty");
  if (qtyInput) {
    const current = parseInt(qtyInput.value || "10", 10);
    qtyInput.value = Math.max(1, current + delta);
  }
}

async function submitPurchaseStock() {
  const pid = state.purchaseModal.productId;
  const qty = parseInt(document.getElementById("modal-purchase-qty")?.value || "10", 10);

  if (qty <= 0) return;

  try {
    await apiFetch("/api/stock/purchase", {
      method: "POST",
      body: JSON.stringify({ product_id: pid, qty })
    });
    closeModal("modal-purchase");
    showToast(`Added +${qty} units to stock`);

    // Bug 6: Refresh Insights, Stock and header last updated without page reload
    await loadStock();
    await loadInsights();
  } catch (err) {
    showToast("Failed to add stock", true);
  }
}

// Add to Catalog Modal
function openCatalogModal(prefillName = "", prefillPrice = 40) {
  document.getElementById("catalog-name").value = prefillName;
  document.getElementById("catalog-price").value = prefillPrice;
  document.getElementById("catalog-stock").value = "10";
  document.getElementById("catalog-section").value = "counter";
  openModal("modal-catalog");
}

async function submitCatalogProduct() {
  const name = document.getElementById("catalog-name")?.value.trim();
  const price = parseFloat(document.getElementById("catalog-price")?.value || "0");
  const stock = parseInt(document.getElementById("catalog-stock")?.value || "0", 10);
  const shelfSection = document.getElementById("catalog-section")?.value || "counter";

  if (!name || price <= 0) {
    showToast("Please enter product name and price", true);
    return;
  }

  try {
    await apiFetch("/api/catalog", {
      method: "POST",
      body: JSON.stringify({
        name,
        price,
        stock,
        category: "General",
        shelf_section: shelfSection
      })
    });
    closeModal("modal-catalog");
    showToast(`Product "${name}" added to catalog!`);

    // Bug 6: Refresh views without page reload
    await loadStock();
    await loadUnmet();
    await loadInsights();
    if (state.activeTab === "demand") await loadDemandIntelligence();
  } catch (err) {
    showToast("Failed to create product", true);
  }
}


// ---------------------------------------------------------------- Global AI Store Assistant
const AI_MESSAGES_STORAGE_KEY = "kirana_ai_messages_v1";
const AI_LAUNCHER_STORAGE_KEY = "kirana_ai_launcher_position_v1";

const assistantState = {
  messages: [],
  busy: false,
  isOpen: false,
  dragging: false,
  dragMoved: false,
  suppressClick: false,
  dragStartX: 0,
  dragStartY: 0,
  dragStartLeft: 0,
  dragStartTop: 0
};

function getAssistantWelcomeMessage() {
  return {
    role: "assistant",
    welcome: true,
    content: "Hi! I'm Kirana AI, your store assistant. Ask me about sales, inventory, products, low-stock items, best sellers, demand forecasts or restocking."
  };
}

function readAssistantStorage(key, fallback) {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw);
  } catch (err) {
    return fallback;
  }
}

function writeAssistantStorage(key, value) {
  try {
    window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch (err) {
    // Storage may be unavailable in private browsing; conversation still works in memory.
  }
}

function persistAssistantMessages() {
  const toSave = assistantState.messages
    .slice(-60)
    .map((msg) => ({
      role: msg.role,
      content: String(msg.content || ""),
      error: !!msg.error,
      welcome: !!msg.welcome
    }));
  writeAssistantStorage(AI_MESSAGES_STORAGE_KEY, toSave);
}

function formatAssistantReply(text) {
  const escaped = escapeHtml(text || "");
  return escaped.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
}

function scrollAssistantToBottom() {
  const container = document.getElementById("ai-messages");
  if (!container) return;
  const applyScroll = () => {
    container.scrollTop = container.scrollHeight;
  };
  applyScroll();
  if (typeof window.requestAnimationFrame === "function") {
    window.requestAnimationFrame(applyScroll);
  }
}

function renderAssistantMessages() {
  const container = document.getElementById("ai-messages");
  if (!container) return;
  container.innerHTML = "";

  assistantState.messages.forEach((msg) => {
    const row = document.createElement("div");
    const isUser = msg.role === "user";
    row.className = `ai-msg ${isUser ? "ai-msg-user" : "ai-msg-assistant"}${msg.error ? " ai-msg-error" : ""}`;

    const bubble = document.createElement("div");
    bubble.className = "ai-bubble";
    if (isUser || msg.error) {
      bubble.textContent = String(msg.content || "");
    } else {
      bubble.innerHTML = formatAssistantReply(msg.content);
    }
    row.appendChild(bubble);
    container.appendChild(row);
  });

  if (assistantState.busy) {
    const typingRow = document.createElement("div");
    typingRow.className = "ai-msg ai-msg-assistant";
    typingRow.id = "ai-typing-row";
    const typing = document.createElement("div");
    typing.className = "ai-typing";
    typing.innerHTML = "<span></span><span></span><span></span>";
    typingRow.appendChild(typing);
    container.appendChild(typingRow);
  }

  scrollAssistantToBottom();
}

function updateAssistantBusyUI() {
  const sendBtn = document.getElementById("ai-send");
  if (sendBtn) sendBtn.disabled = assistantState.busy;
  document.querySelectorAll(".ai-prompt-chip").forEach((chip) => {
    chip.disabled = assistantState.busy;
  });
  const panel = document.getElementById("ai-panel");
  if (panel) panel.setAttribute("aria-busy", assistantState.busy ? "true" : "false");
}

function positionAssistantPanel() {
  const panel = document.getElementById("ai-panel");
  const launcher = document.getElementById("ai-launcher");
  if (!panel || !launcher || panel.classList.contains("hidden")) return;

  if (window.innerWidth <= 640) {
    panel.style.left = "";
    panel.style.top = "";
    panel.style.width = "";
    panel.style.height = "";
    panel.style.right = "";
    panel.style.bottom = "";
    return;
  }

  const margin = 12;
  const width = Math.min(380, window.innerWidth - margin * 2);
  const height = Math.min(600, window.innerHeight - margin * 2);
  const launcherRect = launcher.getBoundingClientRect();

  let left = launcherRect.right - width;
  const maxLeft = Math.max(margin, window.innerWidth - width - margin);
  left = Math.min(Math.max(left, margin), maxLeft);

  let top = launcherRect.top - 12 - height;
  if (top < margin) {
    const belowLauncher = launcherRect.bottom + 12;
    if (belowLauncher + height <= window.innerHeight - margin) {
      top = belowLauncher;
    } else {
      top = margin;
    }
  }
  const maxTop = Math.max(margin, window.innerHeight - height - margin);
  top = Math.min(Math.max(top, margin), maxTop);

  panel.style.width = `${width}px`;
  panel.style.height = `${height}px`;
  panel.style.left = `${left}px`;
  panel.style.top = `${top}px`;
  panel.style.right = "auto";
  panel.style.bottom = "auto";
}

function setAssistantOpen(open) {
  const panel = document.getElementById("ai-panel");
  const launcher = document.getElementById("ai-launcher");
  if (!panel) return;
  assistantState.isOpen = !!open;
  if (open) {
    panel.classList.remove("hidden");
    if (launcher) launcher.setAttribute("aria-expanded", "true");
    positionAssistantPanel();
    renderAssistantMessages();
    if (window.innerWidth > 640) {
      setTimeout(() => {
        const input = document.getElementById("ai-input");
        if (input && !assistantState.busy) input.focus();
      }, 40);
    }
  } else {
    panel.classList.add("hidden");
    if (launcher) launcher.setAttribute("aria-expanded", "false");
  }
}

function clampAssistantLauncher() {
  const launcher = document.getElementById("ai-launcher");
  if (!launcher) return;
  if (!launcher.style.left || launcher.style.left === "auto") return;
  const rect = launcher.getBoundingClientRect();
  const width = rect.width || 54;
  const height = rect.height || 54;
  const margin = 8;
  const maxLeft = Math.max(margin, window.innerWidth - width - margin);
  const maxTop = Math.max(margin, window.innerHeight - height - margin);
  const currentLeft = parseFloat(launcher.style.left);
  const currentTop = parseFloat(launcher.style.top);
  const left = Math.min(Math.max(Number.isFinite(currentLeft) ? currentLeft : rect.left, margin), maxLeft);
  const top = Math.min(Math.max(Number.isFinite(currentTop) ? currentTop : rect.top, margin), maxTop);
  launcher.style.left = `${left}px`;
  launcher.style.top = `${top}px`;
}

function finishAssistantDrag(event) {
  const launcher = document.getElementById("ai-launcher");
  if (!launcher || !assistantState.dragging) return;
  assistantState.dragging = false;
  launcher.classList.remove("ai-dragging");
  try {
    if (event && event.pointerId !== undefined) launcher.releasePointerCapture(event.pointerId);
  } catch (err) {
    // Ignore capture release errors.
  }
  if (assistantState.dragMoved) {
    const rect = launcher.getBoundingClientRect();
    writeAssistantStorage(AI_LAUNCHER_STORAGE_KEY, { left: rect.left, top: rect.top });
    assistantState.suppressClick = true;
    setTimeout(() => {
      assistantState.suppressClick = false;
    }, 60);
  }
}

async function sendAssistantMessage(text) {
  const cleaned = String(text || "").trim();
  if (!cleaned || assistantState.busy) return;

  const input = document.getElementById("ai-input");
  if (input && input.value.trim() === cleaned) {
    input.value = "";
  }

  const history = assistantState.messages
    .filter((msg) => !msg.welcome && !msg.error && (msg.role === "user" || msg.role === "assistant"))
    .slice(-10)
    .map((msg) => ({ role: msg.role, content: String(msg.content || "") }));

  assistantState.messages.push({ role: "user", content: cleaned });
  assistantState.busy = true;
  persistAssistantMessages();
  updateAssistantBusyUI();
  renderAssistantMessages();

  try {
    const response = await fetch("/api/assistant/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: cleaned, history })
    });

    let data = {};
    try {
      data = await response.json();
    } catch (err) {
      data = {};
    }

    if (!response.ok) {
      throw new Error(data.detail || "The assistant could not respond right now.");
    }

    const reply = String(data.reply || "").trim() || "I couldn't produce a reply. Please try again.";
    assistantState.messages.push({ role: "assistant", content: reply });
  } catch (err) {
    let friendly = err && err.message ? err.message : "";
    if (!friendly || /failed to fetch|networkerror|load failed/i.test(friendly)) {
      friendly = "I can't reach the store assistant right now. Please make sure the app server and Ollama are running, then try again.";
    }
    assistantState.messages.push({ role: "assistant", content: friendly, error: true });
  } finally {
    assistantState.busy = false;
    persistAssistantMessages();
    updateAssistantBusyUI();
    renderAssistantMessages();
    if (window.innerWidth > 640) {
      const inputEl = document.getElementById("ai-input");
      if (inputEl) inputEl.focus();
    }
  }
}

function initAssistant() {
  const launcher = document.getElementById("ai-launcher");
  const panel = document.getElementById("ai-panel");
  const form = document.getElementById("ai-form");
  if (!launcher || !panel) return;

  launcher.setAttribute("aria-controls", "ai-panel");
  launcher.setAttribute("aria-expanded", "false");

  const storedMessages = readAssistantStorage(AI_MESSAGES_STORAGE_KEY, null);
  if (Array.isArray(storedMessages) && storedMessages.length > 0) {
    assistantState.messages = storedMessages
      .filter((msg) => msg && (msg.role === "user" || msg.role === "assistant") && String(msg.content || "").trim())
      .map((msg) => ({
        role: msg.role,
        content: String(msg.content || ""),
        error: !!msg.error,
        welcome: !!msg.welcome
      }));
  }
  if (!assistantState.messages.length) {
    assistantState.messages = [getAssistantWelcomeMessage()];
  }

  const savedPosition = readAssistantStorage(AI_LAUNCHER_STORAGE_KEY, null);
  if (savedPosition && Number.isFinite(savedPosition.left) && Number.isFinite(savedPosition.top)) {
    launcher.style.left = `${savedPosition.left}px`;
    launcher.style.top = `${savedPosition.top}px`;
    launcher.style.right = "auto";
    launcher.style.bottom = "auto";
    clampAssistantLauncher();
  }

  launcher.addEventListener("click", (event) => {
    if (assistantState.suppressClick) {
      event.preventDefault();
      return;
    }
    setAssistantOpen(!assistantState.isOpen);
  });

  launcher.addEventListener("pointerdown", (event) => {
    if (event.button !== undefined && event.button !== 0) return;
    const rect = launcher.getBoundingClientRect();
    assistantState.dragging = true;
    assistantState.dragMoved = false;
    assistantState.dragStartX = event.clientX;
    assistantState.dragStartY = event.clientY;
    assistantState.dragStartLeft = rect.left;
    assistantState.dragStartTop = rect.top;
    launcher.classList.add("ai-dragging");
    try {
      launcher.setPointerCapture(event.pointerId);
    } catch (err) {
      // Ignore capture errors.
    }
  });

  launcher.addEventListener("pointermove", (event) => {
    if (!assistantState.dragging) return;
    const dx = event.clientX - assistantState.dragStartX;
    const dy = event.clientY - assistantState.dragStartY;
    if (!assistantState.dragMoved && (Math.abs(dx) > 4 || Math.abs(dy) > 4)) {
      assistantState.dragMoved = true;
    }
    if (!assistantState.dragMoved) return;
    const rect = launcher.getBoundingClientRect();
    const width = rect.width || 54;
    const height = rect.height || 54;
    const margin = 8;
    const maxLeft = Math.max(margin, window.innerWidth - width - margin);
    const maxTop = Math.max(margin, window.innerHeight - height - margin);
    const left = Math.min(Math.max(assistantState.dragStartLeft + dx, margin), maxLeft);
    const top = Math.min(Math.max(assistantState.dragStartTop + dy, margin), maxTop);
    launcher.style.left = `${left}px`;
    launcher.style.top = `${top}px`;
    launcher.style.right = "auto";
    launcher.style.bottom = "auto";
    if (assistantState.isOpen) positionAssistantPanel();
  });

  launcher.addEventListener("pointerup", finishAssistantDrag);
  launcher.addEventListener("pointercancel", finishAssistantDrag);

  const minimizeBtn = document.getElementById("ai-minimize");
  if (minimizeBtn) minimizeBtn.addEventListener("click", () => setAssistantOpen(false));
  const closeBtn = document.getElementById("ai-close");
  if (closeBtn) closeBtn.addEventListener("click", () => setAssistantOpen(false));

  document.querySelectorAll(".ai-prompt-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const promptText = chip.getAttribute("data-ai-prompt") || chip.textContent.trim();
      sendAssistantMessage(promptText);
    });
  });

  if (form) {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const inputEl = document.getElementById("ai-input");
      sendAssistantMessage(inputEl ? inputEl.value : "");
    });
  }

  window.addEventListener("resize", () => {
    clampAssistantLauncher();
    if (assistantState.isOpen) positionAssistantPanel();
  });

  renderAssistantMessages();
  updateAssistantBusyUI();
}


// ---------------------------------------------------------------- Initial Boot
document.addEventListener("DOMContentLoaded", () => {
  switchTab("insights");
  initAssistant();
});