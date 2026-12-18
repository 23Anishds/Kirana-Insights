"""ML prediction service for Kirana Insight.

Generates model features from live database transactions (via
``services.features``) and scores them with the existing LightGBM bundle.
Stock changes never retrain the model; they only refresh feature snapshots and
invalidate the in-memory prediction cache.
"""
import math
import joblib
import numpy as np
import pandas as pd
from typing import Dict, Any, Optional

from config import (
    MODELS_PATH,
    DEFAULT_LEAD_DAYS,
    DEFAULT_SAFETY_STOCK,
    URGENT_PROB_THRESHOLD,
    SOON_PROB_THRESHOLD,
    SAFETY_STOCK_Z,
    RESIDUAL_Q10,
    RESIDUAL_Q90,
)
from db import get_all_products, get_live_stock
from services.features import compute_features

# Global in-memory cache
_BUNDLE = None
_PREDICTIONS_CACHE = None


def load_model_bundle():
    global _BUNDLE
    if _BUNDLE is None:
        _BUNDLE = joblib.load(MODELS_PATH)
    return _BUNDLE


def invalidate_cache():
    global _PREDICTIONS_CACHE
    _PREDICTIONS_CACHE = None


def _build_model_matrix(bundle, feature_rows):
    """Builds a validated, correctly ordered numeric matrix for the bundle."""
    feature_names = list(bundle["features"])
    rows = []
    for row in feature_rows:
        features = row.get("features", {})
        values = []
        for name in feature_names:
            try:
                number = float(features.get(name, 0.0))
            except (TypeError, ValueError):
                number = 0.0
            if not math.isfinite(number):
                number = 0.0
            values.append(number)
        rows.append(values)
    frame = pd.DataFrame(rows, columns=feature_names)
    if frame.isna().any().any():
        frame = frame.fillna(0.0)
    return frame[feature_names]


def _predict_bundle(bundle, feature_rows):
    """Returns (forecast_7d, low, high, stockout_prob) arrays."""
    if not feature_rows:
        empty = np.array([], dtype=float)
        return empty, empty, empty, empty
    X = _build_model_matrix(bundle, feature_rows)
    Xt = bundle["pre"].transform(X)

    pred = np.clip(bundle["reg"].predict(Xt), 0, None)
    prob = bundle["clf"].predict_proba(Xt)[:, 1]

    if "low" in bundle and bundle["low"] is not None:
        low = np.clip(bundle["low"].predict(Xt), 0, None)
    else:
        low = np.clip(pred + RESIDUAL_Q10, 0, None)
    if "high" in bundle and bundle["high"] is not None:
        high = np.clip(bundle["high"].predict(Xt), 0, None)
    else:
        high = np.clip(pred + RESIDUAL_Q90, 0, None)
    low = np.minimum(low, pred)
    high = np.maximum(high, pred)
    return pred, low, high, prob


def _lead_days_for(product_meta: Dict[str, Any]) -> int:
    raw = product_meta.get("lead_days")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return int(DEFAULT_LEAD_DAYS)
    return value


def get_predictions() -> Dict[str, Dict[str, Any]]:
    """Generates or retrieves cached predictions for all products from live data."""
    global _PREDICTIONS_CACHE
    if _PREDICTIONS_CACHE is not None:
        return _PREDICTIONS_CACHE

    bundle = load_model_bundle()
    db_products = {p["product_id"]: p for p in get_all_products()}
    live_stocks = get_live_stock()
    feature_rows = compute_features()

    sufficient_pids = [
        pid for pid, row in feature_rows.items()
        if pid in db_products and row.get("sufficient_history")
    ]
    sufficient_rows = [feature_rows[pid] for pid in sufficient_pids]
    pred_arr, low_arr, high_arr, prob_arr = _predict_bundle(bundle, sufficient_rows)
    score_by_pid = {
        pid: (float(pred_arr[i]), float(low_arr[i]), float(high_arr[i]), float(prob_arr[i]))
        for i, pid in enumerate(sufficient_pids)
    }

    results: Dict[str, Dict[str, Any]] = {}
    for pid, pmeta in db_products.items():
        row = feature_rows.get(pid)
        live_stock = max(0, int(live_stocks.get(pid, pmeta.get("stock", 0)) or 0))
        lead_days = _lead_days_for(pmeta)
        sufficient = bool(row and row.get("sufficient_history"))
        features = row.get("features", {}) if row else {}
        extended = row.get("extended", {}) if row else {}
        roll28_mean = float(features.get("roll28_mean", 0.0) or 0.0)
        roll28_std = float(features.get("roll28_std", 0.0) or 0.0)

        if sufficient and pid in score_by_pid:
            raw_pred, raw_low, raw_high, raw_prob = score_by_pid[pid]
            forecast_7d_raw = max(0.0, raw_pred)
            forecast_7d = round(forecast_7d_raw, 1)
            stockout_prob_3d = round(float(np.clip(raw_prob, 0.0, 1.0)), 3)
            range_low = max(0.0, round(float(raw_low), 1))
            range_high = max(range_low, round(float(raw_high), 1))
            if range_high <= range_low:
                range_high = round(range_low + 0.1, 1)
            safety_stock = SAFETY_STOCK_Z * roll28_std * math.sqrt(lead_days)
            daily_demand = round(forecast_7d / 7.0, 2)
            lead_time_demand = round(daily_demand * lead_days, 2)
            reason_prefix = ""
        else:
            # New / never-sold products: do not fabricate a model forecast.
            forecast_7d_raw = 0.0
            forecast_7d = 0.0
            stockout_prob_3d = 0.0
            range_low = 0.0
            range_high = 0.0
            safety_stock = float(DEFAULT_SAFETY_STOCK)
            daily_demand = 0.0
            lead_time_demand = 0.0
            reason_prefix = "Insufficient sales history to forecast reliably. "

        days_left = max(0.0, round(live_stock / max(daily_demand, 0.1), 1))

        if live_stock == 0:
            risk = "urgent"
        elif days_left <= lead_days or stockout_prob_3d >= URGENT_PROB_THRESHOLD:
            risk = "urgent"
        elif days_left <= (lead_days + 3) or stockout_prob_3d >= SOON_PROB_THRESHOLD:
            risk = "soon"
        else:
            risk = "ok"

        if reason_prefix:
            reason = f"{reason_prefix}Current stock is {live_stock}."
        elif live_stock == 0:
            reason = f"Out of stock! Daily sales demand is about {daily_demand:.1f} units."
        elif risk in ("urgent", "soon"):
            reason = f"Stock is {live_stock} and you sell about {daily_demand:.1f} a day (runs out in {int(days_left)} days)."
        else:
            reason = f"Stock is {live_stock} and you sell about {daily_demand:.1f} a day."

        # Smart replenishment: demand during lead time + safety stock - current stock.
        safety_stock_display = round(float(safety_stock), 1)
        suggested_qty = max(
            0,
            int(math.ceil(lead_time_demand + safety_stock_display - live_stock)),
        )

        results[pid] = {
            "product_id": pid,
            "name": pmeta.get("name", pid),
            "category": pmeta.get("category", "General"),
            "shelf_section": pmeta.get("shelf_section", "counter"),
            "stock": live_stock,
            "lead_days": lead_days,
            "forecast_units_7d": forecast_7d,
            "daily_demand": daily_demand,
            "stockout_prob_3d": stockout_prob_3d,
            "days_left": days_left,
            "risk": risk,
            "reason": reason,
            "safety_stock": safety_stock_display,
            "suggested_reorder_qty": suggested_qty,
            "lead_time_demand": round(lead_time_demand, 2),
            "range_low": range_low,
            "range_high": range_high,
            "roll28_mean": round(roll28_mean, 1),
            "roll28_std": round(roll28_std, 2),
            "sales_7d": extended.get("sales_7d", 0.0),
            "sales_14d": extended.get("sales_14d", 0.0),
            "sales_30d": extended.get("sales_30d", 0.0),
            "avg_daily_7d": extended.get("avg_daily_7d", 0.0),
            "avg_daily_14d": extended.get("avg_daily_14d", 0.0),
            "avg_daily_30d": extended.get("avg_daily_30d", 0.0),
            "sales_trend": extended.get("sales_trend", 0.0),
            "history_days": int(extended.get("history_days", 0) or 0),
            "insufficient_history": not sufficient,
            "feature_date": row.get("feature_date") if row else None,
        }

    _PREDICTIONS_CACHE = results
    return results


def get_prediction_for_product(product_id: str) -> Optional[Dict[str, Any]]:
    preds = get_predictions()
    return preds.get(product_id)
