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

// ---------------------------------------------------------------- Navigation
function switchTab(tabName) {
  state.activeTab = tabName;

  // Toggle views
  const views = ["insights", "stock", "new-order", "unmet", "groups"];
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
  }
  if (tabName === "unmet") loadUnmet();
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
    return p.name.toLowerCase().includes(query) || p.product_id.toLowerCase().includes(query) ||
      p.category.toLowerCase().includes(query) || String(p.barcode || "").includes(query);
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

// Bug 2: Disable SAVE ORDER (greyed out) while basket is empty. Replace empty bill with short empty state ("Tap an item to add it")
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
          Tap an item to add it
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
  const tabNot = document.getElementById("tab-unmet-not-in-catalog");
  const tabOut = document.getElementById("tab-unmet-out-of-stock");

  if (subTab === "not_in_catalog") {
    tabNot?.classList.add("bg-white", "text-primary", "shadow-sm");
    tabNot?.classList.remove("text-slate-600");
    tabOut?.classList.remove("bg-white", "text-primary", "shadow-sm");
    tabOut?.classList.add("text-slate-600");
  } else {
    tabOut?.classList.add("bg-white", "text-primary", "shadow-sm");
    tabOut?.classList.remove("text-slate-600");
    tabNot?.classList.remove("bg-white", "text-primary", "shadow-sm");
    tabNot?.classList.add("text-slate-600");
  }

  loadUnmet();
}

async function loadUnmet() {
  try {
    const data = await apiFetch("/api/unmet");
    document.getElementById("unmet-not-in-catalog-count").textContent = data.not_in_catalog.length;
    document.getElementById("unmet-out-of-stock-count").textContent = data.out_of_stock.length;

    // Update summary card on insights if exists
    const missedSummary = document.getElementById("missed-sales-summary");
    if (missedSummary) {
      const topUnmet = data.not_in_catalog[0] || data.out_of_stock[0];
      if (topUnmet) {
        missedSummary.innerHTML = `<strong>${topUnmet.name}</strong> asked ${topUnmet.count} times. Est. lost sales: <strong class="text-red-600">₹${topUnmet.estimated_lost_sales}</strong>`;
      }
    }

    renderUnmetList(state.unmetSubTab === "not_in_catalog" ? data.not_in_catalog : data.out_of_stock);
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

    card.innerHTML = `
      <div class="flex items-start justify-between gap-2">
        <div class="min-w-0">
          <h4 class="font-bold text-sm text-slate-900 truncate">${it.name}</h4>
          <span class="text-xs text-slate-500">${it.category} • Asked ${it.count} times</span>
        </div>
        <div class="text-right flex-shrink-0">
          <span class="text-xs text-slate-400 block">Est. Lost Sales</span>
          <span class="font-bold text-sm text-red-600 tabular-nums">₹${it.estimated_lost_sales}</span>
        </div>
      </div>
      <p class="text-xs text-slate-600 bg-slate-50 px-3 py-1.5 rounded-lg border border-slate-100">${it.note}</p>
      ${
        isNotInCatalog 
          ? `<button type="button" onclick="openCatalogModal('${it.name.replace(/'/g, "\\'")}', ${it.estimated_price || 40})" class="min-h-[44px] rounded-xl bg-primary hover:bg-primary-hover text-white font-bold text-xs tap-active flex items-center justify-center gap-1.5 shadow-sm mt-1 transition-colors">
               <span class="material-symbols-outlined text-[16px]">add_circle</span>
               Add to Catalog
             </button>`
          : `<button type="button" onclick="switchTab('stock')" class="min-h-[44px] rounded-xl bg-slate-100 hover:bg-slate-200 text-primary font-bold text-xs tap-active flex items-center justify-center gap-1.5 border border-slate-200 mt-1 transition-colors">
               <span class="material-symbols-outlined text-[16px]">inventory_2</span>
               Manage in Stock
             </button>`
      }
    `;
    container.appendChild(card);
  });
}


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
  } catch (err) {
    showToast("Failed to create product", true);
  }
}


// ---------------------------------------------------------------- Initial Boot
document.addEventListener("DOMContentLoaded", () => {
  switchTab("insights");
});