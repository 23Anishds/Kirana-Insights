"""ML prediction service for Kirana Insight.
Integrates trained LightGBM models with live database stock and validation residuals.
"""
import math
import joblib
import numpy as np
import pandas as pd
from typing import Dict, Any, List, Optional

from config import (
    MODELS_PATH,
    LATEST_FEATURES_CSV,
    STORE_ID,
    URGENT_PROB_THRESHOLD,
    SOON_PROB_THRESHOLD,
    SAFETY_STOCK_Z,
    RESIDUAL_Q10,
    RESIDUAL_Q90,
)
from db import get_live_stock, get_all_products

# Global in-memory cache
_BUNDLE = None
_BASELINE_FEATURES_DF = None
_PREDICTIONS_CACHE = None


def load_model_bundle():
    global _BUNDLE, _BASELINE_FEATURES_DF
    if _BUNDLE is None:
        _BUNDLE = joblib.load(MODELS_PATH)
    if _BASELINE_FEATURES_DF is None:
        _BASELINE_FEATURES_DF = pd.read_csv(LATEST_FEATURES_CSV, parse_dates=["date"])
        if STORE_ID:
            _BASELINE_FEATURES_DF = _BASELINE_FEATURES_DF[_BASELINE_FEATURES_DF.store_id == STORE_ID].copy()
    return _BUNDLE, _BASELINE_FEATURES_DF


def invalidate_cache():
    global _PREDICTIONS_CACHE
    _PREDICTIONS_CACHE = None


def get_predictions() -> Dict[str, Dict[str, Any]]:
    """Generates or retrieves cached predictions for all products using live stock."""
    global _PREDICTIONS_CACHE
    if _PREDICTIONS_CACHE is not None:
        return _PREDICTIONS_CACHE

    bundle, base_df = load_model_bundle()
    live_stocks = get_live_stock()
    db_products = {p["product_id"]: p for p in get_all_products()}

    # Work on a copy of features
    df = base_df.copy()

    # Override stale stock in feature row with current live stock
    for idx, row in df.iterrows():
        pid = row["product_id"]
        live_stock = max(0, int(live_stocks.get(pid, row["stock_end"])))
        roll7_mean = max(0.01, float(row.get("roll7_mean", 1.0)))

        df.at[idx, "stock_start"] = live_stock
        df.at[idx, "stock_end"] = live_stock
        df.at[idx, "days_of_cover"] = live_stock / roll7_mean
        df.at[idx, "cover_ratio"] = live_stock / (roll7_mean * 7 + 1)
        df.at[idx, "low_stock"] = 1 if live_stock <= roll7_mean * 2 else 0
        df.at[idx, "stockout_flag"] = 1 if live_stock == 0 else 0

    # Transform features with saved preprocessor pipeline
    X = bundle["pre"].transform(df[bundle["features"]])

    # Predict regression (7-day demand) and classification (3-day stockout prob)
    pred_7d_raw = np.clip(bundle["reg"].predict(X), 0, None)
    prob_3d_raw = bundle["clf"].predict_proba(X)[:, 1]

    results = {}
    for i, (_, row) in enumerate(df.iterrows()):
        pid = row["product_id"]
        product_meta = db_products.get(pid, {})
        name = product_meta.get("name", pid)
        category = product_meta.get("category", row.get("category", "General"))
        section = product_meta.get("shelf_section", "counter")
        lead_days = int(product_meta.get("lead_days", 2))
        live_stock = max(0, int(live_stocks.get(pid, int(row["stock_end"]))))

        forecast_7d = round(float(pred_7d_raw[i]), 1)
        daily_demand = max(0.1, round(forecast_7d / 7.0, 1))
        stockout_prob_3d = round(float(prob_3d_raw[i]), 3)

        # Days of runway left
        days_left = max(0.0, round(live_stock / max(daily_demand, 0.1), 1))

        # Risk classification
        if live_stock == 0:
            risk = "urgent"
        elif days_left <= lead_days or stockout_prob_3d >= URGENT_PROB_THRESHOLD:
            risk = "urgent"
        elif days_left <= (lead_days + 3) or stockout_prob_3d >= SOON_PROB_THRESHOLD:
            risk = "soon"
        else:
            risk = "ok"

        # Truthful reason template
        if live_stock == 0:
            reason = f"Out of stock! Daily sales demand is about {daily_demand:.1f} units."
        elif risk == "urgent":
            reason = f"Stock is {live_stock} and you sell about {daily_demand:.1f} a day (runs out in {int(days_left)} days)."
        elif risk == "soon":
            reason = f"Stock is {live_stock} and you sell about {daily_demand:.1f} a day (runs out in {int(days_left)} days)."
        else:
            reason = f"Stock is {live_stock} and you sell about {daily_demand:.1f} a day."

        # Safety stock & suggested reorder quantity
        roll28_std = max(0.1, float(row.get("roll28_std", 1.0)))
        safety_stock = SAFETY_STOCK_Z * roll28_std * math.sqrt(lead_days)
        suggested_qty = max(0, int(math.ceil(forecast_7d + safety_stock - live_stock)))

        # Forecast range based on 10th & 90th percentile validation residuals
        range_low = max(0.0, round(forecast_7d + RESIDUAL_Q10, 1))
        range_high = max(forecast_7d, round(forecast_7d + RESIDUAL_Q90, 1))

        results[pid] = {
            "product_id": pid,
            "name": name,
            "category": category,
            "shelf_section": section,
            "stock": live_stock,
            "lead_days": lead_days,
            "forecast_units_7d": forecast_7d,
            "daily_demand": daily_demand,
            "stockout_prob_3d": stockout_prob_3d,
            "days_left": days_left,
            "risk": risk,
            "reason": reason,
            "safety_stock": round(safety_stock, 1),
            "suggested_reorder_qty": suggested_qty,
            "range_low": range_low,
            "range_high": range_high,
            "roll28_mean": round(float(row.get("roll28_mean", 0)), 1),
            "roll28_std": round(roll28_std, 2),
        }

    # Handle any newly created catalog products that might not be in base_df
    for pid, pmeta in db_products.items():
        if pid not in results:
            live_stock = max(0, int(live_stocks.get(pid, pmeta["stock"])))
            results[pid] = {
                "product_id": pid,
                "name": pmeta["name"],
                "category": pmeta["category"],
                "shelf_section": pmeta["shelf_section"],
                "stock": live_stock,
                "lead_days": pmeta["lead_days"],
                "forecast_units_7d": 7.0,
                "daily_demand": 1.0,
                "stockout_prob_3d": 0.5 if live_stock < 2 else 0.1,
                "days_left": round(live_stock / 1.0, 1),
                "risk": "urgent" if live_stock <= 0 else ("soon" if live_stock <= 3 else "ok"),
                "reason": f"New product: Stock is {live_stock}.",
                "safety_stock": 2.0,
                "suggested_reorder_qty": max(0, 10 - live_stock),
                "range_low": 4.0,
                "range_high": 11.0,
                "roll28_mean": 1.0,
                "roll28_std": 0.5,
            }

    _PREDICTIONS_CACHE = results
    return results


def get_prediction_for_product(product_id: str) -> Optional[Dict[str, Any]]:
    preds = get_predictions()
    return preds.get(product_id)
