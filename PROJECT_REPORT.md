# Kirana Insight - Complete Project Report

**Project:** Kirana Insight - Local-First Kirana Store Management, Demand Forecasting & AI Assistant  
**Repository:** `C:\Users\ASTON LEWIS\Projects\myproject\Kirana-Insights`  
**Branch:** `Barcode-scanner-entry` (current working tree)  
**Report Date:** 17 December 2026

---

## 1. Executive Summary

Kirana Insight is a local-first shop management application built for a small kirana (neighbourhood grocery) store. It combines:

1. A point-of-sale (POS) counter for recording customer orders.
2. Live inventory and stock movement tracking.
3. Product, sales, profit and busy-hour analytics.
4. Unmet-demand capture and customer demand intelligence.
5. LightGBM-based dynamic demand forecasting and restock recommendations.
6. Mobile barcode scanning for receiving stock over the local network.
7. A floating **Kirana AI Store Assistant** powered by a local Ollama model with read-only, database-grounded tool calling.

The application runs fully offline on a local machine. The backend is a FastAPI service; the frontend is a responsive single-page dashboard served from `static/`. Data is stored in SQLite (`app.db`) by default, with optional PostgreSQL support through `DATABASE_URL`.

No cloud AI APIs, API keys or external RAG services are required. The assistant uses the locally installed `qwen3.5:4b` model through Ollama, with all model access mediated by the FastAPI backend.

---

## 2. Project Objectives

- Digitise day-to-day kirana operations: sales, stock, reorder and customer requests.
- Use existing store data to power live dashboards and forecasts rather than static demo numbers.
- Predict stockout risk and recommend restock quantities using a pre-trained LightGBM bundle.
- Capture demand that is missed because a product is unavailable or not stocked.
- Group similar customer requests and identify catalogue gaps using local sentence embeddings.
- Provide a conversational store assistant that answers only store-management questions from real database data.
- Work reliably offline, including on a phone connected to the same local Wi-Fi network.
- Keep the codebase lightweight: no duplicate databases, unnecessary agent frameworks or new AI dependencies.

---

## 3. System Architecture

```
+--------------------------------------------------------------+
|                     Browser / Phone                          |
|  Dashboard SPA (static/index.html, app.js, styles.css)       |
|  - Insights, Stock, New Order, Unmet Demand,                 |
|    Demand Intelligence, Product Groups                       |
|  - Global draggable/floating Kirana AI panel                 |
|  - Mobile scanner page (/scan, static/scan.*)                |
+------------------------------+-------------------------------+
                               | HTTP / JSON (same origin)
                               v
+--------------------------------------------------------------+
|                    FastAPI Backend (app.py)                  |
|  REST endpoints under /api/*, static assets, /scan route     |
+----+------------------+------------------+-------------------+
     |                  |                  |
     v                  v                  v
+---------+     +-----------------+   +----------------------+
| db.py   |     | services/       |   | services/            |
| SQLite  |     | predict.py      |   | features.py          |
| or      |     | groups.py       |   | - sales_daily        |
| Postgres|     | unmet.py        |   | - product_features   |
|         |     | demand_          |   | dynamic aggregates   |
|         |     | intelligence.py |   +----------------------+
|         |     | assistant.py    |              |
+---------+     +-----------------+              v
     |                  |                artifacts/models.joblib
     |                  |                (pre-trained LightGBM bundle)
     |                  |
     |                  +--> Ollama local HTTP API
     |                       http://localhost:11434/api/chat
     |                       model: qwen3.5:4b (think=false)
     |
     +--> Local Sentence-BERT model
          all-MiniLM-L6-v2 (cached locally; lexical fallback)
```

### Request and data flow

- **Dashboard actions:** Browser calls `/api/*`; FastAPI validates requests and calls helpers in `db.py` or `services/*`.
- **Stock and orders:** Mutations write both the operational tables and `stock_movements`; stock is re-synced to `products.stock` (bounded at zero). Prediction caches are invalidated after stock/order/catalog changes.
- **Forecasting:** `services/features.py` aggregates live transactions into `sales_daily` and `product_features`; `services/predict.py` builds the feature matrix in the trained model's expected order and produces risk, forecast and replenishment values.
- **Unmet demand / demand intelligence:** Raw customer requests are stored in `unmet_requests`. `services/demand_intelligence.py` groups similar phrasings locally and classifies groups as missing from catalogue, out of stock, or in stock. Manual corrections are persisted in `demand_match_overrides`.
- **AI assistant:** Browser calls only `POST /api/assistant/chat`. The assistant validates scope, selects/executes fixed read-only tools against existing database/forecast functions, calls Ollama, and returns a concise grounded reply.
- **Barcode receiving:** Phone browser uses `/scan`; the entire receiving list is committed atomically to `POST /api/stock/receive`.

---

## 4. Technology Stack

| Layer | Technology |
| --- | --- |
| Backend framework | FastAPI, Uvicorn |
| Data validation | Pydantic models in `app.py` |
| Database | SQLite by default; PostgreSQL optional (`psycopg2-binary`) |
| ML / forecasting | LightGBM, scikit-learn, pandas, numpy, joblib artifacts |
| Demand grouping | Sentence-Transformers `all-MiniLM-L6-v2` + agglomerative clustering; lexical fallback |
| AI assistant | Local Ollama at `http://localhost:11434/api/chat`, model `qwen3.5:4b`, `requests` client, `think: false` |
| Frontend | Plain HTML, CSS, vanilla JavaScript; responsive dashboard; vendored `html5-qrcode` scanner library |
| Offline scanning | Vendored scanner library, local barcode generation/label PDF/HTML |
| Testing | Python test scripts using FastAPI `TestClient` and isolated temporary SQLite databases |

---

## 5. Feature Modules

### 5.1 Dashboard: Insights

The **Insights** tab provides the store's daily operating pulse:

- Today's sales, order count, top-selling item and stock-risk count.
- Stock alerts with severity/risk context, stockout probability and stockout percentage.
- 7-day demand forecast chart with weekday-aware distribution, a 14-day actual sales history baseline and forecast range context.
- Reorder recommendations, including suggested quantity, coverage days, unit cost, total reorder cost and total cash required from the supplier.
- Missed-demand summary linking to unmet-demand views.
- Product selector for per-product forecast charts.

> Note: when the database has no completed orders for today, the insights endpoint uses its existing demo baseline for the headline figures; once real orders exist it reports live order data. The assistant tools, in contrast, always report honest zero/no-sales messages when no orders exist.

### 5.2 Stock Management

The **Stock** tab provides:

- Live stock list with search and section filters.
- Status classification: out of stock, low stock, or OK.
- Stock metrics and discrepancy display for anomalous/negative historical data.
- **Add Stock / Purchase** flow (`POST /api/stock/purchase`).
- **Adjust Stock** flow for damage, expiry, count corrections and other reasons (`POST /api/stock/adjust`).
- Link to the phone barcode receiving page (`/scan`).
- Product stock is always clamped to non-negative values in API responses and sync logic.

### 5.3 New Order (POS Counter)

The **New Order** tab supports counter sales:

- Product search/autocomplete using live products and stock.
- Quick picks: top products by units sold over the last 28 days.
- Shopping cart with quantity controls and running total.
- Customer name and phone capture.
- Order submission (`POST /api/orders`), writing completed orders, order items, SALE stock movements and stock updates.
- Recent sales history and previous-order retrieval.
- **Repeat last order** support.
- **Undo order within 60 seconds** (`POST /api/orders/{order_id}/undo`), reversing stock with CANCEL movements.
- Receipt-style order summary (including print-friendly styling).

### 5.4 Unmet Demand Capture

The **Unmet Demand** tab lets staff record customer requests that could not be fulfilled:

- Log free-text customer requests with quantity (`POST /api/unmet`).
- Ranked/grouped request list split into:
  - `not_in_catalog` (missing from catalogue)
  - `out_of_stock` (catalogued but unavailable)
  - `in_stock` (requested and available)
- Create a new catalogue product directly from a missing request (`POST /api/catalog`) with generated/validated barcode.
- Preserves the existing `/api/unmet` response contract.

### 5.5 Customer Demand Intelligence

The **Demand Intelligence** tab is a deeper, local AI analysis of customer requests:

- Groups similar natural-language requests using Sentence-BERT (`all-MiniLM-L6-v2`) embeddings and cosine similarity/clustering.
- Handles typos, casing, common aliases and quantity/pack-size variants.
- Separates distinct size/pack variants (for example 500ml vs 1L) and distinct brands/types.
- Local model cache is used when available; lexical matching fallback keeps the feature functional offline.
- Classifies groups with statuses including `missing_from_catalog`, `out_of_stock`, and `in_stock`.
- Shows most-requested products, request trend over the configurable window (default 14 days), catalogue opportunities and frequency-based recommendations.
- Supports manual correction: match a group to a catalogue product, mark it as missing, or clear the override; stored in `demand_match_overrides`.
- Print/PDF export via browser print (`window.print()`), with print-specific CSS hiding navigation and other tabs.

### 5.6 Product Groups & Store Analytics

The **Product Groups** tab (`GET /api/groups`) provides:

- Fast-moving, slow-moving and profitable product groups.
- Locked capital analysis for slow inventory.
- Sales/busy-hour heatmap (7 days x 14 hours) showing peak periods, including a human-readable busiest-window tip.
- Existing quick-picks, feedback and feedback-stats endpoints.

### 5.7 Barcode Scanning for Stock Receiving

The barcode workflow is available from the Stock tab and at `/scan`:

- Phone scans EAN-13, EAN-8, UPC-A/E and Code 128/39 barcodes using the vendored scanner library.
- Manual barcode entry always works.
- `GET /api/barcode/{code}` returns a product when found, or 404 with `found: false`.
- The phone builds a receiving list, incrementing quantities when the same item is scanned again.
- **Done - Update Stock** commits the whole list atomically via `POST /api/stock/receive`; each line writes a positive `RECEIVE` stock movement and re-syncs stock. If any line fails validation, nothing changes.
- Unknown barcodes can be turned into new catalogue products, linked to the barcode, and added to the receiving list.
- LAN helper scripts start the server on `0.0.0.0`; HTTPS mode generates a self-signed certificate so phone browsers allow camera access. Local mkcert instructions are also documented.
- Demo barcodes and printable labels are generated by scripts in `scripts/`.

### 5.8 Feedback, Repeat Order and Customer Context

- Post alert usefulness feedback (`POST /api/feedback`) and read aggregates (`GET /api/feedback-stats`).
- Retrieve the last completed order (`GET /api/orders/last`) and repeat-order basket (`GET /api/repeat-order`).
- Recent order history (`GET /api/orders`).

### 5.9 Kirana AI Store Assistant

The assistant is a globally mounted floating chat experience.

#### Frontend experience

- Draggable circular launcher, 54px diameter, fixed initially at `right: 24px; bottom: 24px`.
- Mounted outside the tab views in `static/index.html`, so it remains visible across all pages/tabs.
- Clicking the launcher opens a compact floating chat panel:
  - Desktop: approximately `380px x 600px`.
  - Mobile (`max-width: 640px`): nearly full-screen with suitable margins.
  - Panel is positioned above the launcher and clamped within viewport bounds.
- Header contains **Kirana AI** branding, minimize and close controls.
- Scrollable conversation area, typing/loading state, text input and send button.
- Six clickable predefined prompts:
  1. Sales overview
  2. Low-stock products
  3. Best-selling products
  4. Demand forecast
  5. Restock recommendations
  6. Inventory summary
- Conversation persists across minimize/reopen and tab navigation (in-memory state plus `sessionStorage`).
- Launcher position persists across navigation/reload and is clamped on resize.
- Hidden cleanly during printing.

#### Backend behavior

- Endpoint: `POST /api/assistant/chat`.
  - Request: `{ "message": "...", "history": [{ "role": "...", "content": "..." }] }`.
  - Response: `{ "reply": "...", "tools_used": [...], "refused": false }`.
- Ollama setup:
  - URL: default `http://localhost:11434/api/chat`.
  - Model: default `qwen3.5:4b`.
  - Sends `stream: false` and `think: false`.
  - Ollama auto-loads the model on first request; no manual `ollama run` is needed.
  - The browser never connects to Ollama directly.
- Read-only tool set (fixed function registry; no arbitrary SQL):
  - `get_sales_summary`
  - `get_product_sales`
  - `get_low_stock_products`
  - `get_best_selling_products`
  - `get_demand_forecast`
  - `get_restock_suggestions`
  - `get_inventory_summary`
- Tool calling loop:
  - Supports up to `ASSISTANT_MAX_TOOL_ROUNDS` (default 4) model-requested rounds.
  - Deterministically pre-fetches relevant tools for clear store-data questions so answers are grounded in real data even if the model omits a tool call.
  - Unknown/model-requested SQL-like tools are rejected and reported as unavailable.
  - Tool results are serialized and returned to the model; final replies are concise and formatted for chat.
- Scope protection:
  - Deterministic topic guard rejects clearly unrelated questions and SQL-injection/arbitrary-SQL attempts before Ollama is called.
  - Greetings/help get a deterministic capability/help reply.
  - Short follow-ups are allowed when recent history is already store-related.
  - System prompt reinforces store-only scope and data-grounding rules.
- Failure handling:
  - Ollama connection refused/unreachable, timeout, missing model and invalid responses are mapped to a user-friendly assistant error.
  - The endpoint returns HTTP 503 with a readable detail; the dashboard itself continues working.
  - Empty messages return HTTP 400.
- Language: replies follow the user's language where supported by the local model.

---

## 6. Machine Learning and Forecasting

### 6.1 Pre-trained model bundle

The application reuses `artifacts/models.joblib` as-is. It is never retrained or overwritten at runtime.

- Objective: LightGBM Poisson regression for unit demand forecasting.
- Trained across 30 stores (per `artifacts/metrics.json`).
- Bundle contains feature names, regressor, stockout classifier, quantile/range models and preprocessors.
- Additional artifacts include feature configuration, history snapshots, feature importance and prior prediction files.
- `artifacts/models.joblib` currently loads with a non-fatal scikit-learn `InconsistentVersionWarning` in this environment; this is a pre-existing artifact/version mismatch warning and does not block operation.

### 6.2 Recorded model metrics (from `artifacts/metrics.json`)

| Task | Test metric | Value |
| --- | --- | --- |
| 7-day forecast (LightGBM) | MAE | 2.803 |
| 7-day forecast (LightGBM) | RMSE | 3.610 |
| 7-day forecast (LightGBM) | WAPE | 0.424 |
| Forecast range | Test coverage | 79.2% |
| Stockout classifier (threshold 0.32) | AUC | 0.962 |
| Stockout classifier | Precision | 0.617 |
| Stockout classifier | Recall | 0.741 |
| Stockout classifier | F1 | 0.673 |

Baseline comparisons in the same file show the LightGBM model outperforming last-7-day and last-28-day average baselines on test MAE/WAPE.

### 6.3 Dynamic feature store

Implemented in `services/features.py` and persisted in the database:

- **`sales_daily`**: per-store/product/date aggregates with units sold, revenue, profit, stock end, stockout flag.
- **`product_features`**: latest computed feature vector per product with JSON snapshot and summary columns (`sales_7d`, `sales_14d`, `sales_30d`, averages, trend, history days, sufficient-history flag, timestamp).
- Features are computed from live `orders`, `order_items`, `stock_movements` and `products`, with dense date windows including zero-sale days.
- `rebuild_all()` rebuilds aggregates idempotently inside a transaction; CLI entry point is `rebuild_features.py`.
- Features refresh automatically on order/stock mutations and when predictions are invalidated.
- Products with insufficient sales history suppress fabricated forecasts and return an explanatory reason instead.

### 6.4 Prediction outputs

`services/predict.py` produces per-product:

- `stock`, `forecast_units_7d`, `daily_demand`, `days_left`
- `stockout_prob_3d`, risk level (`urgent`, `soon`, `ok`)
- `suggested_reorder_qty`, `lead_days`, `insufficient_history`, `reason`
- Additional context consumed by insights, stock, forecast and assistant tools.

Replenishment logic uses lead-time demand, service-level safety stock, validated residual quantiles and clamped non-negative stock.

### 6.5 Demand intelligence grouping

- Model: local Sentence-Transformers `all-MiniLM-L6-v2`.
- Similarity: cosine similarity embeddings plus AgglomerativeClustering; fallback lexical matching if embeddings are unavailable.
- Variant-aware splitting guards pack-size, brand, type and label conflicts.
- Results are cached and invalidated when unmet requests, catalogue products or manual overrides change.
- No cloud calls are made; if the model is absent locally and downloads are disabled, lexical fallback is used.

---

## 7. Database Schema

The schema is created automatically on startup for both SQLite and PostgreSQL; lightweight migrations add newer columns/tables.

### Core tables

| Table | Key columns | Purpose |
| --- | --- | --- |
| `products` | `product_id` (PK), `name`, `category`, `shelf_section`, `selling_price`, `cost_price`, `stock`, `lead_days`, `barcode` (nullable, unique index) | Product catalogue and current stock. |
| `orders` | `id` (PK), `created_at`, `status`, `customer_name`, `customer_phone`, `total_amount` | Completed/cancelled sales orders. |
| `order_items` | `id` (PK), `order_id` FK, `product_id` FK, `qty`, `unit_price` | Line items per order. |
| `stock_movements` | `id` (PK), `product_id` FK, `delta`, `reason`, `created_at` | Append-only stock ledger (PURCHASE, SALE, CANCEL, RECEIVE, ADJUST etc.). Source of truth for synced stock. |
| `unmet_requests` | `id` (PK), `raw_text`, `normalized_text`, `qty`, `created_at` | Customer requests that could not be fulfilled. |
| `feedback` | `id` (PK), `alert_id`, `product_id`, `useful`, `created_at` | Alert usefulness feedback. |

### Feature and demand tables

| Table | Key columns | Purpose |
| --- | --- | --- |
| `sales_daily` | `store_id`, `product_id`, `sale_date`, `units_sold`, `revenue`, `profit`, `stock_end`, `stockout_flag` | Dense daily sales aggregates for feature generation (PK: store/product/date). |
| `product_features` | `store_id`, `product_id`, `feature_date`, `features_json`, sales averages/trend, `history_days`, `sufficient_history`, `updated_at` | Latest feature snapshot per product (PK: store/product). |
| `demand_match_overrides` | `id` (PK), `group_key` (unique), `sample_text`, `override_type`, `product_id`, `note`, `created_at` | Manual overrides for demand-group matching (`match`, `missing`, or cleared). |

### Indexes and migrations

- Indexes on stock movements product, order items order/product, orders created/status, unmet normalized text.
- `migrate_barcode_schema()` adds `products.barcode` where missing, creates a unique index, and backfills missing demo barcodes.
- `ensure_feature_tables()` and `ensure_demand_tables()` are invoked from `init_db()`.
- SQLite uses `?` placeholders through a compatibility wrapper; PostgreSQL uses `%s` style internally.

---

## 8. API Reference

### Dashboard, products and forecast

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/insights` | Today's metrics, alerts, reorder list, reorder cost and product dropdown. |
| `GET` | `/api/forecast?product_id=...` | 14 days actual sales plus 7-day weekday-spread forecast and range. |
| `GET` | `/api/products?q=...` | Product list/search with live stock. |
| `GET` | `/api/barcode/{code}` | Barcode lookup (404 with `found: false` if unknown). |
| `GET` | `/api/quickpicks` | Top 12 products by units sold in last 28 days. |
| `GET` | `/api/groups` | Fast/slow/profitable groups, locked capital, busy-hours heatmap. |
| `POST` | `/api/feedback` | Record alert feedback. |
| `GET` | `/api/feedback-stats` | Feedback totals and usefulness percentage. |

### Orders and stock

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/orders` | Recent completed sales history (limit 50). |
| `POST` | `/api/orders` | Create order; writes SALE movements and updates stock. |
| `GET` | `/api/orders/last` | Most recent completed order/customer details. |
| `POST` | `/api/orders/{order_id}/undo` | Undo within 60 seconds; reverses stock with CANCEL movements. |
| `GET` | `/api/repeat-order` | Last order basket for repeat ordering. |
| `GET` | `/api/stock?section=&status=` | Products with stock, days left and risk/status. |
| `POST` | `/api/stock/purchase` | Add stock from purchase/delivery. |
| `POST` | `/api/stock/receive` | Atomically commit scanned receiving list. |
| `POST` | `/api/stock/adjust` | Adjust stock for damage/expiry/correction. |

### Unmet demand, catalogue and assistant

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/unmet` | Log an unmet customer request. |
| `GET` | `/api/unmet` | Ranked unmet groups split into catalogue buckets. |
| `GET` | `/api/demand-intelligence` | Full demand analysis: metrics, groups, trend, opportunities, recommendations. |
| `POST` | `/api/demand/override` | Set/clear manual demand-group match or missing override. |
| `POST` | `/api/catalog` | Create catalogue product (optional barcode; generated when omitted). |
| `POST` | `/api/assistant/chat` | Local Ollama store assistant with read-only tool calling. |

### Static and scan routes

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Dashboard SPA (`static/index.html`). |
| `GET` | `/scan` | Mobile barcode receiving page. |
| `GET` | `/static/*` | Static assets and vendored scanner library. |
| `GET` | `/{full_path:path}` | Serve existing static file or fall back to dashboard SPA. |

---

## 9. Frontend and User Experience

- Single-page dashboard with responsive desktop sidebar and mobile bottom navigation.
- Tabs/views: **Insights**, **Stock**, **New Order** (central action button), **Unmet Demand**, **Demand Intelligence**, **Product Groups**.
- A global AI assistant root lives outside all tab sections so the launcher stays available everywhere.
- Mobile-first adjustments:
  - Responsive grids/cards and touch-friendly controls.
  - Bottom navigation with elevated New Order action.
  - AI panel becomes nearly full-screen with small viewport margins at `max-width: 640px`.
- Print styles:
  - Hide sidebar, header, navigation, toasts, assistant root and elements marked `print:hidden`.
  - Show the Demand Intelligence view when printing so it can be exported to PDF cleanly.
- Toast system supports error/success notices and inline order-undo countdown.
- Offline indicator pills are shown when API requests fail.
- Barcode receiving page has its own styles and script (`scan.html`, `scan.css`, `scan.js`), using the vendored scanner library and manual entry fallback.

---

## 10. Security, Privacy and Reliability

- **Local-only AI:** Ollama runs on `localhost`; frontend code carries no Ollama URL and never contacts port 11434.
- **Scoped assistant:** deterministic topic guard plus system prompt restrict replies to Kirana/store-management topics. Off-topic and SQL-injection-style prompts are politely refused before any model request.
- **No arbitrary SQL:** tools are a fixed registry of read-only functions; unknown tool requests from the model are rejected. The only writes in the app occur through explicit validated REST endpoints (orders, stock, catalog, overrides, feedback, unmet requests).
- **No fabricated assistant data:** sales/best-seller/product tools return explicit no-data messages on an empty store; forecast tools use the existing prediction service and expose insufficient-history flags.
- **Atomic inventory mutations:** receiving sessions and stock/order writes use database transactions; invalid receiving lines abort the whole batch.
- **Stock integrity:** `stock_movements` drives synced stock; stock is clamped non-negative (`>= 0`) to prevent negative availability in UI/API output.
- **Resilient assistant failure:** unreachable Ollama/timeouts return friendly 503 JSON; dashboard features remain usable.
- **Offline capability:** dashboard, database, forecasting, barcode scanner library, demand lexical fallback and local embeddings work without internet; sentence-transformer weights are used from local cache/download according to config.
- **PostgreSQL optional:** switching to a PostgreSQL `DATABASE_URL` does not change API contracts; schema creation handles both engines.
- **CORS:** currently configured permissively (`*`) for demo/LAN convenience.

---

## 11. Configuration and Environment Variables

`config.py` loads an optional `.env` file from the project root. Existing OS environment variables take precedence.

| Variable | Default | Purpose |
| --- | --- | --- |
| `STORE_ID` | `S001` | Store identity used in feature tables/model context. |
| `STORE_NAME` | `Kirana Insight` | Store name in API/dashboard. |
| `KIRANA_DB_PATH` | `<project>/app.db` | SQLite database path (used by tests for isolation). |
| `DATABASE_URL` | empty | PostgreSQL connection string; empty selects SQLite. |
| `POSTGRES_*` | local defaults | PostgreSQL parts fallback (`POSTGRES_DB`, `USER`, `PASSWORD`, `HOST`, `PORT`). |
| `KIRANA_URGENT_PROB_THRESHOLD` | `0.60` | Stockout risk probability threshold for urgent. |
| `KIRANA_SOON_PROB_THRESHOLD` | `0.30` | Stockout risk probability threshold for soon. |
| `KIRANA_DEFAULT_LEAD_DAYS` | `2` | Default supplier lead days. |
| `KIRANA_SAFETY_STOCK_Z` | `1.65` | Service-level safety stock z-factor. |
| `KIRANA_DEFAULT_SAFETY_STOCK` | `5.0` | Fallback safety stock. |
| `KIRANA_MIN_HISTORY_DAYS` | `1` | Minimum history threshold. |
| `KIRANA_DEMAND_MODEL` | `all-MiniLM-L6-v2` | Local Sentence-BERT model name. |
| `KIRANA_DEMAND_MODEL_CACHE_DIR` | empty | Optional local model cache directory. |
| `KIRANA_ALLOW_MODEL_DOWNLOAD` | `1` | Whether model download is allowed. |
| `KIRANA_DEMAND_GROUP_SIM_THRESHOLD` | `0.72` | Similarity threshold for grouping. |
| `KIRANA_DEMAND_MATCH_THRESHOLD` | `0.70` | Similarity threshold for catalogue matching. |
| `KIRANA_DEMAND_TREND_DAYS` | `14` | Demand trend window. |
| `KIRANA_OLLAMA_URL` | `http://localhost:11434/api/chat` | Local Ollama chat endpoint. |
| `KIRANA_OLLAMA_MODEL` | `qwen3.5:4b` | Local Ollama model. |
| `KIRANA_OLLAMA_TIMEOUT` | `120` | Response read timeout in seconds. |
| `KIRANA_OLLAMA_CONNECT_TIMEOUT` | `3` | Connection timeout in seconds. |
| `KIRANA_ASSISTANT_MAX_TOOL_ROUNDS` | `4` | Maximum tool-calling rounds per reply. |
| `KIRANA_ASSISTANT_HISTORY_LIMIT` | `10` | Maximum sanitized history messages passed to the model. |

---

## 12. Project Structure

```
Kirana-Insights/
|-- app.py                         FastAPI app, Pydantic models, JSON API and static/scan routes
|-- db.py                          Schema, seeding, migrations, orders, stock ledger, receiving,
|                                  barcode lookup, overrides, feedback, order history
|-- config.py                      Env loading, DB selection, thresholds, model/assistant settings
|-- requirements.txt               Python dependencies
|-- README.md                      Setup, barcode workflow, assistant and API notes
|-- artifacts/
|   |-- models.joblib              Pre-trained LightGBM/classifier/quantile bundle (reused as-is)
|   |-- feature_config.json        Model feature configuration
|   |-- metrics.json               Recorded training/validation metrics
|   |-- feature_importance.*       Feature importance table/image
|   |-- s001_history.csv           Historical demo snapshot
|   |-- s001_latest_features.csv   Latest demo feature snapshot
|   |-- latest_predictions.csv     Snapshot predictions
|   |-- preprocessor_*.joblib      Preprocessors
|   `-- experiments/               Tuning trials/best params
|-- services/
|   |-- assistant.py               Ollama client, topic guard, read-only tools, grounding/tool loop
|   |-- demand_intelligence.py     Local Sentence-BERT grouping, matching, overrides, trend/recommendations
|   |-- features.py                Dynamic feature store (sales_daily, product_features), dense aggregates
|   |-- predict.py                 Model loading, live feature matrix, risk/forecast/replenishment
|   |-- groups.py                  Fast/slow/profitable analytics, busy-hour heatmap, quick picks
|   `-- unmet.py                   Unmet request grouping/ranking compatibility layer
|-- static/
|   |-- index.html                 Dashboard SPA markup, global AI assistant panel markup
|   |-- app.js                     Dashboard state/API calls, tabs, POS, stock, demand, assistant UI
|   |-- styles.css                 Dashboard/assistant styles, animations, responsive media queries
|   |-- scan.html / scan.js / scan.css   Mobile barcode receiving page
|   |-- barcode_labels.html        Printable demo barcode labels
|   `-- vendor/                    Vendored html5-qrcode library
|-- scripts/
|   |-- generate_test_barcodes.py  Generate valid EAN-13 demo codes/labels
|   |-- run_lan.ps1                LAN HTTP/HTTPS launcher and phone URL display
|   |-- make_self_signed_cert.py   Generate self-signed cert covering PC IP
|   `-- make_certs.ps1             mkcert-based locally trusted cert helper
|-- certs/                         Runtime certificates (created by scripts)
|-- rebuild_features.py            CLI to rebuild dynamic features from existing transactions
|-- train.py / experiments.py / ml_preprocessing.py / main.py   Offline ML/training/reference scripts
|-- migrate_to_postgres.py         PostgreSQL migration helper
|-- tests (root)
|   |-- test_acceptance.py
|   |-- test_ai_assistant.py
|   |-- test_barcode_flow.py
|   |-- test_demand_intelligence.py
|   |-- test_dynamic_forecasting.py
|   `-- test_responsive_bugs.py
|-- PROJECT_REPORT.md              This complete project report
|-- IMPLEMENTATION_REPORT.md       Earlier dynamic-forecasting implementation report
`-- PROJECT_AUDIT.md               Earlier project audit document
```

---

## 13. Setup and Run Instructions

### 13.1 Prerequisites

- Python 3.x with project virtual environment `.venv`.
- Local Ollama installed and running for the AI assistant (optional for non-AI features).
- Node.js optional (only used for `node --check` JS syntax verification).

### 13.2 Install dependencies

```powershell
cd "C:\Users\ASTON LEWIS\Projects\myproject\Kirana-Insights"
python -m pip install -r requirements.txt
```

> `faster-whisper` in `requirements.txt` is only needed for voice entry and is a heavy install. Everything else works without it.

### 13.3 Prepare local Ollama for the assistant

Ensure Ollama is running, then verify the model exists:

```powershell
ollama list
```

Expected model: `qwen3.5:4b`. If it is missing:

```powershell
ollama pull qwen3.5:4b
```

No manual `ollama run` is required; Ollama auto-loads the model on the first chat request. First load may take longer than subsequent replies (timeout default 120s).

### 13.4 Start the application

Using the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --reload
```

Or if the active environment already has dependencies:

```powershell
python -m uvicorn app:app --reload
```

Open **http://localhost:8000**.

If port 8000 is busy:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --reload --port 8001
```

Then open `http://localhost:8001`.

The database (`app.db`) is created/seeded on first startup and the pre-trained models in `artifacts/` load automatically without retraining. Stop the server with `Ctrl + C`.

### 13.5 Rebuild dynamic features (optional)

```powershell
python rebuild_features.py
python rebuild_features.py --as-of 2026-12-17
```

Safe to run repeatedly; rows are rebuilt inside a transaction without duplicates.

### 13.6 Use the AI assistant

1. Open the dashboard.
2. Click the circular **Kirana AI** launcher at the bottom-right.
3. Choose a quick prompt (Sales overview, Low-stock products, Best-selling products, Demand forecast, Restock recommendations, Inventory summary) or type a custom store question.
4. Minimize to keep the conversation; the launcher's dragged position and chat history persist across tabs/reloads via browser storage.

### 13.7 Phone barcode receiving over LAN

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1
```

- Manual barcode entry works on `http://<pc-ip>:8000/scan`.
- For camera scanning, browsers need HTTPS:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1 -Https
```

Open `https://<pc-ip>:8443/scan` on the phone, proceed past the self-signed warning, and allow camera access. Alternatively use mkcert (`scripts/make_certs.ps1`) for a warning-free trusted certificate.

### 13.8 Demo barcodes and labels

```powershell
python scripts/generate_test_barcodes.py
```

Then open `http://localhost:8000/static/barcode_labels.html` to print labels or scan them from another screen.

---

## 14. Testing and Validation

### 14.1 Automated test suites

| Command | Scope |
| --- | --- |
| `python test_ai_assistant.py` | Offline assistant tests with mocked model/connection. |
| `$env:KIRANA_TEST_LIVE_OLLAMA="1"; python test_ai_assistant.py` | Adds live Ollama smoke test against `qwen3.5:4b`. |
| `python test_acceptance.py` | Core acceptance criteria (orders, undo, stock, forecast, models, etc.). |
| `python test_barcode_flow.py` | Barcode generation/lookup, receiving atomicity, catalog/barcode flow. |
| `python test_dynamic_forecasting.py` | Feature store rebuild/idempotency, aggregates, history sufficiency, predictions. |
| `python test_demand_intelligence.py` | Demand grouping, variants, catalogue matching, overrides, buckets, trend, print-ready payloads. |
| `python test_responsive_bugs.py` | Heatmap, non-negative stock, forecast totals and responsive/layout bug fixes. |
| `node --check static/app.js` | JavaScript syntax validation. |
| `python -m py_compile app.py config.py services/assistant.py test_ai_assistant.py` | Python module syntax validation. |

Test suites use isolated temporary SQLite databases via `KIRANA_DB_PATH`, so they do not modify the real `app.db`.

### 14.2 Verified results

All suites above passed in the current implementation run, including:

- **AI assistant offline tests:** verified honest zero/no-sales responses, inventory/low-stock/restock/forecast outputs, exact sales matching against completed orders, unknown tool rejection, off-topic and SQL-injection refusal without calling Ollama, greeting handling, deterministic tool routing for all six prompt workflows plus product-sales custom queries, mocked tool-calling loop, `think: false`/`stream: false` payload, pre-grounded data context, unknown model tool rejection, graceful 503 on Ollama connection failure, and frontend global mount/placement/drag/session wiring.
- **Live Ollama verification:** confirmed real tool usage and grounded replies for low-stock products, sales overview, best-selling products, demand forecast, restock recommendations, inventory summary and product-level sales queries. No fabricated product names appeared in tested replies.
- **Regression suites:** acceptance, barcode flow, dynamic forecasting, demand intelligence and responsive bug tests all passed.
- **Static checks:** JavaScript syntax and Python compilation passed.

Pre-existing non-fatal scikit-learn `InconsistentVersionWarning` messages occur while unpickling `artifacts/models.joblib` due to a sklearn version difference; model loading and tests still succeed.

---

## 15. Files Changed / Added in Current Workstream

### New files

| File | Purpose |
| --- | --- |
| `services/assistant.py` | Local Ollama assistant service, topic guard, read-only store tools, grounding/tool loop, error handling. |
| `services/features.py` | Dynamic feature store and dense sales aggregates. |
| `services/demand_intelligence.py` | Local Sentence-BERT demand grouping, catalogue matching, overrides, trend/recommendations. |
| `test_ai_assistant.py` | Offline and optional live Ollama assistant tests. |
| `test_dynamic_forecasting.py` | Dynamic forecasting and feature store tests. |
| `test_demand_intelligence.py` | Demand intelligence tests. |
| `rebuild_features.py` | CLI to rebuild dynamic features. |
| `PROJECT_REPORT.md` | This complete project report. |

### Modified files (current branch working tree)

| File | Changes |
| --- | --- |
| `app.py` | Added `/api/demand-intelligence`, `/api/demand/override`, `/api/assistant/chat` and request models; integrated dynamic feature/prediction refresh and demand cache invalidation. |
| `config.py` | Added demand intelligence and Ollama assistant configuration/constants. |
| `db.py` | Added SQLite/PostgreSQL compatibility helpers, barcode schema/migration and lookup, atomic receiving, demand override persistence, catalog/barcode support, feature/demand table initialization. |
| `services/predict.py` | Switched to live computed features, bundle-ordered matrix, lead-time/safety-stock replenishment and insufficient-history handling. |
| `services/unmet.py` | Updated grouped unmet request logic compatible with demand intelligence buckets. |
| `requirements.txt` | Added `sentence-transformers` for local demand grouping (existing `requests` used for Ollama). |
| `static/index.html` | Added global floating assistant launcher/panel markup, quick prompts, print hiding, demand-intelligence view and script version updates. |
| `static/app.js` | Added AI assistant UI/state/API/persistence/drag logic; demand intelligence UI and interactions; barcode/stock/POS enhancements from earlier features. |
| `static/styles.css` | Added assistant launcher/panel/chat/mobile/print styles and earlier feature styles. |
| `README.md` | Documented AI assistant, API additions, configuration and tests. |
| `PROJECT_AUDIT.md`, `IMPLEMENTATION_REPORT.md` | Supporting project documentation already present in the working tree. |

> Note: Other branch changes (barcode scanning flow, demand intelligence UI, dynamic forecasting, responsive fixes) are also part of the uncommitted working tree and are included in this report.

---

## 16. Known Notes and Limitations

- **Port/local runtime:** Ollama must be running locally with `qwen3.5:4b` installed for AI replies; otherwise the assistant returns a clear 503 error while the rest of the app works.
- **First model load latency:** the first Ollama request after idle may be noticeably slower while the model loads.
- **Artifact warning:** `InconsistentVersionWarning` from scikit-learn on `artifacts/models.joblib` is non-fatal. Regenerating the artifact with the installed sklearn version would remove it, but the bundle is intentionally reused without overwriting.
- **Insights demo baseline:** headline sales/orders on Insights fall back to demo values when there are no completed orders today; detailed assistant tools and reports use actual database records and honest zero/no-data responses.
- **Embeddings model cache:** `all-MiniLM-L6-v2` is expected to be locally cached for fully offline semantic grouping; lexical fallback is available if unavailable.
- **HTTPS for phone camera:** browser camera APIs require HTTPS on LAN origins; use the provided HTTPS helper/mkcert flow. Manual barcode entry works over HTTP.
- **Uncommitted changes:** the branch working tree contains all current enhancements and new files; commit/push as desired.
- **CORS:** currently open (`*`); fine for local/demo use but should be restricted for wider deployment.

---

## 17. Future Enhancements (Suggested)

- Commit the completed workstream and add CI automation for the test suite.
- Add authentication/role-based access for multi-user store deployments.
- Extend automated UI browser tests (currently validated via static/syntax checks and backend integration tests).
- Add backup/restore and export tools for SQLite/PostgreSQL.
- Add Kannada/Hindi UI labels (the assistant can already respond in the user's language where the model supports it).
- Regenerate model artifacts with the deployed scikit-learn version to eliminate the version warning.

---

*End of Report*
