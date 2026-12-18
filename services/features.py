"""Dynamic sales features computed from live database transactions.

The feature store keeps two lightweight tables:

* ``sales_daily``      - one dense row per store/product/date (zero-sale days included)
* ``product_features`` - latest feature snapshot per store/product (JSON + key columns)

All features are derived from ``orders``/``order_items``, ``products`` and
``stock_movements`` so the trained LightGBM model can be served against live
data without retraining.  Both tables are written with delete+insert inside a
transaction, which makes historical rebuilds safe to run repeatedly.
"""
from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from config import (
    BASE_DIR,
    MIN_HISTORY_DAYS,
    STORE_ID,
)

# Matches the alphabetical category encoding used when the model was trained.
CATEGORY_CODES = {
    "Bakery": 0,
    "Beverages": 1,
    "Biscuits": 2,
    "Dairy": 3,
    "Instant Food": 4,
    "Personal Care": 5,
    "Snacks": 6,
    "Staples": 7,
}

# Fallback list mirrors artifacts/feature_config.json. The artifact is read if
# present so serving stays aligned with the trained bundle without modifying it.
DEFAULT_MODEL_FEATURES = [
    "day_of_week", "is_weekend", "month", "day_of_month", "is_festival_period",
    "margin_pct", "stock_start", "days_of_cover", "lag_1", "lag_7", "lag_14",
    "roll7_mean", "roll28_mean", "roll28_std", "days_since_last_sale",
    "days_since_last_count", "last_shrinkage", "store_bills_lag1",
    "store_bills_roll7", "store_peak_hour_28d", "units_sold", "stock_end",
    "stockout_flag", "inferred_restock_qty", "trend_ratio", "cv28",
    "sold_vs_avg", "ewm7", "cover_ratio", "low_stock", "dow_sin", "dow_cos",
    "pay_week", "days_to_festival", "days_since_festival", "cat", "pid",
    "store_avg", "product_avg",
]


def _load_model_feature_names() -> List[str]:
    config_path = os.path.join(BASE_DIR, "artifacts", "feature_config.json")
    try:
        with open(config_path, "r", encoding="utf-8") as handle:
            features = json.load(handle).get("features")
            if isinstance(features, list) and features:
                return [str(f) for f in features]
    except Exception:
        pass
    return list(DEFAULT_MODEL_FEATURES)


MODEL_FEATURE_NAMES = _load_model_feature_names()


# ---------------------------------------------------------------- helpers
def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_of_date(value: Optional[Any] = None) -> date:
    if value is None:
        return _utc_now().date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return _utc_now().date()


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError:
            return None


def _parse_timestamp(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(text[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _row_get(row: Any, key: str, index: int, default: Any = None) -> Any:
    try:
        if hasattr(row, "keys"):
            keys = row.keys()
            if key in keys:
                return row[key]
        return row[index]
    except Exception:
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _product_numeric_id(product_id: str) -> int:
    digits = "".join(ch for ch in str(product_id) if ch.isdigit())
    if digits:
        try:
            return int(digits)
        except ValueError:
            pass
    return sum(ord(ch) for ch in str(product_id)) % 100000


def _open_connection(conn=None):
    if conn is not None:
        return conn, False
    from db import get_db
    return get_db(), True


# ---------------------------------------------------------------- schema
def _ensure_feature_tables(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sales_daily (
            store_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            sale_date TEXT NOT NULL,
            units_sold REAL NOT NULL DEFAULT 0,
            revenue REAL NOT NULL DEFAULT 0,
            profit REAL NOT NULL DEFAULT 0,
            stock_end INTEGER NOT NULL DEFAULT 0,
            stockout_flag INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (store_id, product_id, sale_date)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS product_features (
            store_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            feature_date TEXT NOT NULL,
            features_json TEXT NOT NULL,
            sales_7d REAL NOT NULL DEFAULT 0,
            sales_14d REAL NOT NULL DEFAULT 0,
            sales_30d REAL NOT NULL DEFAULT 0,
            avg_daily_7d REAL NOT NULL DEFAULT 0,
            avg_daily_14d REAL NOT NULL DEFAULT 0,
            avg_daily_30d REAL NOT NULL DEFAULT 0,
            sales_trend REAL NOT NULL DEFAULT 0,
            history_days INTEGER NOT NULL DEFAULT 0,
            sufficient_history INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (store_id, product_id)
        )
    """)


def ensure_feature_tables(conn=None) -> None:
    """Creates feature-store tables if they do not exist.

    When an existing connection is passed, the DDL runs in that connection's
    current transaction (no implicit commit), so POS mutations stay atomic.
    """
    if conn is not None:
        _ensure_feature_tables(conn)
        return
    connection, close_when_done = _open_connection(None)
    try:
        with connection:
            _ensure_feature_tables(connection)
    finally:
        if close_when_done:
            connection.close()


# ---------------------------------------------------------------- data loading
def _load_db_snapshot(conn) -> Dict[str, Any]:
    cur = conn.cursor()

    cur.execute("SELECT * FROM products ORDER BY product_id")
    raw_products = cur.fetchall()
    products: Dict[str, Dict[str, Any]] = {}
    for row in raw_products:
        product = dict(row) if hasattr(row, "keys") else {
            "product_id": _row_get(row, "product_id", 0),
            "name": _row_get(row, "name", 1),
            "category": _row_get(row, "category", 2),
            "shelf_section": _row_get(row, "shelf_section", 3),
            "selling_price": _row_get(row, "selling_price", 4),
            "cost_price": _row_get(row, "cost_price", 5),
            "stock": _row_get(row, "stock", 6),
            "lead_days": _row_get(row, "lead_days", 7),
        }
        products[str(product["product_id"])] = product

    cur.execute("SELECT id, created_at, status FROM orders")
    orders: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        if hasattr(row, "keys"):
            orders.append({
                "id": _row_get(row, "id", 0),
                "created_at": _row_get(row, "created_at", 1),
                "status": _row_get(row, "status", 2),
            })
        else:
            orders.append({
                "id": _row_get(row, "id", 0),
                "created_at": _row_get(row, "created_at", 1),
                "status": _row_get(row, "status", 2),
            })

    cur.execute("""
        SELECT o.id AS order_id, o.created_at AS created_at, oi.product_id AS product_id,
               oi.qty AS qty, oi.unit_price AS unit_price
        FROM order_items oi
        JOIN orders o ON oi.order_id = o.id
        WHERE o.status = 'COMPLETED'
    """)
    sale_items: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        sale_items.append({
            "order_id": _row_get(row, "order_id", 0),
            "created_at": _row_get(row, "created_at", 1),
            "product_id": str(_row_get(row, "product_id", 2)),
            "qty": _safe_int(_row_get(row, "qty", 3)),
            "unit_price": _safe_float(_row_get(row, "unit_price", 4)),
        })

    cur.execute("SELECT product_id, delta, reason, created_at FROM stock_movements")
    movements: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        movements.append({
            "product_id": str(_row_get(row, "product_id", 0)),
            "delta": _safe_int(_row_get(row, "delta", 1)),
            "reason": str(_row_get(row, "reason", 2) or ""),
            "created_at": _row_get(row, "created_at", 3),
        })

    return {
        "products": products,
        "orders": orders,
        "sale_items": sale_items,
        "movements": movements,
    }


def _aggregate_transactions(data: Dict[str, Any]) -> Dict[str, Any]:
    products = data["products"]
    sales: Dict[Tuple[str, date], Dict[str, float]] = {}
    order_dates: Dict[int, date] = {}
    order_timestamps: Dict[int, datetime] = {}

    for order in data["orders"]:
        if str(order.get("status") or "").upper() != "COMPLETED":
            continue
        created = _parse_timestamp(order.get("created_at"))
        if not created:
            continue
        order_dates[_safe_int(order.get("id"))] = created.date()
        order_timestamps[_safe_int(order.get("id"))] = created

    for item in data["sale_items"]:
        created = _parse_timestamp(item.get("created_at"))
        if not created:
            continue
        sale_day = created.date()
        pid = item["product_id"]
        qty = max(0, _safe_int(item.get("qty")))
        if qty == 0:
            continue
        product = products.get(pid, {})
        cost = _safe_float(product.get("cost_price"), 0.0)
        unit_price = _safe_float(item.get("unit_price"), _safe_float(product.get("selling_price"), 0.0))
        key = (pid, sale_day)
        bucket = sales.setdefault(key, {"units": 0.0, "revenue": 0.0, "profit": 0.0})
        bucket["units"] += float(qty)
        bucket["revenue"] += float(qty) * unit_price
        bucket["profit"] += float(qty) * (unit_price - cost)

    movements_by_product: Dict[str, List[Dict[str, Any]]] = {}
    for movement in data["movements"]:
        parsed = _parse_timestamp(movement.get("created_at"))
        if not parsed:
            continue
        entry = dict(movement)
        entry["_date"] = parsed.date()
        entry["_timestamp"] = parsed
        movements_by_product.setdefault(movement["product_id"], []).append(entry)

    for entries in movements_by_product.values():
        entries.sort(key=lambda m: (m["_timestamp"], m.get("id", 0)))

    return {
        "sales": sales,
        "order_dates": order_dates,
        "order_timestamps": order_timestamps,
        "movements_by_product": movements_by_product,
    }


# ---------------------------------------------------------------- feature computation
def _dense_window(sales: Dict[Tuple[str, date], Dict[str, float]], pid: str,
                  end: date, days: int) -> List[float]:
    values: List[float] = []
    for offset in range(days - 1, -1, -1):
        day = end - timedelta(days=offset)
        values.append(_safe_float(sales.get((pid, day), {}).get("units"), 0.0))
    return values


def _mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _sample_std(values: List[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = _mean(values)
    variance = sum((v - avg) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(max(0.0, variance))


def _ewm(values: List[float], span: int = 7) -> float:
    if not values:
        return 0.0
    alpha = 2.0 / (span + 1.0)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def _compute_snapshot(conn, as_of: date, product_ids: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    data = _load_db_snapshot(conn)
    aggregated = _aggregate_transactions(data)
    products: Dict[str, Dict[str, Any]] = data["products"]
    sales = aggregated["sales"]
    order_dates = aggregated["order_dates"]
    order_timestamps = aggregated["order_timestamps"]
    movements_by_product = aggregated["movements_by_product"]

    target_ids = list(products.keys()) if product_ids is None else [
        str(pid) for pid in product_ids if str(pid) in products
    ]
    target_set: Set[str] = set(target_ids)

    # Earliest relevant transaction date determines history span.
    all_dates: List[date] = list({d for (_, d) in sales.keys()})
    all_dates.extend(order_dates.values())
    earliest_tx_date = min(all_dates) if all_dates else as_of
    if earliest_tx_date > as_of:
        earliest_tx_date = as_of

    # Daily dense rows are generated from the earliest transaction (or 30 days ago).
    daily_start = min(earliest_tx_date, as_of - timedelta(days=29))
    if daily_start > as_of:
        daily_start = as_of

    total_history_days = (as_of - earliest_tx_date).days + 1
    total_units_store = sum(bucket["units"] for (pid, day), bucket in sales.items() if day <= as_of)
    store_avg = total_units_store / max(1, total_history_days * max(1, len(products)))

    # Store-level bill counts and peak hour.
    bills_by_date: Dict[date, int] = {}
    hours_28d: Dict[int, int] = {}
    for oid, created in order_timestamps.items():
        d = created.date()
        if d > as_of:
            continue
        bills_by_date[d] = bills_by_date.get(d, 0) + 1
        if (as_of - d).days <= 27:
            hours_28d[created.hour] = hours_28d.get(created.hour, 0) + 1
    store_peak_hour = max(hours_28d.items(), key=lambda kv: kv[1])[0] if hours_28d else 15
    store_bills_lag1 = float(bills_by_date.get(as_of - timedelta(days=1), 0))
    bills_7d = sum(float(bills_by_date.get(as_of - timedelta(days=i), 0)) for i in range(7))
    store_bills_roll7 = bills_7d / 7.0

    # Dense daily aggregates (for persistence) for target products.
    daily_rows: List[Dict[str, Any]] = []
    stock_by_product_day: Dict[str, Dict[date, int]] = {}
    for pid in target_ids:
        product = products[pid]
        product_movements = movements_by_product.get(pid, [])
        movement_by_day: Dict[date, int] = {}
        for movement in product_movements:
            d = movement["_date"]
            movement_by_day[d] = movement_by_day.get(d, 0) + _safe_int(movement["delta"])

        running_stock = 0
        day = daily_start
        current_stock = max(0, _safe_int(product.get("stock"), 0))
        stock_history: Dict[date, int] = {}
        first_movement_date = min((m["_date"] for m in product_movements), default=as_of)
        while day <= as_of:
            running_stock = max(0, running_stock + movement_by_day.get(day, 0))
            bucket = sales.get((pid, day), {})
            units = _safe_float(bucket.get("units"), 0.0)
            revenue = _safe_float(bucket.get("revenue"), 0.0)
            profit = _safe_float(bucket.get("profit"), 0.0)
            stock_end = current_stock if day == as_of else running_stock
            if day >= first_movement_date or day == as_of:
                stock_history[day] = int(max(0, stock_end))
            daily_rows.append({
                "store_id": STORE_ID,
                "product_id": pid,
                "sale_date": day.isoformat(),
                "units_sold": round(units, 4),
                "revenue": round(revenue, 2),
                "profit": round(profit, 2),
                "stock_end": int(max(0, stock_end)),
                "stockout_flag": 1 if max(0, stock_end) == 0 else 0,
            })
            day += timedelta(days=1)
        stock_by_product_day[pid] = stock_history

    feature_rows: Dict[str, Dict[str, Any]] = {}
    recent_series_by_product: Dict[str, List[Dict[str, Any]]] = {}
    now_text = _utc_now().strftime("%Y-%m-%d %H:%M:%S")

    for pid in target_ids:
        product = products[pid]
        sale_dates = [d for (sale_pid, d), bucket in sales.items()
                      if sale_pid == pid and d <= as_of and bucket.get("units", 0) > 0]
        total_units_product = sum(
            _safe_float(bucket.get("units"), 0.0)
            for (sale_pid, d), bucket in sales.items()
            if sale_pid == pid and d <= as_of
        )
        earliest_sale = min(sale_dates) if sale_dates else None
        history_days = (as_of - earliest_sale).days + 1 if earliest_sale else 0
        sufficient_history = bool(history_days >= MIN_HISTORY_DAYS and total_units_product > 0)

        window60 = _dense_window(sales, pid, as_of, 60)
        last7 = window60[-7:]
        last14 = window60[-14:]
        last28 = window60[-28:]
        last30 = window60[-30:]

        sales_7d = sum(last7)
        sales_14d = sum(last14)
        sales_30d = sum(last30)
        avg_daily_7d = sales_7d / 7.0
        avg_daily_14d = sales_14d / 14.0
        avg_daily_30d = sales_30d / 30.0

        roll7_mean = avg_daily_7d
        roll28_mean = _mean(last28)
        roll28_std = _sample_std(last28)
        sales_trend = (avg_daily_7d / avg_daily_30d) if avg_daily_30d > 0 else 0.0

        lag_1 = last7[-2] if len(last7) >= 2 else 0.0
        lag_7 = last7[0] if len(last7) >= 7 else 0.0
        lag_14 = last14[0] if len(last14) >= 14 else 0.0

        days_since_last_sale = (as_of - max(sale_dates)).days if sale_dates else 60
        product_movements = movements_by_product.get(pid, [])
        count_dates = [
            m["_date"] for m in product_movements
            if m["_date"] <= as_of and (
                m["reason"].upper().startswith("ADJUSTMENT") or m["reason"].upper().startswith("INITIAL")
            )
        ]
        days_since_last_count = (as_of - max(count_dates)).days if count_dates else 30

        shrinkage = sum(
            abs(_safe_int(m["delta"])) for m in product_movements
            if m["_date"] <= as_of and (as_of - m["_date"]).days < 30
            and m["reason"].upper().startswith("ADJUSTMENT") and _safe_int(m["delta"]) < 0
        )
        restock_7d = sum(
            _safe_int(m["delta"]) for m in product_movements
            if m["_date"] <= as_of and (as_of - m["_date"]).days < 7
            and _safe_int(m["delta"]) > 0
            and (m["reason"].upper().startswith("PURCHASE") or m["reason"].upper().startswith("RECEIVE"))
        )

        live_stock = max(0, _safe_int(product.get("stock"), 0))
        selling_price = _safe_float(product.get("selling_price"), 0.0)
        cost_price = _safe_float(product.get("cost_price"), 0.0)
        margin_pct = ((selling_price - cost_price) / selling_price) if selling_price > 0 else 0.0
        units_today = last7[-1] if last7 else 0.0
        dow = as_of.weekday()
        day_of_month = as_of.day
        category = str(product.get("category") or "General")
        dow_sin = math.sin(2.0 * math.pi * dow / 7.0)
        dow_cos = math.cos(2.0 * math.pi * dow / 7.0)
        product_avg = total_units_product / max(1, total_history_days)

        features: Dict[str, float] = {
            "day_of_week": dow,
            "is_weekend": 1 if dow >= 5 else 0,
            "month": as_of.month,
            "day_of_month": day_of_month,
            "is_festival_period": 0,
            "margin_pct": round(margin_pct, 6),
            "stock_start": float(live_stock),
            "days_of_cover": live_stock / max(roll28_mean, 0.01),
            "lag_1": lag_1,
            "lag_7": lag_7,
            "lag_14": lag_14,
            "roll7_mean": roll7_mean,
            "roll28_mean": roll28_mean,
            "roll28_std": roll28_std,
            "days_since_last_sale": float(days_since_last_sale),
            "days_since_last_count": float(days_since_last_count),
            "last_shrinkage": float(shrinkage),
            "store_bills_lag1": store_bills_lag1,
            "store_bills_roll7": store_bills_roll7,
            "store_peak_hour_28d": float(store_peak_hour),
            "units_sold": units_today,
            "stock_end": float(live_stock),
            "stockout_flag": 1 if live_stock == 0 else 0,
            "inferred_restock_qty": float(restock_7d),
            "trend_ratio": roll7_mean / (roll28_mean + 0.01),
            "cv28": roll28_std / (roll28_mean + 0.01),
            "sold_vs_avg": units_today - roll7_mean,
            "ewm7": _ewm(window60, span=7),
            "cover_ratio": live_stock / (roll7_mean * 7.0 + 1.0),
            "low_stock": 1 if live_stock <= roll7_mean * 2.0 else 0,
            "dow_sin": dow_sin,
            "dow_cos": dow_cos,
            "pay_week": 1 if day_of_month <= 7 else 0,
            "days_to_festival": 60,
            "days_since_festival": 60,
            "cat": CATEGORY_CODES.get(category, -1),
            "pid": _product_numeric_id(pid),
            "store_avg": store_avg,
            "product_avg": product_avg,
        }

        # Ordered model feature dict.
        ordered_features = {name: _safe_float(features.get(name), 0.0) for name in MODEL_FEATURE_NAMES}
        zero_sale_days_30d = sum(1 for value in last30 if value <= 0)
        stock_history = stock_by_product_day.get(pid, {})
        stockout_days_30d = sum(
            1 for offset in range(30)
            if stock_history.get(as_of - timedelta(days=offset), 1) == 0
        )

        extended = dict(ordered_features)
        extended.update({
            "sales_7d": round(sales_7d, 4),
            "sales_14d": round(sales_14d, 4),
            "sales_30d": round(sales_30d, 4),
            "avg_daily_7d": round(avg_daily_7d, 4),
            "avg_daily_14d": round(avg_daily_14d, 4),
            "avg_daily_30d": round(avg_daily_30d, 4),
            "sales_trend": round(sales_trend, 4),
            "zero_sale_days_30d": zero_sale_days_30d,
            "stockout_days_30d": stockout_days_30d,
            "total_units_sold": round(total_units_product, 4),
            "history_days": int(history_days),
            "sufficient_history": bool(sufficient_history),
        })

        row = {
            "store_id": STORE_ID,
            "product_id": pid,
            "feature_date": as_of.isoformat(),
            "features": ordered_features,
            "extended": extended,
            "sales_7d": round(sales_7d, 4),
            "sales_14d": round(sales_14d, 4),
            "sales_30d": round(sales_30d, 4),
            "avg_daily_7d": round(avg_daily_7d, 4),
            "avg_daily_14d": round(avg_daily_14d, 4),
            "avg_daily_30d": round(avg_daily_30d, 4),
            "sales_trend": round(sales_trend, 4),
            "history_days": int(history_days),
            "sufficient_history": bool(sufficient_history),
            "zero_sale_days_30d": zero_sale_days_30d,
            "stockout_days_30d": stockout_days_30d,
            "total_units_sold": round(total_units_product, 4),
            "live_stock": live_stock,
            "above_target_days": None,
            "updated_at": now_text,
        }
        feature_rows[pid] = row
        recent_series_by_product[pid] = [
            {"date": (as_of - timedelta(days=offset)).isoformat(),
             "units_sold": _safe_float(sales.get((pid, as_of - timedelta(days=offset)), {}).get("units"), 0.0)}
            for offset in range(29, -1, -1)
        ]

    return {
        "as_of": as_of,
        "daily_rows": daily_rows,
        "feature_rows": feature_rows,
        "recent_series": recent_series_by_product,
    }


# ---------------------------------------------------------------- public API
def compute_features(product_ids: Optional[Iterable[str]] = None,
                     as_of_date: Optional[Any] = None,
                     conn=None) -> Dict[str, Dict[str, Any]]:
    """Computes live feature snapshots straight from database transactions."""
    connection, close_when_done = _open_connection(conn)
    try:
        snapshot = _compute_snapshot(connection, _as_of_date(as_of_date), product_ids)
        return snapshot["feature_rows"]
    finally:
        if close_when_done:
            connection.close()


def _upsert_feature_row(conn, row: Dict[str, Any]) -> None:
    cur = conn.cursor()
    cur.execute(
        "DELETE FROM product_features WHERE store_id = ? AND product_id = ?",
        (row["store_id"], row["product_id"]),
    )
    cur.execute("""
        INSERT INTO product_features (
            store_id, product_id, feature_date, features_json,
            sales_7d, sales_14d, sales_30d,
            avg_daily_7d, avg_daily_14d, avg_daily_30d,
            sales_trend, history_days, sufficient_history, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        row["store_id"], row["product_id"], row["feature_date"],
        json.dumps(row["extended"], ensure_ascii=True, sort_keys=False),
        _safe_float(row["sales_7d"]), _safe_float(row["sales_14d"]), _safe_float(row["sales_30d"]),
        _safe_float(row["avg_daily_7d"]), _safe_float(row["avg_daily_14d"]), _safe_float(row["avg_daily_30d"]),
        _safe_float(row["sales_trend"]), _safe_int(row["history_days"]),
        1 if row["sufficient_history"] else 0, row["updated_at"],
    ))


def refresh_features_for_products(conn, product_ids: Iterable[str],
                                  as_of_date: Optional[Any] = None) -> Dict[str, Dict[str, Any]]:
    """Recomputes sales aggregates + features for affected products inside conn.

    Does not commit or close ``conn`` so callers can keep the mutation and the
    feature refresh in the same database transaction.
    """
    ids = [str(pid) for pid in dict.fromkeys(product_ids)]
    if not ids:
        return {}
    _ensure_feature_tables(conn)
    as_of = _as_of_date(as_of_date)
    snapshot = _compute_snapshot(conn, as_of, ids)
    cur = conn.cursor()

    # Replace dense daily aggregates for affected products (idempotent).
    placeholders = ",".join("?" for _ in ids)
    cur.execute(
        f"DELETE FROM sales_daily WHERE store_id = ? AND product_id IN ({placeholders})",
        [STORE_ID] + ids,
    )
    for row in snapshot["daily_rows"]:
        cur.execute("""
            INSERT INTO sales_daily (
                store_id, product_id, sale_date, units_sold, revenue, profit,
                stock_end, stockout_flag
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            row["store_id"], row["product_id"], row["sale_date"],
            row["units_sold"], row["revenue"], row["profit"],
            row["stock_end"], row["stockout_flag"],
        ))

    for row in snapshot["feature_rows"].values():
        _upsert_feature_row(conn, row)
    return snapshot["feature_rows"]


def rebuild_all(conn=None, as_of_date: Optional[Any] = None,
                store_id: str = STORE_ID) -> Dict[str, Any]:
    """Rebuilds sales_daily and product_features from existing transactions.

    Delete+insert inside one transaction means running it repeatedly cannot
    create duplicate rows.
    """
    connection, close_when_done = _open_connection(conn)
    try:
        own_transaction = close_when_done
        if own_transaction:
            connection.__enter__()
        try:
            _ensure_feature_tables(connection)
            as_of = _as_of_date(as_of_date)
            snapshot = _compute_snapshot(connection, as_of, None)
            cur = connection.cursor()
            cur.execute("DELETE FROM sales_daily WHERE store_id = ?", (store_id,))
            for row in snapshot["daily_rows"]:
                cur.execute("""
                    INSERT INTO sales_daily (
                        store_id, product_id, sale_date, units_sold, revenue, profit,
                        stock_end, stockout_flag
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    row["store_id"], row["product_id"], row["sale_date"],
                    row["units_sold"], row["revenue"], row["profit"],
                    row["stock_end"], row["stockout_flag"],
                ))
            cur.execute("DELETE FROM product_features WHERE store_id = ?", (store_id,))
            for row in snapshot["feature_rows"].values():
                _upsert_feature_row(connection, row)
        except Exception:
            if own_transaction:
                connection.__exit__(*__import__("sys").exc_info())
                own_transaction = False
            raise
        else:
            if own_transaction:
                connection.__exit__(None, None, None)
                own_transaction = False
        return {
            "store_id": store_id,
            "as_of_date": as_of.isoformat(),
            "products": len(snapshot["feature_rows"]),
            "daily_rows": len(snapshot["daily_rows"]),
            "daily_start": daily_start_iso(snapshot["daily_rows"]),
        }
    finally:
        if close_when_done:
            connection.close()


def daily_start_iso(rows: List[Dict[str, Any]]) -> Optional[str]:
    if not rows:
        return None
    return min(r["sale_date"] for r in rows)


def get_daily_sales_series(product_id: str, days: int = 28,
                           as_of_date: Optional[Any] = None,
                           conn=None) -> List[Dict[str, Any]]:
    """Returns dense daily units for a product (zero-sale days included)."""
    connection, close_when_done = _open_connection(conn)
    try:
        as_of = _as_of_date(as_of_date)
        data = _load_db_snapshot(connection)
        aggregated = _aggregate_transactions(data)
        sales = aggregated["sales"]
        result = []
        for offset in range(days - 1, -1, -1):
            d = as_of - timedelta(days=offset)
            units = _safe_float(sales.get((str(product_id), d), {}).get("units"), 0.0)
            result.append({"date": d, "units_sold": units})
        return result
    finally:
        if close_when_done:
            connection.close()


