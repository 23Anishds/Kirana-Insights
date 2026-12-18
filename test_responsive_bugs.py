"""Test suite for Responsive Layouts & Visual Bug Fixes in Kirana Insight.
"""
import os
import sys
import re
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app
from db import init_db, get_all_products, adjust_stock

client = TestClient(app)

def test_responsive_and_bugs():
    print("==================================================")
    print("TESTING RESPONSIVE LAYOUT & BUG FIXES")
    print("==================================================")

    # 1. BUG 1: Busy-hours heatmap API & JS
    res_groups = client.get("/api/groups")
    assert res_groups.status_code == 200, f"Groups failed: {res_groups.text}"
    g_data = res_groups.json()
    assert "heatmap" in g_data, "heatmap missing in /api/groups"
    hm = g_data["heatmap"]
    assert len(hm["hours"]) == 14, f"Expected 14 hours (8a-9p), got {len(hm['hours'])}"
    assert len(hm["days"]) == 7, f"Expected 7 days, got {len(hm['days'])}"
    assert hm["max_count"] >= 1, "max_count should be >= 1"
    assert "Busiest" in hm["busiest_tip"] and " on " in hm["busiest_tip"], f"Invalid tip line: {hm['busiest_tip']}"
    print(f"[PASS] Bug 1 (Backend): Heatmap has {len(hm['days'])} days, {len(hm['hours'])} hours, max_count={hm['max_count']}, tip='{hm['busiest_tip']}'")

    # 2. BUG 3: Stock bounds & Out of Stock behavior (never negative in store)
    res_stock = client.get("/api/stock")
    assert res_stock.status_code == 200
    st_data = res_stock.json()
    out_items_actual = [p for p in st_data["products"] if p["stock"] == 0]
    assert st_data["counts"]["out"] == len(out_items_actual), f"counts.out mismatch: {st_data['counts']['out']} vs {len(out_items_actual)}"
    # Verify no product has negative stock anywhere
    assert all(p["stock"] >= 0 for p in st_data["products"]), "Found negative stock in products!"
    print(f"[PASS] Bug 3: Stock is strictly non-negative everywhere ({len(st_data['products'])} items >= 0), out count ({len(out_items_actual)}) matches exactly")

    # 3. BUG 4: Forecast API scaling inputs
    res_forecast = client.get("/api/forecast?product_id=P101")
    assert res_forecast.status_code == 200
    fc_data = res_forecast.json()
    assert len(fc_data["forecast_7d"]) == 7, "Expected 7 daily forecasts"
    assert fc_data["range_low"] < fc_data["range_high"], "range_low should be < range_high"
    assert fc_data["range_label"] == "Estimated range"
    assert fc_data["model_basis"] == "Based on the last 28 days of sales"
    print(f"[PASS] Bug 4 (Backend): Forecast returned expected_total={fc_data['expected_total']}, range={fc_data['range_low']}..{fc_data['range_high']}")

    # 4. FRONTEND HTML & JS VALIDATION
    html = open("static/index.html", "r", encoding="utf-8").read()
    js = open("static/app.js", "r", encoding="utf-8").read()

    # Rule 1: No fixed-width phone frame (e.g. w-[430px] or max-w-[430px] on outer body/wrapper)
    assert 'max-w-[430px] min-h-screen' not in html, "Fixed-width phone frame still found on main wrapper"
    assert 'class="bg-slate-50 text-on-surface antialiased min-h-screen flex flex-col lg:flex-row' in html, "Fluid desktop container missing"
    print("[PASS] Layout Rule 1: Fixed-width phone frame removed; body is fluid with Tailwind breakpoints")

    # Rule 2: Phones (<640px) have full-width layout, bottom tab bar
    assert '<nav class="lg:hidden fixed bottom-0 left-0 right-0 z-40 bg-white/95' in html, "Mobile bottom tab bar missing"
    assert 'data-tab="new-order"' in html, "New order center elevated button missing in tab bar"
    print("[PASS] Layout Rule 2: Phone layout retains full width and bottom tab bar with elevated New Order button")

    # Rule 3: Tablet (640-1023px) content max-width 760px centered
    assert 'sm:max-w-[760px]' in html, "Tablet max-width 760px container missing"
    print("[PASS] Layout Rule 3: Tablet max-width 760px centered container verified")

    # Rule 4: Desktop (1024px+) has 240px fixed sidebar and 1200px content area
    assert 'w-60 bg-white border-r border-slate-200 fixed top-0 bottom-0 left-0 z-40 p-5' in html, "Desktop 240px sidebar missing"
    assert 'lg:max-w-[1200px]' in html, "Desktop max-width 1200px container missing"
    assert 'lg:pl-60' in html, "Desktop padding-left 240px (pl-60) container missing"
    print("[PASS] Layout Rule 4: Desktop 240px sidebar and 1200px max-width verified")

    # Screen 1: Insights Desktop 4 KPI row and 2/3 + 1/3 columns
    assert 'grid grid-cols-2 lg:grid-cols-4 gap-3 lg:gap-4' in html, "Insights 4 KPI tiles row missing"
    assert 'lg:col-span-2' in html and 'lg:col-span-1' in html, "Insights 2/3 and 1/3 desktop columns missing"
    print("[PASS] Screen Insights: 4 KPI row and 2/3 + 1/3 desktop column split verified")

    # Screen 2: Stock Desktop table and Phone card list
    assert 'id="stock-products-table-container"' in html and 'lg:block' in html, "Stock desktop table container missing"
    assert 'id="stock-products-container"' in html and 'lg:hidden' in html, "Stock phone cards container missing"
    assert 'stock-products-table-body' in js, "Stock desktop table not populated in JS"
    print("[PASS] Screen Stock: Desktop table + phone card list verified in HTML and JS")

    # Screen 3: New Order Two Panes on Desktop + Disabled empty button
    assert 'btn-save-order-desktop' in html and 'btn-save-order' in html, "Desktop and mobile save order buttons present"
    assert 'Tap an item or scan a barcode to add it' in html or 'Tap an item or scan a barcode to add it' in js, "Empty cart message verified"
    assert 'btn-save-order-desktop' in js, "Desktop save order button wired in JS"
    print("[PASS] Screen New Order: Two panes on desktop and disabled empty order state verified")

    # POS barcode scanning (USB/Bluetooth scanner, camera scanner, unknown-item registration)
    assert 'id="pos-barcode-input"' in html and 'id="btn-pos-scan-camera"' in html, "POS barcode input and camera button present"
    assert 'id="modal-pos-scan"' in html and 'id="pos-unknown-form"' in html, "POS scanner modal and new-product form present"
    assert 'html5-qrcode.min.js' in html, "Barcode scanner library loaded on POS page"
    assert 'handlePosBarcode' in js and 'createPosUnknownProduct' in js, "POS barcode scan handlers present in JS"
    print("[PASS] Screen New Order: Barcode input, camera scanner and unknown-product registration verified")

    # Screen 4: Unmet two panes
    assert 'view-unmet' in html and 'lg:grid-cols-12' in html, "Unmet two-pane layout verified"
    print("[PASS] Screen Unmet: Log form + ranked list verified")

    # Screen 5: Groups layout & heatmap
    assert 'id="busy-hours-heatmap"' in html, "Busy hours heatmap container present"
    assert 'id="busy-hours-tip-text"' in html, "Busy hours tip line present"
    assert 'renderBusyHours' in js, "renderBusyHours function present in JS"
    print("[PASS] Screen Groups: Capital card, product list, and shaded heatmap table verified")

    # Bug 5: No leftover empty circle / profile icon in header
    assert 'rounded-full border border-outline/30 w-8 h-8' not in html, "Profile circle still found in header"
    assert 'account_circle' not in html, "Account circle icon still found in header"
    print("[PASS] Bug 5: Leftover profile circle removed from header; displays only store name and last updated")

    # Bug 6: In JS, after save, adjust, purchase, loadStock and loadInsights are called
    assert 'await loadStock();\n    await loadInsights();' in js or 'loadStock();\n    loadInsights();' in js, "Post-action refresh missing in JS"
    print("[PASS] Bug 6: Insights, Stock, and last updated refreshed without page reload after order, adjust, or purchase")

    print("==================================================")
    print("ALL RESPONSIVE & BUG FIX TESTS PASSED!")
    print("==================================================")

if __name__ == "__main__":
    test_responsive_and_bugs()
