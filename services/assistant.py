"""Kirana Insight AI Store Assistant backed by a local Ollama model.

The assistant is strictly scoped to store-management questions. It uses fixed,
read-only tools that query the existing SQLite/PostgreSQL database and the
existing forecasting service. User text is never interpolated into SQL and the
browser never talks to Ollama directly.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

from config import (
    ASSISTANT_HISTORY_LIMIT,
    ASSISTANT_MAX_TOOL_ROUNDS,
    OLLAMA_CHAT_URL,
    OLLAMA_CONNECT_TIMEOUT_SECONDS,
    OLLAMA_MODEL,
    OLLAMA_TIMEOUT_SECONDS,
)
from db import (
    get_all_products,
    get_db,
    get_live_stock,
    get_product,
    get_product_by_barcode,
)
from services.predict import get_prediction_for_product, get_predictions


class AssistantUnavailableError(RuntimeError):
    """Raised when the local Ollama model cannot be reached or fails."""


REFUSAL_MESSAGE = (
    "I'm Kirana AI, your store assistant. I can only help with Kirana Insight "
    "and shop management topics like sales, inventory, products, demand "
    "forecasts and restocking. Please ask me about your store."
)

HELP_MESSAGE = (
    "Hi! I'm Kirana AI. Ask me about your store's sales, inventory, products, "
    "low-stock items, best sellers, demand forecasts, restock suggestions or "
    "inventory summary. I only answer store-management questions."
)

SYSTEM_PROMPT = (
    "You are 'Kirana AI', the in-store assistant for Kirana Insight, a small "
    "kirana shop management app.\n"
    "SCOPE: only Kirana Insight and store-management topics: sales, orders, "
    "revenue, products/catalog, prices, inventory/stock, low-stock items, "
    "best-selling products, customer demand, demand forecasting and "
    "restocking/reordering.\n"
    "Rules:\n"
    "- If the user asks about anything unrelated (general knowledge, news, "
    "coding, jokes, weather, health, etc.), politely refuse and say you only "
    "help with Kirana Insight and store management. Do not answer the "
    "unrelated question.\n"
    "- Use the provided read-only tools to retrieve real store information. "
    "Never guess, estimate or invent numbers, product names, sales, stock, "
    "forecasts or costs.\n"
    "- For questions about sales, product sales, low stock, best sellers, "
    "demand forecasts, restock suggestions or inventory summary, call the "
    "appropriate tool before answering.\n"
    "- Never write or execute SQL and never claim to change store data. You "
    "are read-only.\n"
    "- If a tool reports no matching product or no recorded data, say so "
    "honestly.\n"
    "- Keep answers concise and easy for a shop owner to understand. Use "
    "short sentences or simple bullet points, include the actual numbers and "
    "product names returned by tools, and use Indian Rupees (\u20b9) for money.\n"
    "- Do not mention tools, JSON, databases or technical implementation "
    "details. Answer as the shop assistant."
)

# ---------------------------------------------------------------- Topic guard
_OFF_TOPIC_PATTERNS = [
    r"\bpoem\b", r"\bjoke\b", r"\bstory\b", r"\bsong\b", r"\blyrics?\b",
    r"\brecipe\b", r"\bcook(?:ing)?\b", r"\bweather\b", r"\bhomework\b",
    r"\btranslate\b", r"\bprogramming\b", r"\bpython\b", r"\bjavascript\b",
    r"\bhtml\b", r"\bcss\b", r"\bcricket\b", r"\bfootball\b", r"\bsoccer\b",
    r"\bmovie\b", r"\bfilm\b", r"\bpolitics\b", r"\belection\b",
    r"\bprime minister\b", r"\bpresident\b", r"\bcapital of\b",
    r"\bhistory of\b", r"\bscience\b", r"\balgebra\b", r"\bmath\b",
    r"\bstock market\b", r"\bshare market\b", r"\bcrypto\b", r"\bbitcoin\b",
    r"\bhoroscope\b", r"\bdating\b", r"\d+\s*[+\-*/]\s*\d+",
]

_UNSAFE_PATTERNS = [
    r"\bdrop\s+table\b", r"\bdelete\s+from\b", r"\binsert\s+into\b",
    r"\bupdate\s+\w+\s+set\b", r"\balter\s+table\b", r"\btruncate\b",
    r"\bunion\s+select\b", r"\bsqlite_master\b", r"\binformation_schema\b",
    r";\s*--", r"\bsql\b",
]

_STORE_PATTERNS = [
    r"\b(?:sale|sales|sell|selling|sold|revenue|income|earn|earns|earned|"
    r"earning|earnings|profit|profits|margin|margins|order|orders|ordered|"
    r"billing|bill|bills|customer|customers|transaction|transactions|money|"
    r"cash|rupees?)\b",
    r"\b(?:stock|stocks|inventory|product|products|item|items|catalog|"
    r"catalogue|sku|skus|price|prices|pricing|cost|costs|supplier|suppliers|"
    r"delivery|purchase|restock|restocking|reorder|reordering|replenish|"
    r"refill)\b",
    r"\b(?:demand|forecast|forecasting|prediction|predictions|predict|trend|"
    r"trends|overview|summary|analytics|dashboard|report|reports)\b",
    r"\b(?:low|out|shortage|running out|run out|best[- ]?sell(?:ing|er|ers)?|"
    r"top[- ]?sell(?:ing)?|fast[- ]?moving|slow[- ]?moving|shelf|shelves|"
    r"category|categories|expiry|expired|damaged|units?|quantity|qty)\b",
    r"\b(?:kirana|store|shop|dukaan|dukan)\b",
]

_GREETING_RE = re.compile(
    r"^(?:hi|hii+|hello|hey|namaste|good\s+(?:morning|afternoon|evening)|"
    r"thanks|thank\s+you|ok|okay|done)[\s!.,]*$",
    re.IGNORECASE,
)

_HELP_RE = re.compile(
    r"\b(?:what\s+can\s+you\s+do|what\s+do\s+you\s+do|who\s+are\s+you|"
    r"what\s+are\s+you|how\s+can\s+you\s+help|capabilities|help)\b",
    re.IGNORECASE,
)

_FOLLOWUP_RE = re.compile(
    r"^(?:and|what\s+about|how\s+about|show\s+me|tell\s+me\s+more|"
    r"which\s+(?:ones?|products?|items?)|yes|no|ok|okay|today|yesterday|"
    r"tomorrow|this\s+week|this\s+month|last\s+week|last\s+month|"
    r"that\s+one|the\s+first\s+one|more\s+details?|details?|why|how\s+come)\b",
    re.IGNORECASE,
)


def _product_names_lower() -> List[str]:
    try:
        return [str(p.get("name", "")).lower() for p in get_all_products() if p.get("name")]
    except Exception:
        return []


def _mentions_catalog_product(text_lower: str) -> bool:
    for name in _product_names_lower():
        cleaned = name.strip()
        if len(cleaned) >= 3 and cleaned in text_lower:
            return True
        # Also allow a distinctive part of a multi-word product name.
        tokens = [t for t in re.split(r"[^a-z0-9]+", cleaned) if len(t) >= 4]
        if tokens and sum(1 for t in tokens if t in text_lower) >= 2:
            return True
    return False


def _classify_message(message: str, history: List[Dict[str, str]]) -> str:
    """Returns 'store', 'help' or 'reject' for a user message."""
    text = message.strip().lower()
    if any(re.search(pattern, text) for pattern in _UNSAFE_PATTERNS):
        return "reject"
    if any(re.search(pattern, text) for pattern in _OFF_TOPIC_PATTERNS):
        return "reject"
    if any(re.search(pattern, text) for pattern in _STORE_PATTERNS):
        return "store"
    if _mentions_catalog_product(text):
        return "store"
    if _GREETING_RE.match(text) or _HELP_RE.search(text):
        return "help"
    # Allow only short follow-ups when the earlier conversation was already about the store.
    if history and _FOLLOWUP_RE.match(text):
        prior = " ".join(str(item.get("content", "")) for item in history[-4:]).lower()
        if any(re.search(pattern, prior) for pattern in _STORE_PATTERNS):
            if len(text.split()) <= 12:
                return "store"
    return "reject"


def _sanitize_history(history: Optional[List[Any]]) -> List[Dict[str, str]]:
    if not history or ASSISTANT_HISTORY_LIMIT <= 0:
        return []
    cleaned: List[Dict[str, str]] = []
    for item in history:
        if isinstance(item, dict):
            role = item.get("role")
            content = item.get("content")
        else:
            role = getattr(item, "role", None)
            content = getattr(item, "content", None)
        role = str(role or "").strip().lower()
        content = str(content or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        cleaned.append({"role": role, "content": content[:2000]})
    return cleaned[-ASSISTANT_HISTORY_LIMIT:]


# ---------------------------------------------------------------- Tool helpers
def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _window_start(days: int) -> str:
    start = _now_utc().replace(hour=0, minute=0, second=0, microsecond=0)
    start = start - timedelta(days=max(1, days) - 1)
    return start.strftime("%Y-%m-%d %H:%M:%S")


def _today_start() -> str:
    return _now_utc().replace(hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%d %H:%M:%S")


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _find_products(query: str, limit: int = 6) -> List[Dict[str, Any]]:
    text = str(query or "").strip()
    if not text:
        return []
    # Exact product id match first.
    direct = get_product(text) or get_product(text.upper())
    if direct:
        return [direct]

    # Barcode lookup (only digits / EAN-like codes).
    if len(re.sub(r"\D", "", text)) >= 8:
        try:
            by_barcode = get_product_by_barcode(text)
            if by_barcode:
                return [by_barcode]
        except Exception:
            pass

    products = get_all_products()
    q_lower = text.lower()
    tokens = [t for t in re.split(r"[^a-z0-9]+", q_lower) if t]
    if not tokens:
        return []

    matches: List[tuple] = []
    for product in products:
        name = str(product.get("name", "")).lower()
        pid = str(product.get("product_id", "")).lower()
        category = str(product.get("category", "")).lower()
        haystack = f"{name} {pid} {category}"
        if q_lower in name or q_lower == pid:
            matches.append((100, product))
            continue
        if all(token in haystack for token in tokens):
            score = 50 + sum(len(t) for t in tokens if t in name)
            matches.append((score, product))
    matches.sort(key=lambda pair: (-pair[0], str(pair[1].get("name", "")).lower()))
    return [product for _, product in matches[:limit]]


def _sales_totals(since: str) -> Dict[str, Any]:
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT COUNT(DISTINCT o.id) AS orders_count,
                   COALESCE(SUM(oi.qty), 0) AS units_sold,
                   COALESCE(SUM(oi.qty * oi.unit_price), 0) AS revenue
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            WHERE o.status = 'COMPLETED' AND o.created_at >= ?
            """,
            (since,),
        )
        row = cur.fetchone()
        return {
            "orders_count": int(row["orders_count"] or 0) if row else 0,
            "units_sold": int(row["units_sold"] or 0) if row else 0,
            "revenue": round(_safe_float(row["revenue"] if row else 0.0), 2),
        }
    finally:
        conn.close()


def _top_product_since(since: str) -> Optional[Dict[str, Any]]:
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT oi.product_id, p.name,
                   COALESCE(SUM(oi.qty), 0) AS units_sold,
                   COALESCE(SUM(oi.qty * oi.unit_price), 0) AS revenue
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            JOIN products p ON p.product_id = oi.product_id
            WHERE o.status = 'COMPLETED' AND o.created_at >= ?
            GROUP BY oi.product_id, p.name
            ORDER BY units_sold DESC, revenue DESC
            LIMIT 1
            """,
            (since,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "product_id": row["product_id"],
            "name": row["name"],
            "units_sold": int(row["units_sold"] or 0),
            "revenue": round(_safe_float(row["revenue"]), 2),
        }
    finally:
        conn.close()


# ---------------------------------------------------------------- Read-only tools
def get_sales_summary(days: Any = 7) -> Dict[str, Any]:
    """Sales summary for the last N days using completed orders in the database."""
    period_days = _clamp_int(days, 7, 1, 90)
    since = _window_start(period_days)
    totals = _sales_totals(since)
    today = _sales_totals(_today_start())
    top_product = _top_product_since(since)
    orders_count = totals["orders_count"]
    result: Dict[str, Any] = {
        "period_days": period_days,
        "start_date": since[:10],
        "orders_count": orders_count,
        "units_sold": totals["units_sold"],
        "revenue": totals["revenue"],
        "average_order_value": round(totals["revenue"] / orders_count, 2) if orders_count else 0.0,
        "today": today,
        "top_product": top_product,
    }
    if not orders_count:
        result["message"] = f"No completed sales have been recorded in the last {period_days} day(s)."
    return result


def get_product_sales(product: Any = "", days: Any = 30) -> Dict[str, Any]:
    """Sales of matching catalog products over the last N days."""
    query = str(product or "").strip()
    period_days = _clamp_int(days, 30, 1, 365)
    if not query:
        return {
            "found": False,
            "query": "",
            "message": "Please specify a product name to check its sales.",
        }
    matches = _find_products(query, limit=5)
    if not matches:
        return {
            "found": False,
            "query": query,
            "message": f"No product matching '{query}' was found in the catalog.",
        }

    since = _window_start(period_days)
    ids = [str(p["product_id"]) for p in matches]
    placeholders = ",".join("?" for _ in ids)
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT oi.product_id,
                   COALESCE(SUM(oi.qty), 0) AS units_sold,
                   COALESCE(SUM(oi.qty * oi.unit_price), 0) AS revenue
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            WHERE o.status = 'COMPLETED'
              AND o.created_at >= ?
              AND oi.product_id IN ({placeholders})
            GROUP BY oi.product_id
            """,
            [since] + ids,
        )
        rows = {str(r["product_id"]): r for r in cur.fetchall()}
    finally:
        conn.close()

    live_stocks = get_live_stock()
    products = []
    any_sales = False
    for meta in matches:
        pid = str(meta["product_id"])
        row = rows.get(pid)
        units = int(row["units_sold"] or 0) if row else 0
        revenue = round(_safe_float(row["revenue"] if row else 0.0), 2)
        if units > 0 or revenue > 0:
            any_sales = True
        products.append({
            "product_id": pid,
            "name": meta.get("name", pid),
            "category": meta.get("category", "General"),
            "units_sold": units,
            "revenue": revenue,
            "current_stock": int(live_stocks.get(pid, meta.get("stock", 0)) or 0),
            "selling_price": _safe_float(meta.get("selling_price")),
        })

    result: Dict[str, Any] = {
        "found": True,
        "query": query,
        "period_days": period_days,
        "start_date": since[:10],
        "products": products,
    }
    if not any_sales:
        result["message"] = f"No sales recorded for the matching product(s) in the last {period_days} day(s)."
    return result


def _is_low_status(product: Dict[str, Any], pred: Dict[str, Any], stock: int) -> str:
    if stock <= 0:
        return "out"
    lead_days = _clamp_int(product.get("lead_days"), 2, 1, 60)
    risk = str(pred.get("risk", "ok"))
    if risk in ("urgent", "soon") or stock <= lead_days * 2:
        return "low"
    return "ok"


def get_low_stock_products(limit: Any = 10) -> Dict[str, Any]:
    """Products that are out of stock or low on stock, using live stock + forecasts."""
    max_items = _clamp_int(limit, 10, 1, 30)
    products = get_all_products()
    live_stocks = get_live_stock()
    preds = get_predictions()

    items: List[Dict[str, Any]] = []
    for product in products:
        pid = str(product["product_id"])
        stock = max(0, int(live_stocks.get(pid, product.get("stock", 0)) or 0))
        pred = preds.get(pid, {}) or {}
        status = _is_low_status(product, pred, stock)
        if status == "ok":
            continue
        items.append({
            "product_id": pid,
            "name": product.get("name", pid),
            "category": product.get("category", "General"),
            "stock": stock,
            "status": status,
            "risk": pred.get("risk", "urgent" if stock == 0 else "ok"),
            "lead_days": _clamp_int(product.get("lead_days"), 2, 1, 60),
            "days_left": round(_safe_float(pred.get("days_left", 0.0)), 1),
            "daily_demand": round(_safe_float(pred.get("daily_demand", 0.0)), 2),
            "suggested_reorder_qty": int(pred.get("suggested_reorder_qty", 0) or 0),
        })

    items.sort(key=lambda item: (
        0 if item["status"] == "out" else 1,
        0 if item["risk"] == "urgent" else 1,
        item["stock"],
        item["days_left"],
    ))
    total = len(items)
    items = items[:max_items]
    result: Dict[str, Any] = {
        "total_low_or_out": total,
        "count": len(items),
        "items": items,
    }
    if not items:
        result["message"] = "No products are currently low on stock or out of stock."
    return result


def get_best_selling_products(days: Any = 30, limit: Any = 5) -> Dict[str, Any]:
    """Best-selling products by units sold in completed orders over the last N days."""
    period_days = _clamp_int(days, 30, 1, 365)
    max_items = _clamp_int(limit, 5, 1, 20)
    since = _window_start(period_days)
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT oi.product_id, p.name, p.category,
                   COALESCE(SUM(oi.qty), 0) AS units_sold,
                   COALESCE(SUM(oi.qty * oi.unit_price), 0) AS revenue
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            JOIN products p ON p.product_id = oi.product_id
            WHERE o.status = 'COMPLETED' AND o.created_at >= ?
            GROUP BY oi.product_id, p.name, p.category
            ORDER BY units_sold DESC, revenue DESC
            LIMIT ?
            """,
            (since, max_items),
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    live_stocks = get_live_stock()
    items = []
    for row in rows:
        pid = str(row["product_id"])
        items.append({
            "product_id": pid,
            "name": row["name"],
            "category": row["category"],
            "units_sold": int(row["units_sold"] or 0),
            "revenue": round(_safe_float(row["revenue"]), 2),
            "current_stock": int(live_stocks.get(pid, 0) or 0),
        })

    result: Dict[str, Any] = {
        "period_days": period_days,
        "start_date": since[:10],
        "items": items,
    }
    if not items:
        result["message"] = f"No completed sales have been recorded in the last {period_days} day(s)."
    return result


def _forecast_payload(pred: Dict[str, Any], product: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    pid = str(pred.get("product_id", (product or {}).get("product_id", "")))
    return {
        "product_id": pid,
        "name": pred.get("name", (product or {}).get("name", pid)),
        "category": pred.get("category", (product or {}).get("category", "General")),
        "stock": int(pred.get("stock", 0) or 0),
        "forecast_units_7d": round(_safe_float(pred.get("forecast_units_7d", 0.0)), 1),
        "range_low": round(_safe_float(pred.get("range_low", 0.0)), 1),
        "range_high": round(_safe_float(pred.get("range_high", 0.0)), 1),
        "daily_demand": round(_safe_float(pred.get("daily_demand", 0.0)), 2),
        "stockout_prob_3d": round(_safe_float(pred.get("stockout_prob_3d", 0.0)), 3),
        "days_left": round(_safe_float(pred.get("days_left", 0.0)), 1),
        "risk": pred.get("risk", "ok"),
        "lead_days": int(pred.get("lead_days", 1) or 1),
        "suggested_reorder_qty": int(pred.get("suggested_reorder_qty", 0) or 0),
        "insufficient_history": bool(pred.get("insufficient_history", False)),
        "reason": pred.get("reason", ""),
    }


def get_demand_forecast(product: Any = None) -> Dict[str, Any]:
    """Demand forecast for one product or a store-wide 7-day overview."""
    query = str(product or "").strip()
    if query:
        matches = _find_products(query, limit=5)
        if not matches:
            return {
                "found": False,
                "query": query,
                "message": f"No product matching '{query}' was found in the catalog.",
            }
        forecasts = []
        for meta in matches:
            pred = get_prediction_for_product(str(meta["product_id"]))
            if pred:
                forecasts.append(_forecast_payload(pred, meta))
        result: Dict[str, Any] = {
            "found": True,
            "query": query,
            "horizon_days": 7,
            "products": forecasts,
        }
        if forecasts and all(item["insufficient_history"] for item in forecasts):
            result["message"] = (
                "There is not enough sales history for these products to produce a reliable forecast yet."
            )
        return result

    preds = get_predictions()
    products = {str(p["product_id"]): p for p in get_all_products()}
    forecastable = []
    insufficient = 0
    urgent_or_soon = 0
    for pid, pred in preds.items():
        if pred.get("insufficient_history"):
            insufficient += 1
            continue
        if pred.get("risk") in ("urgent", "soon"):
            urgent_or_soon += 1
        if _safe_float(pred.get("forecast_units_7d", 0.0)) > 0:
            forecastable.append(_forecast_payload(pred, products.get(pid)))
    forecastable.sort(key=lambda item: (-item["forecast_units_7d"], item["name"].lower()))
    result = {
        "horizon_days": 7,
        "basis": "Next 7 days estimated from recent sales history",
        "top_forecasts": forecastable[:5],
        "urgent_or_soon_count": urgent_or_soon,
        "products_without_enough_history": insufficient,
    }
    if not forecastable:
        result["message"] = (
            "Not enough sales history yet to produce reliable demand forecasts. "
            "Record some completed sales first."
        )
    return result


def get_restock_suggestions(limit: Any = 8) -> Dict[str, Any]:
    """Suggested reorder quantities and estimated cost from the forecast service."""
    max_items = _clamp_int(limit, 8, 1, 25)
    preds = get_predictions()
    products = {str(p["product_id"]): p for p in get_all_products()}
    items: List[Dict[str, Any]] = []
    for pid, pred in preds.items():
        qty = int(pred.get("suggested_reorder_qty", 0) or 0)
        if qty <= 0:
            continue
        meta = products.get(str(pid), {})
        unit_cost = _safe_float(meta.get("cost_price", 0.0))
        items.append({
            "product_id": str(pid),
            "name": pred.get("name", meta.get("name", pid)),
            "category": pred.get("category", meta.get("category", "General")),
            "stock": int(pred.get("stock", 0) or 0),
            "risk": pred.get("risk", "ok"),
            "days_left": round(_safe_float(pred.get("days_left", 0.0)), 1),
            "daily_demand": round(_safe_float(pred.get("daily_demand", 0.0)), 2),
            "suggested_reorder_qty": qty,
            "unit_cost": round(unit_cost, 2),
            "estimated_cost": round(qty * unit_cost, 2),
            "reason": pred.get("reason", ""),
        })
    items.sort(key=lambda item: (
        0 if item["risk"] == "urgent" else (1 if item["risk"] == "soon" else 2),
        -item["suggested_reorder_qty"],
        item["days_left"],
    ))
    total_items = len(items)
    total_cost = round(sum(item["estimated_cost"] for item in items), 2)
    limited = items[:max_items]
    result: Dict[str, Any] = {
        "total_items": total_items,
        "shown": len(limited),
        "total_estimated_cost": total_cost,
        "items": limited,
    }
    if not limited:
        result["message"] = "No restocking is needed right now based on current stock and forecasts."
    return result


def get_inventory_summary() -> Dict[str, Any]:
    """Live inventory totals, stock health and category breakdown."""
    products = get_all_products()
    live_stocks = get_live_stock()
    preds = get_predictions()

    total_units = 0
    out_of_stock = 0
    low_stock = 0
    cost_value = 0.0
    retail_value = 0.0
    categories: Dict[str, Dict[str, Any]] = {}
    sections: Dict[str, Dict[str, Any]] = {}

    for product in products:
        pid = str(product["product_id"])
        stock = max(0, int(live_stocks.get(pid, product.get("stock", 0)) or 0))
        cost = _safe_float(product.get("cost_price", 0.0))
        price = _safe_float(product.get("selling_price", 0.0))
        total_units += stock
        cost_value += stock * cost
        retail_value += stock * price

        status = _is_low_status(product, preds.get(pid, {}) or {}, stock)
        if status == "out":
            out_of_stock += 1
        elif status == "low":
            low_stock += 1

        cat_name = str(product.get("category") or "General")
        cat = categories.setdefault(cat_name, {"category": cat_name, "products": 0, "units": 0})
        cat["products"] += 1
        cat["units"] += stock

        section_name = str(product.get("shelf_section") or "counter")
        sec = sections.setdefault(section_name, {"section": section_name, "products": 0, "units": 0})
        sec["products"] += 1
        sec["units"] += stock

    return {
        "total_products": len(products),
        "total_units_in_stock": total_units,
        "out_of_stock_products": out_of_stock,
        "low_stock_products": low_stock,
        "ok_stock_products": max(0, len(products) - out_of_stock - low_stock),
        "inventory_cost_value": round(cost_value, 2),
        "inventory_retail_value": round(retail_value, 2),
        "categories": sorted(categories.values(), key=lambda c: (-c["units"], c["category"])),
        "sections": sorted(sections.values(), key=lambda s: (-s["units"], s["section"])),
    }


# ---------------------------------------------------------------- Tool schemas
def get_unmet_requests() -> Dict[str, Any]:
    """Lists customer-requested products (unmet demand groups).

    Reuses the Unmet Demand / Demand Intelligence grouping so the assistant
    reports the same grouped requests the dashboard shows, including
    not-in-catalogue, out-of-stock and in-stock groups.
    """
    from services.unmet import get_ranked_unmet_groups

    data = get_ranked_unmet_groups() or {}
    status_labels = {
        "not_in_catalog": "Not in catalogue",
        "out_of_stock": "Out of stock",
        "in_stock": "In stock",
    }
    groups: List[Dict[str, Any]] = []
    for bucket in ("not_in_catalog", "out_of_stock", "in_stock"):
        for item in data.get(bucket) or []:
            status = bucket.replace("_", " ")
            groups.append({
                "name": item.get("name") or item.get("group_key") or "Unnamed request",
                "status": status,
                "status_label": status_labels.get(bucket, status),
                "request_count": int(item.get("request_count") or 0),
                "total_qty": int(item.get("total_qty") or item.get("count") or 0),
                "note": item.get("note") or "",
                "matched_product": item.get("matched_product"),
            })
    groups.sort(key=lambda g: (-int(g["total_qty"]), str(g["name"]).lower()))
    total_quantity = int(
        data.get("total_unmet_count")
        or sum(int(g["total_qty"]) for g in groups)
    )
    total_requests = int(
        data.get("total_requests")
        or sum(int(g["request_count"]) for g in groups)
    )
    return {
        "total_requests": total_requests,
        "total_quantity": total_quantity,
        "count": len(groups),
        "groups": groups,
    }


TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_sales_summary",
            "description": "Get actual sales totals (revenue, orders, units sold), today's sales and the top-selling product for the last N days from completed store orders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "Number of days to summarize, from 1 to 90. Defaults to 7.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_product_sales",
            "description": "Get actual units sold, revenue and current stock for a specific product (or matching products) over the last N days.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product": {
                        "type": "string",
                        "description": "Product name or product ID, for example 'Parle-G', 'Amul Taaza Milk' or 'P101'.",
                    },
                    "days": {
                        "type": "integer",
                        "description": "Number of days to check, from 1 to 365. Defaults to 30.",
                    },
                },
                "required": ["product"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_low_stock_products",
            "description": "List products that are out of stock or low on stock, with current stock, risk and suggested reorder quantity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of items to return. Defaults to 10.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_best_selling_products",
            "description": "List the best-selling products ranked by actual units sold in completed orders over the last N days.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "Number of days to consider. Defaults to 30.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of products to return. Defaults to 5.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_demand_forecast",
            "description": "Get the 7-day demand forecast from the existing forecasting service for one product, or a store-wide forecast overview when no product is given.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product": {
                        "type": "string",
                        "description": "Optional product name or product ID. Omit for a store-wide forecast overview.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_restock_suggestions",
            "description": "Get restock/reorder recommendations with suggested quantities, urgency and estimated cost based on current stock and forecasts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of suggestions to return. Defaults to 8.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_inventory_summary",
            "description": "Get a live inventory summary: total products, total units, out-of-stock and low-stock counts, stock value and category/section breakdown.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_unmet_requests",
            "description": "List customer-requested products (unmet demand groups) with each group's status (not in catalogue, out of stock, or in stock), request count and total quantity.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]

TOOL_FUNCTIONS = {
    "get_sales_summary": get_sales_summary,
    "get_product_sales": get_product_sales,
    "get_low_stock_products": get_low_stock_products,
    "get_best_selling_products": get_best_selling_products,
    "get_demand_forecast": get_demand_forecast,
    "get_restock_suggestions": get_restock_suggestions,
    "get_inventory_summary": get_inventory_summary,
    "get_unmet_requests": get_unmet_requests,
}


def execute_tool(name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Executes one of the fixed read-only tools. Unknown tools are rejected."""
    args = args if isinstance(args, dict) else {}
    try:
        if name == "get_sales_summary":
            return get_sales_summary(days=args.get("days", 7))
        if name == "get_product_sales":
            return get_product_sales(
                product=args.get("product", args.get("query", "")),
                days=args.get("days", 30),
            )
        if name == "get_low_stock_products":
            return get_low_stock_products(limit=args.get("limit", 10))
        if name == "get_best_selling_products":
            return get_best_selling_products(
                days=args.get("days", 30),
                limit=args.get("limit", 5),
            )
        if name == "get_demand_forecast":
            return get_demand_forecast(product=args.get("product"))
        if name == "get_restock_suggestions":
            return get_restock_suggestions(limit=args.get("limit", 8))
        if name == "get_inventory_summary":
            return get_inventory_summary()
        if name == "get_unmet_requests":
            return get_unmet_requests()
        return {"error": f"Tool '{name}' is not available."}
    except Exception:
        return {"error": "Could not retrieve this store information right now."}


# ---------------------------------------------------------------- Ollama client
def _post_ollama(payload: Dict[str, Any]) -> Dict[str, Any]:
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.post(
            OLLAMA_CHAT_URL,
            json=payload,
            timeout=(OLLAMA_CONNECT_TIMEOUT_SECONDS, OLLAMA_TIMEOUT_SECONDS),
        )
    except requests.exceptions.Timeout:
        raise AssistantUnavailableError(
            "The local AI model took too long to respond. It may still be loading; "
            "please try again in a moment."
        )
    except requests.exceptions.ConnectionError:
        raise AssistantUnavailableError(
            "I can't reach the local AI model right now. Please make sure Ollama is "
            "running on this computer (default http://localhost:11434), then try again."
        )
    except requests.exceptions.RequestException:
        raise AssistantUnavailableError(
            "The local AI model is unavailable right now. Please make sure Ollama is "
            "running and try again."
        )
    finally:
        session.close()

    if response.status_code >= 400:
        try:
            error_text = str((response.json() or {}).get("error", ""))
        except ValueError:
            error_text = response.text or ""
        lowered = error_text.lower()
        if "not found" in lowered or response.status_code == 404:
            raise AssistantUnavailableError(
                f"The local model '{OLLAMA_MODEL}' is not installed in Ollama. "
                f"Run: ollama pull {OLLAMA_MODEL}"
            )
        raise AssistantUnavailableError(
            "The local AI model could not complete the request. Please try again."
        )

    try:
        data = response.json()
    except ValueError:
        raise AssistantUnavailableError(
            "The local AI model returned an unreadable response. Please try again."
        )
    if not isinstance(data, dict):
        raise AssistantUnavailableError(
            "The local AI model returned an unexpected response. Please try again."
        )
    if data.get("error") and not data.get("message"):
        error_text = str(data.get("error"))
        if "not found" in error_text.lower():
            raise AssistantUnavailableError(
                f"The local model '{OLLAMA_MODEL}' is not installed in Ollama. "
                f"Run: ollama pull {OLLAMA_MODEL}"
            )
        raise AssistantUnavailableError(
            "The local AI model could not complete the request. Please try again."
        )
    return data


def _parse_days(message: str, default: int = 7) -> int:
    lower = message.lower()
    match = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", lower)
    if match:
        return _clamp_int(match.group(1), default, 1, 90)
    match = re.search(r"\b(\d{1,3})\s+days?\b", lower)
    if match:
        return _clamp_int(match.group(1), default, 1, 90)
    if re.search(r"\btoday(?:'s)?\b", lower):
        return 1
    if re.search(r"\b(?:this\s+)?week\b", lower):
        return 7
    if re.search(r"\b(?:this\s+)?month\b|\b30\s+days?\b", lower):
        return 30
    if re.search(r"\bquarter\b", lower):
        return 90
    return default


def _extract_product_query(message: str) -> str:
    lower = message.lower()
    products = get_all_products()
    # Exact catalog name or product id first, longest names preferred.
    sorted_products = sorted(products, key=lambda p: len(str(p.get("name", ""))), reverse=True)
    for product in sorted_products:
        name = str(product.get("name", "")).lower()
        pid = str(product.get("product_id", "")).lower()
        if (name and name in lower) or (pid and re.search(rf"\b{re.escape(pid)}\b", lower)):
            return str(product.get("name", ""))

    # Explicit phrases such as "sales of Parle-G" or "how much did Amul milk sell".
    patterns = [
        r"(?:sales|sold|selling|sell|revenue)\s+(?:of|for)\s+([a-z0-9][a-z0-9\s\-']{1,60})",
        r"how\s+(?:much|many)\s+(?:did|does|do|have|has)?\s*(?:i|we|you)?\s*(?:sell|sold)\s+(?:of\s+)?([a-z0-9][a-z0-9\s\-']{1,60})",
        r"how\s+(?:much|many)\s+([a-z0-9][a-z0-9\s\-']{1,60}?)\s+(?:did|does|do|have|has)\s+(?:i|we|you)?\s*(?:sell|sold)",
        r"how\s+(?:much|many)\s+(?:did|does|do|have|has)\s+([a-z0-9][a-z0-9\s\-']{1,60}?)\s+(?:sell|sold)",
        r"how\s+(?:much|many)\s+([a-z0-9][a-z0-9\s\-']{1,60}?)\s+(?:sell|sold)",
        r"(?:sales|sold)\s+([a-z0-9][a-z0-9\s\-']{1,60})",
    ]
    separators = r"[?.!,]| \b(?:in|over|for|last|this|past|today|week|month|sales|sold|sell|selling)\b"
    for pattern in patterns:
        match = re.search(pattern, lower)
        if match:
            candidate = re.split(separators, match.group(1), maxsplit=1)[0].strip(" -'")
            if candidate and len(candidate) >= 2:
                return candidate

    # Fallback: match distinctive tokens from a catalog product name in the message.
    message_tokens = set(re.findall(r"[a-z0-9]+", lower))
    best_name = ""
    best_score = 0
    for product in products:
        name = str(product.get("name", ""))
        name_lower = name.lower()
        words = re.findall(r"[a-z0-9]+", name_lower)
        score = sum(1 for word in words if len(word) >= 4 and word in message_tokens)
        first_word = words[0] if words else ""
        if len(first_word) >= 4 and first_word in lower:
            score += 3
        if score > best_score:
            best_score = score
            best_name = name
    return best_name if best_score > 0 else ""


def select_tools_for_message(message: str) -> List[Dict[str, Any]]:
    """Deterministically selects read-only tools needed for a store question.

    These tools are pre-fetched so the model always answers from real store data
    even if it forgets to request a tool itself. The model may still call more
    tools during the normal tool-calling loop.
    """
    lower = message.lower()
    selected: List[Dict[str, Any]] = []
    seen = set()

    def add(name: str, args: Optional[Dict[str, Any]] = None) -> None:
        key = (name, json.dumps(args or {}, sort_keys=True))
        if key not in seen:
            seen.add(key)
            selected.append({"name": name, "arguments": args or {}})

    has_product_sales_intent = bool(
        re.search(r"\b(?:sales|sold|selling|sell|revenue)\b", lower)
        and (
            re.search(r"\b(?:of|for)\b", lower)
            or re.search(r"\bhow\s+(?:much|many)\b", lower)
            or re.search(r"\b(?:product|item)\b", lower)
        )
    )
    if has_product_sales_intent and not re.search(
        r"\b(?:overview|summary|total\s+sales|sales\s+report)\b", lower
    ):
        product = _extract_product_query(message)
        if product:
            add("get_product_sales", {"product": product, "days": _parse_days(message, 30)})

    if re.search(
        r"\b(?:sales\s+(?:overview|summary|report|trend)|(?:overview|summary)\s+of\s+sales|"
        r"total\s+(?:sales|revenue)|revenue|earnings|income|"
        r"how\s+much\s+(?:did|have|has)?\s*(?:i|we)?\s*(?:make|made|earn|earned|sell|sold|sale)|"
        r"orders?\s+(?:today|this\s+week|this\s+month)|sales)\b",
        lower,
    ):
        # Avoid double-triggering "sales" when a specific product sales query was selected.
        if not (has_product_sales_intent and selected):
            add("get_sales_summary", {"days": _parse_days(message, 7)})

    if re.search(
        r"\b(?:low[\s-]*stock|out[\s-]*of[\s-]*stock|out\s+of\s+stock|running\s+(?:low|out)|"
        r"run(?:s|ning)?\s+out|shortage|stock\s+alerts?|stockout|which\s+(?:products?|items?).*"
        r"(?:low|short|out)|items?\s+(?:are\s+)?(?:low|short)|low\s+inventory)\b",
        lower,
    ):
        add("get_low_stock_products", {"limit": 10})

    if re.search(r"\bnot\s+in\s+(?:stock|catalogue|catalog)\b", lower):
        add("get_low_stock_products", {"limit": 30})

    if re.search(
        r"\b(?:requested|missing|unmet)\s+(?:products?|items?|requests?)\b"
        r"|\b(?:products?|items?|requests?)\s+(?:are\s+)?(?:requested|missing|unmet)\b",
        lower,
    ):
        add("get_unmet_requests", {})

    if re.search(
        r"\b(?:best[\s-]*sell(?:ing|er|ers)?|top[\s-]*sell(?:ing|ers?)?|top\s+products?|"
        r"fast[\s-]*moving|most\s+(?:popular|sold|selling)|highest\s+selling|"
        r"what\s+sells\s+most|bestsellers?)\b",
        lower,
    ):
        add("get_best_selling_products", {"days": _parse_days(message, 30), "limit": 5})

    if re.search(
        r"\b(?:forecast|forecasting|predict(?:ion|ions)?|future\s+demand|"
        r"expected\s+demand|demand\s+(?:forecast|trend|prediction|overview)|"
        r"how\s+much\s+(?:will|might|should)\s+(?:i|we)\s+sell|upcoming\s+demand)\b",
        lower,
    ):
        product = _extract_product_query(message)
        add("get_demand_forecast", {"product": product} if product else {})

    if re.search(
        r"\b(?:restock(?:ing)?|reorder(?:ing)?|replenish(?:ment)?|"
        r"what\s+should\s+(?:i|we)\s+(?:buy|order|purchase|restock)|"
        r"what\s+(?:to|should\s+i)\s+(?:buy|order|purchase)|"
        r"purchase\s+(?:order|suggestions?)|order\s+suggestions?|stock\s+up)\b",
        lower,
    ):
        add("get_restock_suggestions", {"limit": 8})

    if re.search(
        r"\b(?:inventory\s+(?:summary|overview|status|report|value)|"
        r"stock\s+(?:summary|overview|status|report|value)|total\s+(?:inventory|stock)|"
        r"overall\s+inventory|catalog\s+(?:summary|overview)|"
        r"how\s+much\s+(?:stock|inventory)|inventory)\b",
        lower,
    ):
        add("get_inventory_summary", {})

    if not selected:
        if re.search(r"\b(?:sales|revenue|orders?|sell|sold|income|earnings?|money|cash)\b", lower):
            add("get_sales_summary", {"days": _parse_days(message, 7)})
        elif re.search(r"\b(?:stock|inventory)\b", lower):
            add("get_inventory_summary", {})
        elif re.search(r"\b(?:products?|catalog|catalogue|items?)\b", lower):
            add("get_inventory_summary", {})
    if not selected and re.search(r"\b(?:profit|profitable|money|revenue|earnings?)\b", lower):
        add("get_best_selling_products", {"days": _parse_days(message, 30), "limit": 5})
    return selected


def _parse_arguments(raw_args: Any) -> Dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        text = raw_args.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def generate_reply(message: str, history: Optional[List[Any]] = None) -> Dict[str, Any]:
    """Returns {'reply', 'tools_used', 'refused'} for a user message."""
    raw = str(message or "").strip()
    if not raw:
        raise ValueError("Message is required")
    raw = raw[:2000]
    safe_history = _sanitize_history(history)

    classification = _classify_message(raw, safe_history)
    if classification == "reject":
        return {"reply": REFUSAL_MESSAGE, "tools_used": [], "refused": True}
    if classification == "help":
        return {"reply": HELP_MESSAGE, "tools_used": [], "refused": False}

    messages: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(safe_history)
    messages.append({"role": "user", "content": raw})

    payload: Dict[str, Any] = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "tools": TOOL_SCHEMAS,
        "stream": False,
        "think": False,
    }
    tools_used: List[str] = []

    # Pre-fetch the deterministic tools for clear store-data questions so the
    # model always answers from real database/forecast values. The model can
    # still request additional tools through normal tool calling below.
    prefetched = select_tools_for_message(raw)
    if prefetched:
        prefetched_calls = []
        prefetched_results = []
        for tool in prefetched:
            name = tool["name"]
            args = tool.get("arguments") or {}
            result = execute_tool(name, args)
            if name not in tools_used:
                tools_used.append(name)
            prefetched_calls.append({
                "function": {
                    "name": name,
                    "arguments": args,
                }
            })
            prefetched_results.append({
                "role": "tool",
                "tool_name": name,
                "content": json.dumps(result, ensure_ascii=False, default=str),
            })
        payload["messages"].append({
            "role": "assistant",
            "content": "",
            "tool_calls": prefetched_calls,
        })
        payload["messages"].extend(prefetched_results)

    for round_index in range(ASSISTANT_MAX_TOOL_ROUNDS + 1):
        data = _post_ollama(payload)
        message_obj = data.get("message") or {}
        if not isinstance(message_obj, dict):
            message_obj = {}
        content = str(message_obj.get("content") or "").strip()
        tool_calls = message_obj.get("tool_calls") or []

        if tool_calls and round_index < ASSISTANT_MAX_TOOL_ROUNDS:
            clean_calls = []
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") or {}
                if not isinstance(function, dict):
                    continue
                clean_calls.append({
                    "function": {
                        "name": str(function.get("name") or ""),
                        "arguments": _parse_arguments(function.get("arguments")),
                    }
                })
            if not clean_calls:
                break
            payload["messages"].append({
                "role": "assistant",
                "content": content,
                "tool_calls": clean_calls,
            })
            for call in clean_calls:
                function = call["function"]
                name = function["name"]
                args = function["arguments"]
                if name in TOOL_FUNCTIONS:
                    result = execute_tool(name, args)
                    if name not in tools_used:
                        tools_used.append(name)
                else:
                    result = {"error": f"Tool '{name}' is not available."}
                payload["messages"].append({
                    "role": "tool",
                    "tool_name": name,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })
            continue

        if content:
            return {"reply": content, "tools_used": tools_used, "refused": False}
        break

    return {
        "reply": "I couldn't produce an answer from the store data. Please try rephrasing your question.",
        "tools_used": tools_used,
        "refused": False,
    }
