# Dynamic Demand Forecasting — Implementation Report

## Summary

Implemented a live, database-backed demand-forecasting feature store and wired it into the existing LightGBM prediction service, POS transaction flow, stock updates, dashboard aggregates, and forecast endpoint. The existing LightGBM model bundle (`artifacts/models.joblib`) is reused as-is and is never retrained or overwritten at runtime.

## Files changed

| File | Change |
|---|---|
| `services/features.py` (new) | Dynamic feature engineering from live `orders`, `order_items`, `stock_movements`, and `products`. Creates/uses `sales_daily` and `product_features` tables. Provides `compute_features`, `refresh_features_for_products`, `rebuild_all`, dense daily sales series, insufficient-history handling, and idempotent persistence. |
| `services/predict.py` | Replaced static `s001_latest_features.csv` serving with live computed features. Builds a validated numeric matrix in exact `bundle["features"]` order, uses trained regressor/classifier/quantile models, refreshes on cache invalidation, computes lead-time demand + safety-stock replenishment, and suppresses fabricated forecasts for insufficient-history products. |
| `db.py` | Creates feature tables at init. Refreshes affected products' features in the same transaction as POS sales, undo, stock purchase/adjust/receive, and catalog creation. Invalidates prediction cache after committed mutations. Fixed undo error paths to avoid closing connections inside `with conn:` blocks. |
| `app.py` | `/api/forecast` now reads actual 14-day sales and weekday patterns from live database transactions instead of `s001_history.csv`. Preserves existing response fields and adds `insufficient_history`. |
| `config.py` | Added configurable forecasting/replenishment defaults (`KIRANA_DEFAULT_LEAD_DAYS`, `KIRANA_DEFAULT_SAFETY_STOCK`, `KIRANA_MIN_HISTORY_DAYS`, configurable thresholds/safety factor). |
| `rebuild_features.py` (new) | CLI command to rebuild daily sales aggregates and product features from existing transactions. Safe to run repeatedly without duplicates. |
| `test_dynamic_forecasting.py` (new) | Isolated end-to-end test suite for dynamic features, rebuild idempotency, POS refresh, replenishment formula, insufficient history, transaction rollback, and live forecast. |

## Implementation details

### 1. Dynamic sales features (`services/features.py`)

- Calculates dense daily sales (including zero-sale days) from completed `orders`/`order_items`; cancelled orders are excluded.
- Computes totals/averages for the last 7, 14, and 30 days, zero-sale day counts, stockout-day counts, sales trend, history days, and all 39 model features (`lag_1/7/14`, `roll7_mean`, `roll28_mean`, `roll28_std`, `days_of_cover`, `cover_ratio`, `trend_ratio`, `cv28`, `ewm7`, calendar features, category/product codes, `store_avg`, `product_avg`, etc.).
- Uses current live product stock for `stock_start`, `stock_end`, `stockout_flag`, `low_stock`, `days_of_cover`, and `cover_ratio`.
- Persists dense aggregates in `sales_daily` (PK: store/product/date) and current snapshots in `product_features` (PK: store/product, JSON + key columns).
- Products with no completed sales history (including newly created catalog products) are flagged `sufficient_history = false` / `insufficient_history = true`.

### 2. Live forecasting (`services/predict.py`)

- No longer reads `s001_latest_features.csv` for serving features.
- Features are generated from the database, converted to finite floats, validated, and passed to the saved preprocessor/model in exact bundle feature order.
- Uses existing `reg`, `clf`, and saved quantile `low`/`high` models when available; falls back to stored residual constants only if quantile models are missing.
- Prediction cache still refreshes via invalidation after sales/stock/catalog/undo mutations, and database mutation helpers also invalidate it when called directly.
- New/never-sold products do not receive fabricated fixed forecasts (`7.0`, `0.5`, etc.); they return zero forecast, zero range, and `insufficient_history: true`.

### 3. POS integration (`db.py`)

- `create_order` writes order, items, and SALE movements, syncs stock, recomputes daily sales + features for affected products inside the same DB transaction, commits everything together, and invalidates prediction cache afterward.
- Undo, stock purchase/adjust/receive, and catalog creation also refresh features atomically.
- If feature refresh fails, the entire order/stock mutation rolls back (covered by test).
- Undo error paths now work cleanly instead of raising closed-connection errors.

### 4. Smart replenishment

- Reorder quantity: `MAX(0, CEIL(lead_time_demand + safety_stock - current_stock))`, where `lead_time_demand = daily_demand * lead_days`.
- Safety stock uses `SAFETY_STOCK_Z * roll28_std * sqrt(lead_days)` when history is available.
- Missing/invalid supplier `lead_days` falls back to `DEFAULT_LEAD_DAYS`; unavailable historical safety stock (e.g., insufficient history) falls back to configurable `DEFAULT_SAFETY_STOCK`.
- Results are included in existing prediction objects and therefore in `/api/insights` alerts/reorder list without breaking response shape.

### 5. Historical rebuild

```bash
python rebuild_features.py
# optional fixed reference date
python rebuild_features.py --as-of 2026-12-17
```

Uses delete+insert within a single transaction for the store, so repeated runs produce no duplicates.

## Commands to run

```bash
# Optional one-time rebuild from existing database transactions
python rebuild_features.py

# Start app
python -m uvicorn app:app --reload

# Tests
python test_dynamic_forecasting.py
python test_acceptance.py
python test_barcode_flow.py
python test_responsive_bugs.py
```

## Test results

All tests passed:

- `test_dynamic_forecasting.py`: historical rebuild/idempotency, 7/14/30-day features, zero-sale days, cancelled-order exclusion, stored aggregate/JSON snapshots, live model serving, insufficient-history new product handling, POS sale feature/forecast/replenishment refresh, configurable defaults, stock-change refresh, new product first-sale transition, atomic rollback on feature failure, live forecast endpoint, undo error path, repeated rebuild after POS sales.
- `test_acceptance.py`: all 9 acceptance tests passed.
- `test_barcode_flow.py`: all barcode receiving flow tests passed.
- `test_responsive_bugs.py`: all layout/regression tests passed.
- CLI verify: `python rebuild_features.py` run twice on a fresh temp DB returned identical row counts with no duplicates.

## Remaining limitations

- Feature serving recomputes from transactions on cache misses (and POS refresh recomputes affected products); suitable for this store-scale SQLite/PostgreSQL PoC, not optimized for very large multi-year order volumes.
- Insufficient-history products return zero forecasts rather than a cold-start prior; replenishment still uses the configurable default safety stock.
- Model artifacts remain the pre-trained bundle; no retraining pipeline was added (per constraints), and existing scikit-learn version warning persists.
- Heavy static-history features elsewhere (`/api/groups`, `/api/quickpicks`) remain on `s001_history.csv` since they are outside the forecasting/POS scope requested.
- `safety_stock` fallback uses a configurable absolute unit default (`KIRANA_DEFAULT_SAFETY_STOCK`); there is no per-supplier safety-stock field in the existing schema.
