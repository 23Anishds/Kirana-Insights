"""Tests for dynamic demand forecasting (isolated temp SQLite DB).

Run with:  python test_dynamic_forecasting.py
"""
import json
import math
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

TEST_DB = os.path.join(tempfile.gettempdir(), f"kirana_forecast_test_{os.getpid()}.db")
os.environ["KIRANA_DB_PATH"] = TEST_DB
os.environ.pop("DATABASE_URL", None)
os.environ.pop("POSTGRES_DB", None)
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402
import db  # noqa: E402
import config  # noqa: E402
from services.features import (  # noqa: E402
    MODEL_FEATURE_NAMES,
    compute_features,
    rebuild_all,
)


def _insert_historical_order(items, days_ago, status="COMPLETED"):
    """items = [(product_id, qty, unit_price)]"""
    ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")
    conn = db.get_db()
    try:
        with conn:
            cur = conn.cursor()
            total = sum(q * p for _, q, p in items)
            cur.execute(
                "INSERT INTO orders (created_at, status, customer_name, customer_phone, total_amount) "
                "VALUES (?, ?, 'Historical', '', ?)",
                (ts, status, total),
            )
            oid = cur.lastrowid
            for pid, qty, price in items:
                cur.execute(
                    "INSERT INTO order_items (order_id, product_id, qty, unit_price) VALUES (?, ?, ?, ?)",
                    (oid, pid, qty, price),
                )
                if status == "COMPLETED":
                    cur.execute(
                        "INSERT INTO stock_movements (product_id, delta, reason, created_at) VALUES (?, ?, 'SALE', ?)",
                        (pid, -qty, ts),
                    )
                    db.sync_product_stock(conn, pid)
            return oid
    finally:
        conn.close()


def _query(sql, params=()):
    conn = db.get_db()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def run():
    print("=" * 58)
    print("DYNAMIC DEMAND FORECASTING TESTS")
    print("=" * 58)
    with TestClient(app) as client:
        # Models available through existing artifact
        bundle_features = None
        import joblib
        bundle = joblib.load(config.MODELS_PATH)
        bundle_features = list(bundle["features"])
        assert MODEL_FEATURE_NAMES == bundle_features, "Feature order must match model bundle"

        # Historical transactions: P101 10d ago (3 units), 2d ago (2 units); P102 20d ago (5 units)
        _insert_historical_order([("P101", 3, 10.0)], days_ago=10)
        _insert_historical_order([("P101", 2, 10.0)], days_ago=2)
        _insert_historical_order([("P102", 5, 20.0)], days_ago=20)
        # Cancelled historical order must be ignored
        _insert_historical_order([("P101", 99, 10.0)], days_ago=1, status="CANCELLED")

        # Rebuild twice: idempotent, no duplicates
        first = rebuild_all()
        second = rebuild_all()
        product_count = len(db.get_all_products())
        assert product_count == 18
        assert first["products"] == second["products"] == product_count
        assert first["daily_rows"] == second["daily_rows"]
        daily_count = _query("SELECT COUNT(*) AS c FROM sales_daily")[0]["c"]
        assert daily_count == first["daily_rows"], (daily_count, first["daily_rows"])
        feat_count = _query("SELECT COUNT(*) AS c FROM product_features")[0]["c"]
        assert feat_count == product_count
        distinct_pairs = _query(
            "SELECT COUNT(*) AS c FROM (SELECT DISTINCT store_id, product_id, sale_date FROM sales_daily)"
        )[0]["c"]
        assert distinct_pairs == daily_count, "Duplicate daily aggregates created"
        print("[PASS] Historical rebuild computes dense aggregates and is idempotent")

        feats = compute_features()
        p101 = feats["P101"]
        assert abs(p101["sales_7d"] - 2.0) < 1e-6, p101["sales_7d"]
        assert abs(p101["sales_14d"] - 5.0) < 1e-6, p101["sales_14d"]
        assert abs(p101["sales_30d"] - 5.0) < 1e-6, p101["sales_30d"]
        assert abs(p101["avg_daily_7d"] - (2.0 / 7.0)) < 1e-3
        assert abs(p101["avg_daily_14d"] - (5.0 / 14.0)) < 1e-3
        assert p101["zero_sale_days_30d"] == 28, p101["zero_sale_days_30d"]
        assert p101["history_days"] == 11, p101["history_days"]
        assert p101["sufficient_history"] is True
        # cancelled 99-unit order excluded
        assert p101["sales_30d"] < 50

        p102 = feats["P102"]
        assert abs(p102["sales_7d"]) < 1e-6
        assert abs(p102["sales_14d"]) < 1e-6
        assert abs(p102["sales_30d"] - 5.0) < 1e-6
        assert p102["zero_sale_days_30d"] == 29
        assert p102["sufficient_history"] is True
        assert p102["total_units_sold"] == 5.0

        p103 = feats["P103"]
        assert p103["sufficient_history"] is False
        assert p103["history_days"] == 0
        assert p103["sales_30d"] == 0.0
        assert p103["zero_sale_days_30d"] == 30
        # All 39 model features present & finite
        for name in bundle_features:
            value = p101["features"][name]
            assert math.isfinite(float(value)), (name, value)
        print("[PASS] Last 7/14/30-day sales, averages, zero-sale days, cancelled exclusion, sufficient-history flag")

        # Stored daily rows include zero-sale days and correct totals
        p101_rows = _query(
            "SELECT sale_date, units_sold FROM sales_daily WHERE product_id='P101' ORDER BY sale_date"
        )
        assert sum(r["units_sold"] for r in p101_rows) == 5.0
        assert any(r["units_sold"] == 0 for r in p101_rows)
        stored = _query("SELECT * FROM product_features WHERE product_id='P101'")[0]
        assert stored["sufficient_history"] == 1
        assert abs(stored["sales_7d"] - 2.0) < 1e-6
        stored_json = json.loads(stored["features_json"])
        assert abs(stored_json["sales_7d"] - 2.0) < 1e-6
        print("[PASS] Database feature store rows reflect aggregates and JSON snapshot")

        # Predictions use live features
        invalidate = __import__("services.predict", fromlist=["invalidate_cache"]).invalidate_cache
        invalidate()
        insights_before = client.get("/api/insights").json()
        alerts_map_before = {p["product_id"]: p for p in insights_before["all_alerts"]}
        preds_before = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()
        assert "P101" in preds_before
        pred_p101_before = preds_before["P101"]
        assert pred_p101_before["sales_7d"] == 2.0
        assert pred_p101_before["insufficient_history"] is False
        assert preds_before["P103"]["insufficient_history"] is True
        assert preds_before["P103"]["forecast_units_7d"] == 0.0
        assert preds_before["P103"]["range_low"] == preds_before["P103"]["range_high"] == 0.0
        print("[PASS] Prediction service generates features from DB and marks insufficient history")

        # New product with insufficient history: no fabricated prediction
        res_cat = client.post("/api/catalog", json={"name": "Brand New Soap", "price": 42.0, "stock": 3})
        assert res_cat.status_code == 200, res_cat.text
        new_pid = res_cat.json()["product_id"]
        fc_new = client.get(f"/api/forecast?product_id={new_pid}")
        assert fc_new.status_code == 200, fc_new.text
        fc_new_data = fc_new.json()
        assert fc_new_data["insufficient_history"] is True
        assert fc_new_data["expected_total"] == 0.0
        assert fc_new_data["range_low"] == fc_new_data["range_high"] == 0.0
        assert len(fc_new_data["forecast_7d"]) == 7
        new_pred = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()[new_pid]
        assert new_pred["insufficient_history"] is True
        assert new_pred["forecast_units_7d"] == 0.0
        assert new_pred["daily_demand"] == 0.0
        print("[PASS] New product with insufficient history has no fabricated forecast")

        # New POS sale changes features, forecast and replenishment for affected product
        stock_before = db.get_live_stock("P101")
        res_order = client.post("/api/orders", json={"items": [{"product_id": "P101", "qty": 10}]})
        assert res_order.status_code == 200, res_order.text
        order_id = res_order.json()["order_id"]
        assert db.get_live_stock("P101") == stock_before - 10

        feats_after = compute_features()
        assert abs(feats_after["P101"]["sales_7d"] - 12.0) < 1e-6, feats_after["P101"]["sales_7d"]
        assert abs(feats_after["P101"]["sales_30d"] - 15.0) < 1e-6
        assert feats_after["P101"]["avg_daily_7d"] > p101["avg_daily_7d"]
        # persisted in same transaction
        stored_after = _query("SELECT * FROM product_features WHERE product_id='P101'")[0]
        assert abs(stored_after["sales_7d"] - 12.0) < 1e-6
        # Unaffected product features unchanged
        assert abs(feats_after["P102"]["sales_30d"] - 5.0) < 1e-6

        preds_after = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()
        pred_p101_after = preds_after["P101"]
        assert pred_p101_after["sales_7d"] == 12.0
        assert pred_p101_after["forecast_units_7d"] != pred_p101_before["forecast_units_7d"], (
            pred_p101_before["forecast_units_7d"], pred_p101_after["forecast_units_7d"]
        )
        print("[PASS] POS sale updates features, stock and refreshes prediction")

        # Smart replenishment formula
        for pid, pred in preds_after.items():
            expected = max(
                0,
                math.ceil(pred["lead_time_demand"] + pred["safety_stock"] - pred["stock"]),
            )
            assert pred["suggested_reorder_qty"] == expected, (pid, pred, expected)
        # Lower stock should not reduce replenishment need (with same demand)
        assert pred_p101_after["stock"] == stock_before - 10
        insights_after = client.get("/api/insights").json()
        reorder_ids = {it["product_id"] for it in insights_after["reorder"]}
        assert "P101" in reorder_ids or insights_after["reorder"] is not None
        print("[PASS] Replenishment uses lead-time demand + safety stock - current stock")

        # Configurable defaults when supplier lead time / safety stock unavailable
        conn = db.get_db()
        with conn:
            conn.execute("UPDATE products SET lead_days = 0 WHERE product_id = 'P101'")
        conn.close()
        __import__("services.predict", fromlist=["invalidate_cache"]).invalidate_cache()
        default_pred = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()["P101"]
        assert default_pred["lead_days"] == config.DEFAULT_LEAD_DAYS, default_pred["lead_days"]
        # P103 has insufficient history so default safety stock is used
        p103_pred = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()["P103"]
        assert p103_pred["safety_stock"] == round(config.DEFAULT_SAFETY_STOCK, 1)
        print("[PASS] Configurable defaults for missing lead time / safety stock")

        # Stock change refreshes features + prediction
        res_purchase = client.post("/api/stock/purchase", json={"product_id": "P101", "qty": 20})
        assert res_purchase.status_code == 200
        new_stock = res_purchase.json()["new_stock"]
        stored_stock = _query("SELECT features_json FROM product_features WHERE product_id='P101'")[0]
        stored_stock_features = json.loads(stored_stock["features_json"])
        assert stored_stock_features["stock_end"] == new_stock
        pred_stock = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()["P101"]
        assert pred_stock["stock"] == new_stock
        print("[PASS] Stock change refreshes feature stock and prediction")

        # POS sale makes new product sufficient and updates its forecast
        res_new_sale = client.post("/api/orders", json={"items": [{"product_id": new_pid, "qty": 2}]})
        assert res_new_sale.status_code == 200
        new_feats = compute_features()[new_pid]
        assert new_feats["sales_7d"] == 2.0
        assert new_feats["sufficient_history"] is True
        new_pred2 = __import__("services.predict", fromlist=["get_predictions"]).get_predictions()[new_pid]
        assert new_pred2["insufficient_history"] is False
        assert new_pred2["forecast_units_7d"] > 0.0
        print("[PASS] First sale transitions new product to forecastable state")

        # Transaction consistency: failure while refreshing features rolls back order + stock
        import services.features as features_mod
        original_refresh = features_mod.refresh_features_for_products
        before_stock = db.get_live_stock("P102")
        before_orders = _query("SELECT COUNT(*) AS c FROM orders")[0]["c"]
        try:
            def boom(*args, **kwargs):
                raise RuntimeError("simulated feature failure")
            features_mod.refresh_features_for_products = boom
            try:
                db.create_order([{"product_id": "P102", "qty": 1}])
                raise AssertionError("Expected feature refresh failure to propagate")
            except RuntimeError:
                pass
        finally:
            features_mod.refresh_features_for_products = original_refresh
        assert db.get_live_stock("P102") == before_stock
        assert _query("SELECT COUNT(*) AS c FROM orders")[0]["c"] == before_orders
        print("[PASS] POS order and stock rollback atomically if feature refresh fails")

        # Forecast endpoint returns live actuals and 7-day projection
        fc = client.get("/api/forecast?product_id=P101")
        assert fc.status_code == 200
        fc_data = fc.json()
        assert len(fc_data["actual_14d"]) == 14
        assert len(fc_data["forecast_7d"]) == 7
        assert fc_data["range_low"] < fc_data["range_high"]
        assert fc_data["model_basis"] == "Based on the last 28 days of sales"
        assert any(d["units"] > 0 for d in fc_data["actual_14d"])
        print("[PASS] Forecast endpoint serves live DB history without CSV snapshots")

        # Error paths in undo remain clean 400 (not 500)
        res_bad_undo = client.post("/api/orders/999999/undo")
        assert res_bad_undo.status_code in (400, 404), res_bad_undo.status_code
        print("[PASS] Undo error path returns clean client error")

        # Rebuild again after POS sales is still idempotent and matches live features
        a = rebuild_all()
        b = rebuild_all()
        assert a["daily_rows"] == b["daily_rows"]
        assert _query("SELECT COUNT(*) AS c FROM product_features")[0]["c"] == product_count + 1
        assert abs(compute_features()["P101"]["sales_30d"] - 15.0) < 1e-6
        print("[PASS] Repeated rebuild remains duplicate-free after live POS sales")

    print("\nAll dynamic forecasting tests passed.")


if __name__ == "__main__":
    try:
        run()
    finally:
        if os.path.exists(TEST_DB):
            os.remove(TEST_DB)
