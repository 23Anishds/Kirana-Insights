"""FastAPI application for Kirana Insight.
Serves Stitch-based frontend and handles all JSON API endpoints.
"""
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
import os

from config import STORE_ID, STORE_NAME, BASE_DIR
from db import (
    init_db,
    get_all_products,
    get_product,
    create_order,
    undo_order,
    add_stock_purchase,
    adjust_stock,
    add_unmet_request,
    set_demand_override,
    clear_demand_override,
    create_catalog_product,
    record_feedback,
    get_last_completed_order,
    get_order_history,
    get_db,
)
from services.predict import get_predictions, get_prediction_for_product, invalidate_cache
from services.unmet import get_ranked_unmet_groups
from services.demand_intelligence import get_demand_intelligence, invalidate_demand_cache
from services.groups import get_quickpicks, get_product_groups_analytics
from services.features import get_daily_sales_series
from services.assistant import generate_reply, AssistantUnavailableError

app = FastAPI(title="Kirana Insight API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize database on startup
@app.on_event("startup")
def startup_event():
    init_db()
    # Warm up models cache
    get_predictions()


# ---------------------------------------------------------------- Data Models
class OrderItemModel(BaseModel):
    product_id: str
    qty: int = Field(gt=0)


class OrderCreateModel(BaseModel):
    items: List[OrderItemModel]
    customer_name: Optional[str] = "Walk-in Customer"
    customer_phone: Optional[str] = ""


class PurchaseStockModel(BaseModel):
    product_id: str
    qty: int = Field(gt=0)


class AdjustStockModel(BaseModel):
    product_id: str
    delta: int
    reason: str


class UnmetRequestModel(BaseModel):
    text: str
    qty: int = 1


class DemandOverrideModel(BaseModel):
    group_key: str
    sample_text: Optional[str] = ""
    action: str
    product_id: Optional[str] = None


class CatalogCreateModel(BaseModel):
    name: str
    price: float = Field(gt=0)
    stock: int = 0
    category: Optional[str] = "General"
    shelf_section: Optional[str] = "counter"


class FeedbackModel(BaseModel):
    alert_id: str
    product_id: str
    useful: int


class AssistantHistoryItem(BaseModel):
    role: str
    content: str


class AssistantChatModel(BaseModel):
    message: str
    history: Optional[List[AssistantHistoryItem]] = None


# ---------------------------------------------------------------- API Endpoints
@app.get("/api/insights")
def get_insights():
    """Returns today's pulse metrics, top alerts, reorder list, and forecast product dropdown."""
    preds = get_predictions()
    
    # Calculate live sales from orders today
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT COALESCE(SUM(oi.qty * oi.unit_price), 0), COUNT(DISTINCT o.id)
        FROM orders o
        JOIN order_items oi ON o.id = oi.order_id
        WHERE o.status = 'COMPLETED' AND DATE(o.created_at) = DATE('now')
    """)
    row = cur.fetchone()
    today_order_sales = float(row[0]) if row else 0.0
    today_order_count = int(row[1]) if row else 0

    # Top selling product today
    cur.execute("""
        SELECT p.name, SUM(oi.qty) as total_qty
        FROM order_items oi
        JOIN products p ON oi.product_id = p.product_id
        JOIN orders o ON oi.order_id = o.id
        WHERE o.status = 'COMPLETED' AND DATE(o.created_at) = DATE('now')
        GROUP BY oi.product_id
        ORDER BY total_qty DESC
        LIMIT 1
    """)
    top_today = cur.fetchone()
    conn.close()

    # Base demo volume if early morning / fresh db
    base_sales = 12400.0 if today_order_count == 0 else today_order_sales
    base_orders = 86 if today_order_count == 0 else today_order_count
    top_mover = top_today[0] if top_today else "Tata Tea 100g"

    # Filter alerts: urgent, soon, and negative stock items (for action)
    # Stock-out alerts & items needing restock (clamped non-negative)
    all_alerts = []
    for p in preds.values():
        clean_stock = max(0, int(p.get("stock", 0)))
        if p["risk"] in ("urgent", "soon") or clean_stock == 0:
            alert = dict(p)
            alert["stock"] = clean_stock
            alert["days_left"] = max(0.0, float(alert.get("days_left", 0.0)))
            alert["stockout_pct"] = int(round(p["stockout_prob_3d"] * 100))
            all_alerts.append(alert)
    # Sort: zero stock (out of stock) first, then highest stockout prob, then lowest days left
    all_alerts.sort(key=lambda x: (0 if x["stock"] == 0 else 1, -x["stockout_prob_3d"], x["days_left"]))

    top_3_alerts = all_alerts[:3]
    # Critical alerts count
    items_at_risk_count = len([p for p in preds.values() if p["risk"] in ("urgent", "soon") or max(0, int(p.get("stock", 0))) == 0])

    # Reorder list: products with suggested_reorder_qty > 0
    reorder_list = [p for p in preds.values() if p["suggested_reorder_qty"] > 0]
    reorder_list.sort(key=lambda x: (0 if x["risk"] == "urgent" else 1, -x["suggested_reorder_qty"]))

    # Enrich reorder items with cost and coverage context
    cost_prices = {p["product_id"]: p.get("cost_price", 0) for p in get_all_products()}
    for item in reorder_list:
        daily = max(0.1, item["daily_demand"])
        item["covers_days"] = int(round(item["suggested_reorder_qty"] / daily))
        item["unit_cost"] = cost_prices.get(item["product_id"], 0)
        item["reorder_cost"] = round(item["unit_cost"] * item["suggested_reorder_qty"], 2)

    total_reorder_cost = round(sum(it["reorder_cost"] for it in reorder_list), 2)

    # Products dropdown for forecast chart
    products_dropdown = [{"id": p["product_id"], "name": p["name"]} for p in preds.values()]
    products_dropdown.sort(key=lambda x: x["name"])

    return {
        "store_name": STORE_NAME,
        "last_updated": datetime.now().strftime("%I:%M %p"),
        "today": {
            "sales": round(base_sales, 2),
            "orders": base_orders,
            "items_at_risk": items_at_risk_count,
            "top_item": top_mover
        },
        "alerts": top_3_alerts,
        "all_alerts": all_alerts,
        "reorder": reorder_list,
        "products_dropdown": products_dropdown,
        "total_reorder_cost": total_reorder_cost
    }


@app.get("/api/forecast")
def get_forecast(product_id: str = Query(...)):
    """Returns actual 14 days sales + next 7 days estimated demand spread over weekdays + range."""
    pred = get_prediction_for_product(product_id)
    if not pred:
        raise HTTPException(status_code=404, detail="Product not found")

    # Actual last 14 days from live database transactions (zero-sale days included)
    live_series_14 = get_daily_sales_series(product_id, days=14)
    actual_days = []
    for r in live_series_14:
        actual_days.append({
            "date": r["date"].strftime("%b %d"),
            "day": r["date"].strftime("%a"),
            "units": float(r["units_sold"])
        })

    # Weekday pattern to spread 7-day forecast using the last 28 live days
    live_series_28 = get_daily_sales_series(product_id, days=28)
    dow_totals = {i: 0.0 for i in range(7)}
    dow_counts = {i: 0 for i in range(7)}
    for r in live_series_28:
        weekday = r["date"].weekday()
        dow_totals[weekday] += float(r["units_sold"])
        dow_counts[weekday] += 1
    dow_means = {
        d: (dow_totals[d] / dow_counts[d]) if dow_counts[d] else 0.0
        for d in range(7)
    }
    total_mean = sum(dow_means.values())
    if total_mean > 0:
        dow_weights = {d: dow_means[d] / total_mean for d in range(7)}
    else:
        dow_weights = {d: 1.0 / 7.0 for d in range(7)}

    # Next 7 days forecast starting from tomorrow
    days_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    today_dow = datetime.now().weekday()
    forecast_7d = pred["forecast_units_7d"]

    forecast_days = []
    running_sum = 0.0
    for i in range(1, 8):
        dow = (today_dow + i) % 7
        w = dow_weights.get(dow, 1.0 / 7.0)
        u = max(0.0, round(forecast_7d * w, 1))
        running_sum += u
        forecast_days.append({
            "day": days_names[dow],
            "units": u
        })

    return {
        "product_id": product_id,
        "name": pred["name"],
        "actual_14d": actual_days,
        "forecast_7d": forecast_days,
        "expected_total": forecast_7d,
        "range_low": pred["range_low"],
        "range_high": pred["range_high"],
        "range_label": "Estimated range",
        "model_basis": "Based on the last 28 days of sales",
        "insufficient_history": pred.get("insufficient_history", False),
    }


@app.get("/api/products")
def search_products(q: Optional[str] = Query(None)):
    """Autocomplete search endpoint returning product details and live stock."""
    products = get_all_products(q=q)
    return products


@app.get("/api/quickpicks")
def quickpicks():
    """Top 12 products by units sold in the last 28 days."""
    return get_quickpicks()


@app.get("/api/orders")
def get_orders():
    """Returns recent recorded sales history."""
    return get_order_history(limit=50)


@app.post("/api/orders")
def post_order(order: OrderCreateModel):
    """Saves an order, writes SALE stock movements, records customer details, never blocks on low stock."""
    items = [{"product_id": it.product_id, "qty": it.qty} for it in order.items]
    res = create_order(
        items,
        customer_name=order.customer_name or "Walk-in Customer",
        customer_phone=order.customer_phone or ""
    )
    invalidate_cache()
    return res


@app.get("/api/orders/last")
def get_last_order():
    """Returns the most recent customer order details."""
    order = get_last_completed_order()
    if not order:
        return {"order_id": None, "items": [], "total_amount": 0.0, "customer_name": "No orders yet", "customer_phone": ""}
    return order


@app.post("/api/orders/{order_id}/undo")
def post_undo_order(order_id: int):
    """Reverses order within 60 seconds with CANCEL movements."""
    res = undo_order(order_id)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    invalidate_cache()
    return res


@app.get("/api/stock")
def get_stock(section: Optional[str] = Query("all"), status: Optional[str] = Query("all")):
    """Returns products with stock, days_left, risk status, grouped by section."""
    preds = get_predictions()
    products = get_all_products(section=section)

    results = []
    status_filter = status.lower() if status else "all"

    for p in products:
        pid = p["product_id"]
        pred = preds.get(pid, {})
        live_stock = max(0, int(p.get("stock", 0)))
        risk = pred.get("risk", "ok")
        days_left = max(0.0, float(pred.get("days_left", 99.0)))

        # Determine status: out (== 0), low, ok
        if live_stock == 0:
            item_status = "out"
        elif risk in ("urgent", "soon") or live_stock <= p["lead_days"] * 2:
            item_status = "low"
        else:
            item_status = "ok"

        if status_filter != "all" and item_status != status_filter:
            continue

        results.append({
            "product_id": pid,
            "name": p["name"],
            "category": p["category"],
            "shelf_section": p["shelf_section"],
            "stock": live_stock,
            "selling_price": p["selling_price"],
            "lead_days": p["lead_days"],
            "days_left": days_left,
            "status": item_status,
            "reason": pred.get("reason", "")
        })

    # Counts summary for status filters
    all_prod = get_all_products()
    counts = {"all": len(all_prod), "out": 0, "low": 0, "ok": 0}
    for p in all_prod:
        st = max(0, int(p.get("stock", 0)))
        pred = preds.get(p["product_id"], {})
        if st == 0:
            counts["out"] += 1
        elif pred.get("risk") in ("urgent", "soon") or st <= p["lead_days"] * 2:
            counts["low"] += 1
        else:
            counts["ok"] += 1

    return {
        "products": results,
        "counts": counts
    }


@app.post("/api/stock/purchase")
def post_stock_purchase(data: PurchaseStockModel):
    """Adds stock from new delivery / purchase."""
    new_stock = add_stock_purchase(data.product_id, data.qty)
    invalidate_cache()
    return {"product_id": data.product_id, "new_stock": new_stock}


@app.post("/api/stock/adjust")
def post_stock_adjust(data: AdjustStockModel):
    """Adjusts stock (damage, expired, count correction)."""
    new_stock = adjust_stock(data.product_id, data.delta, data.reason)
    invalidate_cache()
    return {"product_id": data.product_id, "new_stock": new_stock}


@app.post("/api/unmet")
def post_unmet(data: UnmetRequestModel):
    """Logs an unmet demand request from customer."""
    add_unmet_request(data.text, data.qty)
    invalidate_demand_cache()
    return {"success": True, "message": "Unmet request logged"}


@app.get("/api/unmet")
def get_unmet():
    """Returns ranked grouped unmet requests split into catalogue buckets."""
    return get_ranked_unmet_groups()


@app.get("/api/demand-intelligence")
def get_demand():
    """Returns DB-driven customer demand metrics, charts, opportunities and recommendations."""
    return get_demand_intelligence()


@app.post("/api/demand/override")
def post_demand_override(data: DemandOverrideModel):
    """Stores or clears a manual catalogue match correction for a demand group."""
    group_key = str(data.group_key or "").strip()
    if not group_key:
        raise HTTPException(status_code=400, detail="group_key is required")
    action = str(data.action or "").strip().lower()
    if action not in ("match", "missing", "clear"):
        raise HTTPException(status_code=400, detail="action must be match, missing or clear")
    if action == "clear":
        clear_demand_override(group_key)
    elif action == "missing":
        set_demand_override(group_key, "missing", None, data.sample_text or "", "Manual: not in catalogue")
    else:
        product_id = str(data.product_id or "").strip()
        if not product_id:
            raise HTTPException(status_code=400, detail="product_id is required to match an item")
        if not get_product(product_id):
            raise HTTPException(status_code=404, detail="Product not found in catalogue")
        set_demand_override(group_key, "match", product_id, data.sample_text or "", "Manual match")
    invalidate_demand_cache()
    return {"success": True, "message": "Match updated"}


@app.post("/api/catalog")
def post_catalog(data: CatalogCreateModel):
    """Creates a new catalog product from an unmet request."""
    new_pid = create_catalog_product(
        name=data.name,
        price=data.price,
        stock=data.stock,
        category=data.category or "General",
        shelf_section=data.shelf_section or "counter"
    )
    invalidate_cache()
    return {"success": True, "product_id": new_pid, "name": data.name}


@app.get("/api/groups")
def get_groups():
    """Returns fast/slow/profitable product analytics, locked capital, and busy hours."""
    return get_product_groups_analytics()


@app.post("/api/feedback")
def post_feedback(data: FeedbackModel):
    """Stores alert feedback (useful / not useful)."""
    record_feedback(data.alert_id, data.product_id, data.useful)
    return {"success": True, "message": "Feedback recorded"}


@app.get("/api/feedback-stats")
def get_feedback_stats():
    """Returns alert feedback statistics."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN useful = 1 THEN 1 ELSE 0 END) as useful_count
        FROM feedback
    """)
    row = cur.fetchone()
    conn.close()
    total = int(row["total"]) if row and row["total"] else 0
    useful = int(row["useful_count"]) if row and row["useful_count"] else 0
    pct = round((useful / total * 100)) if total > 0 else 0
    return {
        "total_feedback": total,
        "useful_count": useful,
        "not_useful_count": total - useful,
        "useful_pct": pct,
        "label": f"{pct}% of alerts rated useful ({useful} of {total})" if total > 0 else "No feedback yet"
    }


@app.get("/api/repeat-order")
def get_repeat_order():
    """Returns the last saved order basket to repeat."""
    last_order = get_last_completed_order()
    if not last_order:
        raise HTTPException(status_code=404, detail="No previous order found")
    return last_order


@app.post("/api/assistant/chat")
def post_assistant_chat(data: AssistantChatModel):
    """Local Ollama-backed store assistant with read-only tool calling."""
    message = str(data.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message is required")
    history = [{"role": item.role, "content": item.content} for item in (data.history or [])]
    try:
        return generate_reply(message, history)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except AssistantUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# ---------------------------------------------------------------- Static Files
STATIC_DIR = os.path.join(BASE_DIR, "static")
if not os.path.exists(STATIC_DIR):
    os.makedirs(STATIC_DIR, exist_ok=True)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/")
def serve_index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))

@app.get("/{full_path:path}")
def catch_all(full_path: str):
    # Support direct navigation or bookmarking
    file_path = os.path.join(STATIC_DIR, full_path)
    if os.path.isfile(file_path):
        return FileResponse(file_path)
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
