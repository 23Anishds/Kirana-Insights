# Kirana Insights — Repository Audit

**Audit date:** 2026-12-17  
**Repository:** `C:\Users\ASTON LEWIS\Projects\myproject\Kirana-Insights`  
**Branch audited:** `Barcode-scanner-entry` (ahead of `main` by 4 commits)  
**Method:** Full static review of every tracked source/config/test/script file, read-only inspection of `app.db`, and read-only inspection of the ML artifacts (`metrics.json`, CSVs, `models.joblib`). No application server was started and no mutating test was run.

> **Change policy:** No existing file was modified. The only file created is this `PROJECT_AUDIT.md`.

---

## 0. Executive Summary

Kirana Insights is a **FastAPI + SQLite/PostgreSQL + vanilla JS + LightGBM** shop-management demo/PoC for a small kirana store. It implements a counter POS, stock ledger, OCR-free barcode receiving via a phone browser, unmet-demand logging, and pre-trained demand/stock-out forecasts.

The codebase is compact and readable, and the core barcode receiving flow is thoughtfully implemented (atomic batch receive, UPC/EAN normalization, isolated barcode tests, LAN/HTTPS helper scripts). However, the system is **not production-ready**. The highest-impact issues are:

1. **Security:** no authentication/authorization, fully permissive CORS, stored XSS through unescaped user-controlled strings rendered with `innerHTML`, a catch-all file route without path confinement, and credentials printed by the migration utility.
2. **Data integrity:** `undo_order()` closes the DB connection before returning on all error paths inside a `with conn:` block, turning expected failures into 500 errors; oversell clamping creates hidden ledger debt and makes the documented "negative stock discrepancy" workflow unreachable; the SQLite→PostgreSQL migration seeds target rows first and then inserts source ledger rows on top, corrupting stock movements/stock and skipping barcode copies for seeded products.
3. **Analytics correctness / product truthfulness:** `/api/insights` returns **hard-coded demo sales (₹12,400 / 86 bills)** whenever there are no orders today; busy-hours heatmaps are synthesized from hard-coded hour weights; the ML forecast is driven by a **static snapshot dated 2026-10-05** (today is 2026-12-17) and never learns from POS orders; newly created products get fabricated heuristic predictions; the trained classifier threshold (0.32) and saved quantile models (`low`, `high`) are ignored by the serving layer.
4. **Workflow bugs:** the "Repeat Items" action inserts `selling_price` instead of `unit_price`, producing `NaN` cart totals; duplicate HTML IDs break repeat-order listeners; the "Missed Demand" card on Insights is not loaded on initial load; the forecast chart ignores `actual_14d`; reorder quantity edits leave stale costs/coverage.
5. **Reproducibility / ops:** training data (`kirana_dataset.csv`, `kirana_features.csv`) is absent and gitignored, so models cannot be retrained from the repo; requirements are unpinned (and missing `cryptography`/`httpx`); cached model artifacts were pickled with scikit-learn 1.9.1 while the current environment has 1.8.0 (observed `InconsistentVersionWarning`); frontend depends on Tailwind CDN and Google Fonts, breaking the "local-first/offline LAN" promise.

A phased roadmap is in [Section 12](#12-prioritized-development-roadmap).

---

## 1. Repository Snapshot

### 1.1 Tracked project files

| Area | Files | Notes |
|---|---|---|
| Backend | `app.py` (516 lines), `db.py` (1015 lines), `config.py` (63 lines) | FastAPI routes, data access, config |
| Services | `services/predict.py`, `services/unmet.py`, `services/groups.py` | ML serving, fuzzy unmet grouping, analytics |
| ML pipeline | `main.py`, `ml_preprocessing.py`, `train.py`, `experiments.py` | Offline data prep/tuning/training/eval |
| Database migration | `migrate_to_postgres.py` | SQLite → PostgreSQL copy utility |
| Frontend | `static/index.html` (898 lines), `static/app.js` (1903 lines), `static/styles.css`, `static/scan.html`, `static/scan.js`, `static/scan.css` | Dashboard SPA + phone scanner page |
| Vendored lib | `static/vendor/html5-qrcode.min.js` (v2.3.8), `static/vendor/README.md` | Offline scanner library |
| Scripts | `scripts/run_lan.ps1`, `scripts/make_certs.ps1`, `scripts/make_self_signed_cert.py`, `scripts/generate_test_barcodes.py` | LAN/HTTPS/barcode label helpers |
| Tests | `test_acceptance.py`, `test_barcode_flow.py`, `test_responsive_bugs.py` | Runnable assert scripts, not pytest suites |
| Artifacts | `artifacts/models.joblib`, `s001_latest_features.csv`, `s001_history.csv`, `latest_predictions.csv`, `metrics.json`, `feature_config.json`, `feature_importance.*`, `per_product_error.csv`, `preprocessor_*.joblib`, `artifacts/experiments/*` | Pre-trained models and snapshots |
| Docs/spec | `README.md`, `PRD.pdf` (12 pages), `requirements.txt`, `.gitignore` | PRD text extraction was blank (image/vector PDF); not used by runtime/tests |
| Ignored/runtime local only | `app.db` (21 products), `certs/cert.pem`, `certs/key.pem`, `static/barcode_labels.html`, `__pycache__/` | Not tracked in git |

### 1.2 Git history (branch `Barcode-scanner-entry`)

- `235138b` Initial commit — full dashboard, ML pipeline/artifacts, tests, PRD.
- `67cd0fd` Barcode schema, lookup, atomic receive API; stops tracking `app.db`.
- `d258db8` Phone `/scan` page + vendored html5-qrcode.
- `868e394` Barcode integration tests, label generator, LAN helpers, README updates.
- `cac7109` HTTPS mode for phone camera access (`run_lan.ps1 -Https`, self-signed cert helper).

### 1.3 Current local runtime data (`app.db`, untracked)

- Tables: `products`, `orders`, `order_items`, `stock_movements`, `unmet_requests`, `feedback`, `sqlite_sequence`.
- Row counts: **21 products**, 4 orders, 13 order items, 38 stock movements, 3 unmet requests, 0 feedback.
- Products `P101–P118` are seeded; `P119–P121` were added locally (Oats, Nutri choice, Rin soap). The last 3 are **not present** in the model feature/history snapshots.
- SQLite has only the auto-indexes + partial unique index `idx_products_barcode`; the performance indexes defined in `init_postgres()` are **not created for SQLite**.

### 1.4 Artifact snapshot facts

- `s001_latest_features.csv`: 18 products, `store_id=S001`, date **2026-10-05**.
- `s001_history.csv`: 18 products, 17,550 rows, date range **2024-01-15 → 2026-10-05**, columns: `product_id, category, date, units_sold, profit, stock_end, day_of_week, margin_pct, store_peak_hour_28d`.
- `metrics.json`: LightGBM test MAE 2.803 vs 28-day baseline 3.164 / 7-day baseline 3.994; WAPE 0.424; range coverage 0.792; stock-out classifier AUC 0.962, precision 0.617, recall 0.741, F1 0.673 at threshold **0.32**.
- `models.joblib` bundle keys: `reg`, `low`, `high`, `clf`, `pre`, `features` (39), `threshold` (0.32). Loading produced a scikit-learn **InconsistentVersionWarning** (artifact built with 1.9.1, environment 1.8.0).
- `artifacts/experiments/best_params.json` is `{}` (tuning did not beat defaults in the saved run).
- Feature importance is dominated by `product_avg` (0.605) and `store_avg` (0.288); individual lag/recent-sale features contribute very little.

---

## 2. Architecture

### 2.1 High-level component map

```
Browser / Phone
  ├── static/index.html + app.js (dashboard SPA)
  │       ├── Insights / Forecast / Reorder / Feedback
  │       ├── Stock / Adjust / Purchase / Scan link
  │       ├── Record Sale (POS) / receipts / undo
  │       ├── Unmet Demand
  │       └── Product Groups / Busy Hours
  └── static/scan.html + scan.js + vendor/html5-qrcode
          └── Lookup + Receive list + atomic /api/stock/receive
                         │
                         ▼
FastAPI app.py ── CORS(*) ── StaticFiles(/static) + /scan + catch-all
   │
   ├── services/predict.py ── joblib model bundle + static latest-features CSV
   │                           └── live stock overlay from db.py
   ├── services/unmet.py ──── unmet_requests + products + live stock (fuzzy group)
   ├── services/groups.py ─── static s001_history.csv + products/live stock
   └── db.py ──────────────── SQLite (app.db) or PostgreSQL via wrapper
                               ├── products / stock_movements / orders / order_items
                               ├── unmet_requests / feedback
                               └── barcode migration/backfill on startup

Offline ML pipeline (not wired to runtime data updates)
  kirana_dataset.csv (missing/ignored)
     └── main.py feature engineering → kirana_features.csv (missing/ignored)
           └── ml_preprocessing.py → train.py / experiments.py
                 └── artifacts/*.joblib, *.csv, metrics.json
```

### 2.2 Startup sequence

1. `app.py` imports config, DB helpers, services.
2. FastAPI deprecation-era `@app.on_event("startup")` calls `init_db()` then `get_predictions()` to warm the in-memory prediction cache (`app.py:47-51`).
3. `init_db()` selects backend from `config.DB_ENGINE`, runs `init_sqlite()` or `init_postgres()`, then always runs `migrate_barcode_schema()` (`db.py:509-515`).
4. If required artifacts (`models.joblib`, `s001_latest_features.csv`) are missing/corrupt, startup fails; there is no graceful degraded mode.

### 2.3 Request/data flow specifics

- **Live stock overlay:** `predict.py` copies the static feature row per product, overwrites `stock_start`, `stock_end`, `days_of_cover`, `cover_ratio`, `low_stock`, `stockout_flag` from live DB stock, transforms with the saved tree preprocessor, then runs reg/clf models (`services/predict.py:50-75`).
- **Cache:** module-global `_PREDICTIONS_CACHE`; invalidated on order/undo/stock/catalog mutations (`app.py`). No TTL, no cross-worker invalidation, no invalidation for external DB edits.
- **Analytics split:** POS orders write only to `orders`, `order_items`, `stock_movements`. Forecast features, `s001_history.csv`, quickpicks, product groups, and busy hours are **never updated from POS orders**; they remain frozen around the Oct 2026 snapshot.
- **Static fallbacks:** if a product is not in the base features, `predict.py:144-167` fabricates defaults (`forecast_units_7d=7.0`, `daily_demand=1.0`, `stockout_prob_3d=0.5/0.1`, `suggested_reorder_qty=10-stock`, range 4–11).

### 2.4 Deployment/run story

- Local: `python -m uvicorn app:app --reload` (README).
- LAN phone access: `scripts/run_lan.ps1` discovers LAN IP on default-route interface, runs Uvicorn on `0.0.0.0`; `-Https` generates self-signed cert via `cryptography` (`scripts/make_self_signed_cert.py`) and runs on `https://<ip>:8443`.
- Optional PostgreSQL: set `DATABASE_URL` or `POSTGRES_*`; one-shot `migrate_to_postgres.py`.
- No Dockerfile, CI, process manager, reverse proxy, auth layer, or structured logging/monitoring.

---

## 3. Feature Analysis

| Feature | Status | Evidence / behavior | Gaps / issues |
|---|---|---|---|
| Dashboard Insights (KPIs, alerts, reorder) | ✅ Core / ⚠️ misleading | `GET /api/insights`, `loadInsights`, `renderAlerts`, `renderReorderList` | Hard-coded demo sales fallback; missing-demand card not loaded initially; stale static model; no auth |
| 7-day demand forecast + chart | ⚠️ Partial | `GET /api/forecast`, `renderForecastChart` | Uses static snapshot/history; `actual_14d` fetched but not plotted; range uses hard-coded residuals instead of saved quantile models; new products use fabricated values |
| Stock-out alerts & reorder list | ⚠️ Partial | `risk`, `suggested_reorder_qty`, WhatsApp/CSV export | Threshold mismatch (0.32 trained vs 0.60/0.30 config); reorder edits don't recalc cost/coverage; CSV escaping weak |
| Counter POS / Record Sale | ✅ Core / ⚠️ bugs | `POST /api/orders`, cart, customer fields, receipt, WhatsApp bill, undo, history | UI requires name+phone although backend says optional; Repeat Items bug (`selling_price` → NaN); duplicate IDs; unknown product IDs silently skipped/empty orders allowed; no payment method/tax; no offline persistence |
| Stock management | ✅ Core / ⚠️ bugs | `GET /api/stock`, adjust/purchase modals, ledger sync | Negative-stock banner dead due to clamping; UI hides oversell; section counts ignore section; adjust modal only relative delta; unknown product → 500; no soft delete/expiry/supplier |
| Barcode receiving (phone `/scan`) | ✅ Strong demo | `lookupBarcode`, `createUnknownProduct`, `commitReceiving`, atomic `receive_stock`; barcode migration/backfill; tests | No auth on LAN; manual inputmode numeric; no offline queue; camera requires HTTPS/self-signed cert; race/double-decode latency; scanner only creates product with default category/price flow |
| Unmet demand logging & grouping | ⚠️ Partial | `POST/GET /api/unmet`, fuzzy grouping, add-to-catalog modal | In-stock matches still classified as "Out of Stock"; grouping raw text misses variants; newest request becomes canonical; adding catalog doesn't resolve requests; `qty`/text unvalidated; O(n²) grouping |
| Product groups / profitability / busy hours | ⚠️ Partial / synthetic | `GET /api/groups`, fast/slow/profitable tabs, heatmap | Uses static 90-day history only; new products excluded; busy-hours heatmap synthetic (hard-coded hour weights); Most Profitable tab doesn't show profit; capital locked only over top-6 slow movers |
| Feedback loop | ⚠️ Minimal | `POST /api/feedback`, stats badge | Feedback stored but never influences alerts/model; duplicate submissions allowed |
| Quick picks | ⚠️ Inconsistent | `/api/quickpicks` exists (static top 12) | Endpoint unused; frontend fetches `/api/stock` and shows **all** products as "Quick-Picks" |
| Repeat last order | ⚠️ Buggy | `/api/repeat-order` and `/api/orders/last` | Duplicate `btn-repeat-last-order`; one path hardcodes stock 99; other path uses wrong field name and misses `stock` |
| PostgreSQL support | ⚠️ Partial | Wrapper translates `?`→`%s`, auto `RETURNING id`, init/schema/indexes | No pooling; wrapper is fragile; migration corrupts seed/ledger; tests/migration edge cases |
| Voice entry | ❌ Not implemented | Only mentioned in `README.md:25-26` and `requirements.txt:8` (`faster-whisper`) | No voice/speech code, endpoint, or UI anywhere |
| Auth / multi-user / roles | ❌ Missing | None in backend/frontend; Postgres docstring claims multi-user | LAN/Postgres deployment is open to anyone on the network |
| Offline/local-first | ❌ Not truly offline | Dashboard depends on Tailwind CDN + Google Fonts/Material Symbols | No service worker/offline queue; styling/icons break without internet |
| Packaging/ops/CI | ❌ Missing | No Dockerfile, CI, logging, health check, lint/format config | Unpinned dependencies; reproducibility gaps |

---

## 4. Database & Data Layer Analysis

### 4.1 Schema (SQLite and PostgreSQL definitions)

| Table | Columns | Notes |
|---|---|---|
| `products` | `product_id` PK, `name`, `category`, `shelf_section`, `selling_price`, `cost_price`, `stock`, `lead_days`, `barcode` | SQLite `TEXT/REAL`, Postgres `VARCHAR/DOUBLE PRECISION`; barcode nullable with partial unique index (`WHERE barcode IS NOT NULL`) added by migration; SQLite has no check constraints on price/stock |
| `orders` | `id` PK autoincrement/serial, `created_at`, `status`, `customer_name`, `customer_phone`, `total_amount` | Default status `COMPLETED`; undo changes to `CANCELLED`; no payment/tax/notes/updated_at |
| `order_items` | `id`, `order_id` FK→orders, `product_id` FK→products, `qty`, `unit_price` | SQLite FK lacks `ON DELETE CASCADE`; Postgres has `ON DELETE CASCADE`; no cost snapshot; duplicate product lines allowed |
| `stock_movements` | `id`, `product_id` FK→products, `delta` (signed), `reason`, `created_at` | Source of truth for stock via `SUM(delta)`; reasons: `PURCHASE`, `SALE`, `CANCEL`, `ADJUSTMENT: ...`, `INITIAL`, `RECEIVE[: note]`; no actor/source/note column |
| `unmet_requests` | `id`, `raw_text`, `normalized_text`, `qty`, `created_at` | No link to product/status/resolution |
| `feedback` | `id`, `alert_id`, `product_id`, `useful`, `created_at` | `useful` integer unconstrained; no uniqueness/toggle |

### 4.2 Stock ledger behavior (critical design issue)

- `sync_product_stock(conn, product_id)` computes `SUM(delta)` from `stock_movements`, clamps to `max(0, total)`, and writes `products.stock` (`db.py:518-526`).
- `products.stock` is therefore **derived and clamped**, but the ledger itself is **not clamped**. Example: stock 2, sell 7 → ledger total `-5`, `products.stock=0`; then receive 5 → ledger total `0`, `products.stock=0`. The received 5 units are silently consumed by the prior oversell.
- The UI expects a negative-stock discrepancy (`app.js:616-626`, `app.js:692/778` clamps display), but `GET /api/stock` clamps `live_stock = max(0, int(p.get("stock", 0)))` (`app.py:334`), and `products.stock` itself is non-negative after sync. The "Negative Stock Discrepancy Banner" is effectively dead code, and the acceptance test allows `"out", "low", "negative"` even though `"negative"` is never returned.
- `create_order()` does not lock stock or atomically decrement; multiple connections can read the same `stock`, compute warnings, and append negative movements concurrently (race on SQLite/Postgres).
- `undo_order()` adds `CANCEL` movements for all items regardless of current stock; a concurrent double-undo can double-credit because status check and update are not atomic (`db.py:718-761`).

### 4.3 SQLite vs PostgreSQL implementation

- **SQLite:** `init_sqlite()` creates tables and legacy `ALTER TABLE` checks for `orders` columns (`db.py:348-454`). It does **not** create any of the non-auto indexes (`stock_movements.product_id`, `order_items.order_id/product_id`, `orders.created_at/status`, `unmet_requests.normalized_text`). No WAL mode, no busy timeout tuning, no connection pooling, new connection per call (`db.py:234-245`).
- **PostgreSQL:** `init_postgres()` creates tables + indexes (`db.py:248-345`). `PostgresCursorWrapper` (`db.py:148-199`) rewrites `?` to `%s`, `DATE('now')` to `CURRENT_DATE`, and appends `RETURNING id` for inserts into `orders`, `order_items`, `stock_movements`, `unmet_requests`, `feedback` to emulate `lastrowid`. Risks: fragile string matching on SQL, global `?` replacement can corrupt literals containing `?`, no pooling, new raw `psycopg2.connect()` per request.
- **Schema migrations:** Only ad-hoc `migrate_barcode_schema()` on startup (add column + partial unique index + backfill deterministic demo EAN-13s, `db.py:457-506`). No migration/version table, no rollback, no schema tests, and no equivalent add-column handling in `init_postgres()` for older deployments.
- **Barcode helpers:** `normalise_barcode` trims/spaces and maps 12-digit UPC-A to 13-digit EAN-13; `barcode_lookup_candidates` handles digit-stripped variants; `default_barcode_for` derives a valid demo EAN-13 from trailing digits (`db.py:48-94`). Good design, though no GS1 check-digit validation on user-supplied barcodes and `normalise_barcode` uppercases arbitrary non-numeric strings (accepts any string as a barcode).
- **Catalog creation ID generation:** `SELECT MAX(CAST(SUBSTR(product_id,2) AS INTEGER)) ... WHERE product_id LIKE 'P%'` with `or 118` fallback; race-prone under concurrency (PK collision → 500) and assumes `P<digits>` IDs. New products hardcode `cost_price = round(price * 0.85, 2)` and `lead_days=2`, with no way to specify true cost/lead time (`db.py:828-846`).
- **Connection handling:** several functions use `with conn:` then `conn.close()` but lack `try/finally` (`create_order`, `add_stock_purchase`, `adjust_stock`, `undo_order`), leaking connections on exceptions.

### 4.4 Confirmed critical DB bug: failure paths in `undo_order`

`undo_order()` closes the connection **inside** the `with conn:` block on all three early-return error branches (`db.py:725-727`, `729-731`, `745-747`). Python then calls `sqlite3.Connection.__exit__` → `commit()` on a closed connection, raising `sqlite3.ProgrammingError: Cannot operate on a closed database` (verified in an isolated in-memory check). Consequently:

- Undo for missing order, already-cancelled order, or expired window returns **HTTP 500**, not the intended `{"success": false, "error": ...}` / HTTP 400 response.
- Same pattern is unsafe for `PostgresConnectionWrapper` (`close()` then `__exit__` commits closed psycopg2 connection).

### 4.5 SQLite → PostgreSQL migration (`migrate_to_postgres.py`) corruption risk

Sequence in `migrate_to_postgres.py:81-116`:

1. Calls `init_postgres(wrapper)` on the target. If the target DB is empty, `init_postgres()` **seeds the 18 initial products AND inserts initial `PURCHASE` stock movements** (`db.py:329-342`).
2. Migrates source tables in order with `INSERT INTO table (...) VALUES (...) ON CONFLICT DO NOTHING`.
3. For `products`, every source product conflicts on `product_id` with the seeded target rows → `DO NOTHING` keeps the **seed** names/prices/stock/barcodes instead of the source values.
4. For `stock_movements`, source rows are inserted **in addition to** the seeded `PURCHASE` movements (the `id` serials differ, so no conflict) → ledger doubles initial stock; `products.stock` still reflects seed values and no `sync_product_stock` is run.
5. Report still labels counts as `Success`; the utility later prints `set DATABASE_URL=<full target_url>` including the database password (`migrate_to_postgres.py:149`), despite masking it earlier (`56-63`).
6. Migration is not wrapped in one transaction; `ON CONFLICT DO NOTHING` silently hides conflicts; sequence sync sets empty tables to 1; `init_postgres` indexes are created but barcode table migration/unique index is not run by this utility.

---

## 5. API Analysis

All routes are in `app.py`. There is no authentication, authorization, rate limiting, request size limit, or API versioning.

| Endpoint | Method | Purpose | Validation/Issues |
|---|---|---|---|
| `/api/insights` | GET | KPIs, alerts, reorder, dropdown | Hard-coded fallback sales/orders/top item (`app.py:140-143`); `last_updated` local time; static predictions; cost exposed to client in reorder |
| `/api/forecast?product_id=` | GET | 14d actual + 7d forecast + range | Reads 833KB history CSV per request; ignores saved quantile models; mixes current weekday with static 2026-10-05 history; `actual_14d` unused by UI; `model_basis` hard-coded |
| `/api/products?q=` | GET | Search/autocomplete | Returns full product rows including `cost_price`; no pagination/limit; LIKE wildcard `%` in user input not escaped |
| `/api/barcode/{code}` | GET | Barcode lookup | Good normalization/variant candidates; unknown returns 404 `{found:false}`; no auth/rate limit |
| `/api/quickpicks` | GET | Top 12 static-history sellers | **Unused by frontend**; excludes new products; reads static CSV |
| `/api/orders` | GET | Recent completed orders + items | Limit fixed 50; returns customer PII to anyone; no pagination |
| `/api/orders` | POST | Create order, SALE movements | `items` can be empty; unknown product IDs silently skipped; unknown-only/empty creates empty order; duplicate product IDs allowed; no concurrency lock; UI's name/phone requirement not enforced in API; no payment/tax fields; Pydantic `qty>0` only |
| `/api/orders/last` | GET | Last completed order | Returns PII; fine shape |
| `/api/orders/{id}/undo` | POST | Undo within 60s | Error paths crash with 500 due to closed connection; race allows double undo; not found returns 400 (not 404) |
| `/api/stock` | GET | Products with stock/risk/counts | Clamps negative stock to 0; `counts` computed over all products ignoring `section` filter; returns `reason`; status logic mixes model risk and `lead_days*2`; section query is case-sensitive while `"all"` comparison is lowercased |
| `/api/stock/purchase` | POST | Add delivery stock | Pydantic `qty>0`; unknown product → FK error 500; no try/except; no note/expiry |
| `/api/stock/receive` | POST | Atomic batch receiving | Best-validated mutation: rejects empty/non-positive/unknown and rolls back whole batch; reason `RECEIVE[: note]`; note truncated 200 chars; good tests |
| `/api/stock/adjust` | POST | Damage/expired/count correction | `delta` unbounded (zero allowed), reason unvalidated/empty allowed, unknown product → 500; positive deltas allowed; clamped at zero hides oversell |
| `/api/unmet` | POST | Log unmet customer request | `text` can be blank, `qty` can be 0/negative/huge; no length limits; no product link |
| `/api/unmet` | GET | Fuzzy grouped unmet demand | In-stock matches always placed in `out_of_stock`; O(n²) grouping; all requests returned every call; no pagination |
| `/api/catalog` | POST | Create product (optional barcode) | `name` can be empty/whitespace; `stock` can be negative; `price>0` only; arbitrary barcode string accepted; duplicate barcode race → 500; hard-coded 15% cost margin; returns no barcode |
| `/api/groups` | GET | Fast/slow/profitable + synthetic heatmap | Reads static CSV each request; synthetic hour weights; new products excluded; Most Profitable UI doesn't show profit |
| `/api/feedback` | POST | Record alert feedback | `useful` any int (not bool/0-1); no dedupe/toggle; no validation that alert/product exist |
| `/api/feedback-stats` | GET | Feedback usefulness stats | Uses SQL `SUM(CASE...)`; works on SQLite/Postgres wrapper; fine |
| `/api/repeat-order` | GET | Last saved basket | Returns last completed order; UI first repeat button uses it and hardcodes stock 99 |
| `/static/*` | GET | Static files | Starlette StaticFiles; fine |
| `/scan` | GET | Phone receiving page | Serves `scan.html` or falls back to `index.html` |
| `/` | GET | Dashboard | Serves `index.html` |
| `/{full_path:path}` | GET | SPA fallback / direct file serving | `os.path.join(STATIC_DIR, full_path)` with `os.path.isfile` has **no path confinement check** (traversal risk; needs verification on encoded `..`); also swallows unknown `GET /api/...` routes and returns `index.html` with HTTP 200 instead of JSON 404 |

### 5.1 API security posture

- **CORS:** `allow_origins=["*"]`, `allow_credentials=True`, all methods/headers (`app.py:38-44`). Any web origin can call mutation endpoints from a user's browser on the LAN; wildcard + credentials is also invalid per CORS spec.
- **No auth:** POS, stock adjustment, catalog creation, receiving, undo, customer PII, cost prices are all readable/writable by any LAN client. The README itself advertises `0.0.0.0` LAN binding.
- **XSS:** extensive `innerHTML` construction with unescaped product names, unmet text, customer names/phones, notes; inline `onclick` handlers interpolate user text (`app.js` lines noted in Bug Register). Stored XSS can execute in any dashboard user's browser (e.g., product named `<img src=x onerror=...>`).
- **Credential leakage:** PostgreSQL URL printed unmasked at the end of migration.
- **Error leakage:** FastAPI default 500 responses may leak stack traces if debug/reload used; unhandled DB exceptions common.

---

## 6. AI/ML & Analytics Analysis

### 6.1 Offline pipeline

1. `main.py` expects `kirana_dataset.csv` (gitignored and absent), loads up to 30 stores, fills missing values, engineers 39 features, writes `kirana_features.csv` (gitignored), runs preprocessing, tuning, and training.
2. `ml_preprocessing.py` reads `kirana_features.csv`, builds time-ordered `train/val/test` datasets, validates no target leakage/NaN/inf/time ordering, fits tree (TailClip) and linear (scale + one-hot) preprocessors on train only.
3. `train.py` trains LightGBM Poisson regressor for `target_units_next_7d` and binary classifier for `target_stockout_next_3d`, plus quantile `low`/`high` models; computes metrics, per-product errors, feature importance; refits on train+val and saves `models.joblib`, `metrics.json`, etc. Fallback to scikit-learn HistGradientBoosting if LightGBM missing.
4. `experiments.py` implements ablation, objective comparison, random tuning appending to `tuning_trials.csv`, model comparison (Ridge, RF, optional XGBoost), error analysis.

Reported metrics are reasonable and validation/test are time-ordered (good practice): model beats baselines (test MAE 2.803 vs 3.164 baseline; WAPE 0.424), range coverage near 80%, classifier strong AUC/F1, beat baseline on all 18 products in `per_product_error.csv`. Caveats:

- **Data/reproducibility:** raw and feature CSVs are absent and gitignored; artifacts are checked in but pipeline cannot be rerun from repo. `ml_preprocessing.py`/`main.py` use **relative paths** (`kirana_features.csv`, `artifacts/`) while runtime `config.py` uses `BASE_DIR`; scripts break if run from another working directory. `cryptography`/`xgboost` optional dependencies not documented in requirements except missing.
- **No feature pipeline in service:** serving assumes a fixed precomputed `s001_latest_features.csv`; it does not compute features from live `orders`/`products` or update lags/rolling stats. `STORE_ID` filter can produce an empty base frame for non-`S001` stores (silent fallback heuristics for every product).
- **Model version fragility:** unpinned sklearn/lightgbm; observed version mismatch warning loading `models.joblib`. No artifact schema/version check or checksum.

### 6.2 Serving discrepancies / logic bugs

| Issue | Evidence | Impact |
|---|---|---|
| Static snapshot | `LATEST_FEATURES_CSV` date 2026-10-05; `/api/forecast` `s001_history.csv` ends 2026-10-05 | Forecasts/actuals/quickpicks/groups reflect ~2.5-month-old data; new sales never influence demand |
| Trained threshold ignored | Bundle `threshold=0.32`; `predict.py:95-100` uses `URGENT_PROB_THRESHOLD=0.60`, `SOON_PROB_THRESHOLD=0.30` | Alert classification does not match validated classifier operating point |
| Quantile models ignored | Bundle has `low`/`high`; `predict.py:120-121` uses hard-coded `RESIDUAL_Q10=-4.13`, `RESIDUAL_Q90=4.63` | Per-product uncertainty bands from trained quantile models are unused; range metrics don't reflect served UI |
| Fabricated new-product predictions | `predict.py:144-167` returns fixed 7 units, daily 1, prob 0.5/0.1, reorder 10-stock | New catalog items get pseudo-analytics rather than "insufficient data" state |
| Fabricated today KPIs | `app.py:140-143` returns ₹12,400 / 86 bills / "Tata Tea 100g" when no orders today | Dashboard reports false sales when empty/fresh |
| Synthetic busy-hours heatmap | `services/groups.py:96-124` hard-coded hour weights and `estimated_orders = daily_units * 3.8` | "Counter Busy Hours — Orders/hour" is not measured from orders |
| Static history analytics | `services/groups.py:9-45`, `app.py:205-207` read CSV per request | No live POS integration; excludes new products; disk I/O per request; fails if artifact missing |
| Threshold/residual constants in config | `config.py:52-60` not derived from artifact metadata | Retraining silently desynchronizes serving behavior |
| Cache invalidation scope | `invalidate_cache` only on some mutations; per-process global | Multi-worker/Postgres deployments serve stale caches; external DB edits invisible until restart |
| Forecast chart mismatch | `app.py` returns `actual_14d`; `renderForecastChart` only plots `forecast_7d` (`app.js:481-591`) | Advertised actual 14-day history is fetched but never shown |
| Forecast range UI math | `app.js:509-519` spreads total residual range evenly over 7 days | Approximation not derived per-day from model; can look inaccurate |
| Model feasibility claim | `/api/forecast` `model_basis` and HTML say "Based on last 28 days" | Misleading: model uses 39 features/store/product averages; snapshot is older |

### 6.3 Unmet-demand NLP/fuzzy matching

- `services/unmet.py` uses `difflib.SequenceMatcher` threshold 0.72 on lowercased raw text; no token normalization/stemming/stopwords; `"oats"` vs `"oats 500g"` ratio ≈0.62 → separate groups.
- Requests fetched `ORDER BY created_at DESC`, so the **newest** text becomes canonical display name; grouping order is not frequency-first.
- Matching against catalog sets similarity to ≥0.85 on substring either direction; `out_of_stock` branch appends matched items in **both** stock ≤0 and stock >0 branches (`unmet.py:92-96`), so in-stock catalog matches are listed under "Out of Stock".
- Adding a catalog item does not mark/link/resolve the originating unmet request; totals never clear, so resolved demand remains in analytics and can appear as out-of-stock even with stock >0.
- O(n²) grouping over all requests on every GET; no pagination/index usage despite Postgres index on `normalized_text`.

---

## 7. Frontend, UX & Barcode Workflow

### 7.1 Dashboard (`index.html`, `app.js`, `styles.css`)

- Single-page vanilla JS SPA with tabs (Insights, Stock, New Order/POS, Unmet, Groups), responsive sidebar/bottom nav, modals via `<dialog>`, toasts.
- **Offline/local-first gap:** Tailwind CDN (`https://cdn.tailwindcss.com`), Google Fonts, Material Symbols are all external (`index.html:8-16`). Without internet, Tailwind utility classes are not generated and layout/icons collapse; no service worker/cache/queue.
- **Accessibility:** `maximum-scale=1.0, user-scalable=no` disables pinch zoom (`index.html:5`); many icon-only buttons lack `aria-label`; div-based autocomplete not keyboard navigable; low-contrast tiny text.
- **XSS surface:** dozens of template strings use `innerHTML` with backend/user data. Specific examples:
  - `renderAlerts` inserts `a.name`, `a.reason`, product fields unescaped (`app.js:324-356`).
  - `renderStockProducts` inserts `p.name`, `p.category` (`app.js:718-719`, `804-805`).
  - `loadUnmet`/`renderUnmetList` insert `topUnmet.name`, `it.name`, `it.note` (`app.js:1536`, `1562-1584`); `openCatalogModal` inline onclick only escapes `'`, not `"`/HTML/backslash.
  - Autocomplete inserts query into onclick (`app.js:924`); sales history inserts `order.customer_name` and `customer_phone` raw (`app.js:1338-1348`); receipt renders item names raw (`1231`).
  - Product/category/customer inputs from API can therefore inject HTML/script into other users' sessions.
- **Wrong field names / repeat order bug:**
  - Duplicate `id="btn-repeat-last-order"` on two buttons (`index.html:450` and `index.html:573`); `getElementById` listener attaches only to the first.
  - `repeatLastCustomerOrder` pushes `{ selling_price: ... }` but `renderCart` reads `item.unit_price` and `item.stock` (`app.js:1417-1428` vs `1024-1047`) → `NaN` line/total and no stock warning.
  - First repeat button fetches `/api/repeat-order` and hardcodes `stock: 99` (`app.js:1089`), suppressing over-stock warnings.
- **Insights/UI state bugs:**
  - `loadInsights` does not call `loadUnmet`, so the "Missed Demand" card on Insights stays at its placeholder until the user visits Unmet tab (`app.js:198-264`, `1525-1544`).
  - `loadStock` negative discrepancy banner checks `p.stock < 0` but backend clamps to ≥0 (`app.js:616-626`) → dead.
  - Stock section filter counts ignore selected section because backend counts all products (`app.py:364-374`).
  - `changeReorderItemQty` only mutates `suggested_reorder_qty`; displayed `covers_days`, per-item `reorder_cost`, total budget, and WhatsApp cost remain stale (`app.js:427-448`).
  - `renderGroupsList` uses one template for Fast/Slow/Most Profitable showing units/day and margin; "Most Profitable" never shows `total_profit_90d` (`app.js:1634-1653`).
  - `openAdjustModal` default highlight logic ignores its comment/negative condition; adjust modal only has ±1 delta stepper (no "set counted quantity" entry), making "Count & Adjust" tedious/error-prone (`app.js:1748-1812`).
  - `switchTab` class toggling removes `text-slate-600`/`text-slate-500` classes not present in initial HTML (`text-slate-700`/`text-slate-600`, `font-semibold`), so active/inactive styles can conflict (`app.js:62-87` vs `index.html` buttons).
  - `showToast` global undo timer: saving a second order clears the first timer but leaves its toast/button; overlapping undo timers leave stale UI (`app.js:103-153`).
  - `apiFetch` shows a toast on error and callers often catch and show a second toast (duplicate error messaging).
  - `submitPurchaseStock`/`submitCatalogProduct` parse ints/floats without NaN handling; `submitCatalogProduct` ignores category selector (always sends `"General"`), no barcode input.
- **Forecast chart:** backend returns 7-day forecast spread by historical weekday weights and `actual_14d`; frontend draws only the 7 forecast days plus an evenly offset band. Y-axis scaling is data-range based with 10% padding (Bug 4 behavior) but ignores zero-suppression/edge cases.

### 7.2 Phone scanner page (`scan.html`, `scan.js`, `scan.css`)

- Well-structured mobile-first flow: camera start/stop/torch, debounce decoding, beep/vibrate, manual entry, product confirmation, quantity stepper, receiving list, unknown barcode creation + immediate lookup, atomic batch commit, success overlay, pagehide cleanup, online/offline pill.
- Uses vendored `html5-qrcode` 2.3.8 (Apache-2.0) so scanning itself works offline; still loads Google Fonts externally (falls back to system-ui).
- Known gaps/bugs:
  - No auth on LAN; anyone on same network can receive stock/create products.
  - Manual code input uses `inputmode="numeric"` while scanner supports Code 128/39 alphanumerics (`scan.html:46`).
  - `onDecoded` can trigger lookups while scanning continues until `showProduct` pauses camera; async decode race/double lookup possible during slow network.
  - `createUnknownProduct`: if `/api/catalog` succeeds but follow-up `/api/barcode/...` lookup fails, product is created but UI reports failure; retry fails duplicate barcode.
  - `conn-pill` uses `navigator.onLine`, not actual API reachability; no offline queue/retry; received list not persisted across refresh.
  - `commitReceiving` catches errors and re-enables button, but `finally` resets text; success overlay summary doesn't show per-line previous stock; no note input (fixed `"Phone barcode scan"`).
  - HTTPS setup is documented with self-signed cert/mkcert/Android flag; helper scripts work but depend on missing `cryptography` requirement and `run_lan.ps1` doesn't fail if cert generation fails (suppresses output and proceeds to uvicorn with missing cert files).

---

## 8. Workflow Walkthroughs

### 8.1 POS sale (`Record Sale`)
1. Frontend loads all `/api/stock` products as "Quick-Picks" (not `/api/quickpicks`) and loads last order/history.
2. User searches autocomplete or taps card → cart state; low-stock warning if `qty > stock`.
3. Save requires customer name + phone (UI-only requirement). `POST /api/orders` creates order + items, writes negative `SALE` movements, syncs clamped stock, invalidates prediction cache.
4. Frontend renders receipt, reloads history/stock/insights; toast with 60s undo calling `POST /api/orders/{id}/undo`.
5. Issues: repeat item bugs, unknown-product/empty orders accepted, concurrency oversell, undo error paths 500, customer PII exposed, hard-coded fallback KPIs.

### 8.2 Stock receive via barcode (`/scan`)
1. Phone opens `/scan` (camera requires secure context; manual entry always works).
2. Decode/manual code → `GET /api/barcode/{code}`; found shows product + live stock and pauses camera; unknown shows create-product form.
3. Add lines to receiving list (same product increments); Done → `POST /api/stock/receive` single transaction (`RECEIVE` movements + `sync_product_stock`), partial invalid batch rejected atomically; cache invalidated.
4. Verified by `test_barcode_flow.py` (lookup, unknown 404, receive, rollback on unknown product, unique barcode catalog creation, `/scan` serving). Good.

### 8.3 Stock adjust / purchase
- Add Stock modal calls `/api/stock/purchase` (`PURCHASE` movement); Adjust modal calls `/api/stock/adjust` (`ADJUSTMENT: reason`). Both lack product existence checks/exception mapping (500 on unknown), and clamping hides negative discrepancy.
- `test_acceptance.py` Test 4 verifies movements recorded; Test 3 over-order behavior relies on legacy negative semantics.

### 8.4 Unmet demand → catalog
- Log text/qty → `unmet_requests`; GET fuzzy-groups and splits not-in-catalog vs out-of-stock; Add to Catalog modal creates `General` category product, reloads stock/unmet/insights. Requests are never marked resolved; classification/fuzzy bugs noted.

### 8.5 Forecast/alerts
- Startup/load computes predictions from static features + live stock overlay; `/api/insights` selects urgent/soon/zero stock alerts and reorder quantities (7-day forecast + safety stock − live stock), enriches cost; `/api/forecast` builds chart. All demand-side features remain frozen at snapshot; new sales only change stock and today's order KPIs.

### 8.6 Groups/heatmap
- Fixed 90-day window ending at static max date (2026-10-05) computes fast/slow/profitable, locked capital (only top 6 slow movers), synthetic heatmap from historical day-of-week means × hard-coded hour weights.

### 8.7 Feedback
- Thumb up/down writes `feedback` row, refreshes stats badge; never affects alert ranking or model.

---

## 9. Bug Register

Severity legend: **P0** immediate security/data loss/misleading core output; **P1** important correctness/security; **P2** moderate bugs; **P3** minor/cosmetic/debt.

| ID | Sev | Area | Bug | Evidence | Impact / Reproduction | Suggested fix |
|---|---|---|---|---|---|---|
| B01 | P0 | Security | Stored XSS via unescaped `innerHTML` across alerts, stock, unmet, receipts, sales history, autocomplete | `app.js:324-356, 718-719, 804-805, 924, 1231, 1338-1348, 1536, 1562-1584` | Product named e.g. `<img src=x onerror=alert(1)>` or customer name executes script in other users' browsers | Escape/encode all interpolated text (`textContent`/helper) and avoid inline `onclick` with user strings; add CSP |
| B02 | P0 | Data/Migration | SQLite→Postgres migration seeds target then duplicates ledger/keeps seed products | `migrate_to_postgres.py:81-116`, `db.py:329-342` | New Postgres DB gets doubled initial stock movements, seed stock instead of source values, skipped barcodes; report still says Success | Skip seeding during migration (schema-only init), run in one transaction, upsert/truncate explicitly, sync stock afterward, handle barcode migration |
| B03 | P0 | Accuracy/Trust | `/api/insights` returns fabricated ₹12,400 / 86 bills / "Tata Tea 100g" on days with zero orders | `app.py:140-143` | Fresh DB or new day shows fake revenue/bills; decisions based on fiction | Return real zeros and neutral top item ("—"/null); move demo seed behind explicit flag if ever needed |
| B04 | P0 | Security | No authentication/authorization on any API (and LAN binding documented) | `app.py` all routes; README LAN section | Anyone on LAN can read customer PII/cost, sell/undo/adjust stock, create products, receive stock | Add login/session/API key, role-based access, protect mutations and PII; default bind localhost unless explicitly enabled |
| B05 | P0 | Security | Permissive CORS with credentials | `app.py:38-44` | Any website can call API from a user's browser; wildcard+credentials invalid | Restrict origins (same-origin by default), don't allow credentials with `*` |
| B06 | P1 | DB | `undo_order()` closes connection inside `with conn:` on error paths → 500 | `db.py:725-747`; verified sqlite behavior | Undo for missing/cancelled/expired order raises `ProgrammingError: Cannot operate on a closed database` instead of 400 | Remove `conn.close()` inside `with`; let `with` exit/rollback then close in `finally` |
| B07 | P1 | POS | "Repeat Items" uses `selling_price` instead of `unit_price` and omits `stock` | `app.js:1417-1428` vs `renderCart` `1020-1047` | Cart shows `₹NaN`/total `NaN`, stock warning absent | Map `unit_price`/`stock`, or reuse `/api/orders/last` normalized shape |
| B08 | P1 | POS/HTML | Duplicate `id="btn-repeat-last-order"` | `index.html:450`, `index.html:573`; `app.js:1078` | Listener attaches only first; two buttons behave differently (one hardcodes stock 99) | Unique IDs, single shared handler using consistent data |
| B09 | P1 | ML/Serving | Forecast/analytics use static 2026-10-05 snapshots and ignore new POS sales | `config.py:48-49`, `services/predict.py:32-35`, `services/groups.py:11/40`, `app.py:205-207` | New orders never affect forecasts/quickpicks/groups/heatmap; dates stale | Add feature store computed from live orders/products at request/batch time; incremental update/retrain schedule |
| B10 | P1 | ML/Serving | Saved classifier threshold (0.32) and quantile models (`low`/`high`) ignored | `services/predict.py:94-121`, `config.py:52-60`, bundle keys | Alerts use 0.60/0.30 instead of validated 0.32; ranges use hard-coded residuals | Read `bundle["threshold"]` and use `bundle["low"]`/`bundle["high"]` or store residual params in artifact metadata |
| B11 | P1 | Data integrity | Stock clamping + retained negative ledger causes hidden oversell debt; discrepancy banner unreachable | `db.py:518-526`, `app.py:334/367`, `app.js:617-626` | Sell 7 with stock 2 → stock 0, ledger −5; receiving 5 leaves stock 0; UI never sees negative | Define oversell policy: either allow negative stock and show discrepancy, or block/adjust with explicit variance entries; don't silently clamp ledger semantics |
| B12 | P1 | API | Unknown product IDs in orders silently skipped; empty orders accepted | `app.py:55-63/290-300`, `db.py:658-690` | `POST /api/orders {"items":[]}` or unknown IDs returns success with ₹0/empty order | Require non-empty items, validate every product ID, merge duplicates; return 400/404 |
| B13 | P1 | API | `adjust_stock`/`add_stock_purchase` unknown product → unhandled FK 500; adjust allows zero/unbounded delta | `app.py:382-409`, `db.py:764-787` | Malformed/unknown requests return 500; zero-delta inserts meaningless movements | Validate product existence/quantity/reason; map `ValueError` to 400; enforce constraints |
| B14 | P1 | API | `POST /api/catalog` accepts empty name, negative stock, arbitrary barcode; hardcodes 15% cost margin | `app.py:82-88`, `db.py:810-856` | Negative/empty catalog products; wrong economics; malformed barcodes | Pydantic `min_length`, `ge=0`, barcode format/check-digit validation, require/derive cost with input, handle race/integrity errors |
| B15 | P1 | Analytics | Unmet-demand "Out of Stock" includes in-stock matches; resolved requests never cleared | `services/unmet.py:92-96`, `db.py:801-807` | Tab and lost-sales totals mislead; catalog addition doesn't resolve requests | Split classification accurately (in-stock vs out-of-stock vs not-in-catalog), link requests to products/status/resolve on catalog add |
| B16 | P1 | Analytics/UX | Busy-hours heatmap is synthetic, not measured orders | `services/groups.py:96-124`, `app.js:1658-1733` | "Orders / hour" and busiest tip presented as real data but derived from hard-coded weights | Log order timestamps/line times and aggregate real hourly/daily counts; label as estimate if synthetic |
| B17 | P1 | Security | Catch-all route serves files under `STATIC_DIR` without confinement; unknown GET `/api/*` returns HTML 200 | `app.py:510-516` | Potential path traversal serving `../config.py`/`app.db` (verify encoded traversal); API typos get HTML 200 | Resolve path and verify `commonpath` inside `STATIC_DIR`; only fallback for non-`/api` paths; return 404 JSON for unknown API |
| B18 | P1 | Security/Ops | Migration utility prints full `target_url` including password | `migrate_to_postgres.py:149` | Credentials leak in terminal/logs | Mask credentials in final instructions |
| B19 | P1 | Ops/Tests | `test_responsive_bugs.py` does not isolate DB; tests can hit Postgres if `.env` has `DATABASE_URL` | `test_responsive_bugs.py:10-13`, `test_acceptance.py:15-18`, `config.py:7-21/33-44` | Running tests may read/mutate real `app.db` or remote Postgres | Set `KIRANA_DB_PATH` + clear `DATABASE_URL`, block `.env`, use isolated fixture in all tests |
| B20 | P2 | Frontend | Missed Demand card on Insights never loads initially | `app.js:198-264` vs `1525-1544` | Card shows placeholder until Unmet tab visited | Fetch unmet summary as part of `/api/insights` or call `loadUnmet` on insights load |
| B21 | P2 | Frontend | Forecast chart ignores `actual_14d` returned by API | `app.py:210-217/244`, `app.js:481-591` | Advertised 14-day actual history never displayed | Plot actual series + forecast series (or remove dead API field) |
| B22 | P2 | Stock | Section filter counts show global totals | `app.py:364-374` | Selecting Counter still shows counts across all sections | Compute counts scoped to section (or label global) |
| B23 | P2 | Reorder | Editing reorder qty leaves cost/coverage/budget stale | `app.js:427-448`, `renderReorderList:397-414` | WhatsApp/budget disagree with edited quantities | Recompute `reorder_cost`/`covers_days`/total from edited qty and include in exports |
| B24 | P2 | UI | Adjust modal only ±1 delta, no absolute counted quantity; default highlight logic ignores negative branch | `app.js:1748-1812`, `index.html:795-812` | "Count & Adjust" is tedious/error-prone | Add direct "new counted stock" input; compute delta = count − current; fix highlight |
| B25 | P2 | Groups UI | Most Profitable tab doesn't display profit | `app.js:1634-1653`, `services/groups.py:70-81/90` | Tab gives no profit value/view | Show `total_profit_90d`/capital/profit per tab context |
| B26 | P2 | Frontend | Groups/heatmap/new products excluded from history analytics; `/api/quickpicks` dead and UI shows all products | `services/groups.py:49-81`, `app.js:866-902` | New products missing from groups; "Quick-Picks" unbounded list; dead endpoint | Integrate live catalog/orders; decide quickpicks = top 12 or rename; remove dead endpoint |
| B27 | P2 | Frontend | Toast/undo timers overlap; old undo toast/timer not removed when new order saved | `app.js:103-153` | Multiple stale toasts/countdowns; confusing undo state | Clear previous undo toast/timer explicitly; one active undo or per-toast independent timer |
| B28 | P2 | Frontend | Double error toast because `apiFetch` toasts and callers catch/toast again | `app.js:156-185` + callers (`1180`, `1500`, `1809`, etc.) | Duplicate error notifications | Let caller decide or dedupe in `apiFetch` |
| B29 | P2 | UX | UI requires customer name + phone for every sale while backend defaults "Walk-in Customer"; no phone validation | `app.js:1133-1142`, `app.py:60-63` | Cannot record anonymous walk-in sale; accepts invalid phone | Make fields optional in UI to match backend or enforce proper validation/format |
| B30 | P2 | Frontend | External CDN/fonts break offline dashboard | `index.html:8-16` | No internet → missing Tailwind layout/icons | Build Tailwind CSS locally, self-host/font fallback, remove CDN dependency |
| B31 | P2 | Scanner | Unknown product create succeeds but lookup failure leaves duplicate retry failure; manual input numeric-only | `scan.js:398-439`, `scan.html:46` | Partial failure UX; alphanumeric codes hard to type | Use create response directly (include product fields/barcode), handle recovery; `inputmode="text"` |
| B32 | P2 | API/Frontend | Catch-all returns index.html for unknown GET `/api/*` | `app.py:510-516` | API clients get 200 HTML; debugging masked | Separate API fallback/404 before catch-all |
| B33 | P2 | DB | Connection leaks on exception in order/purchase/adjust/undo | `db.py:647-715, 718-761, 764-787` | Repeated failures exhaust connections especially Postgres | `try/finally: conn.close()`; context managers everywhere; add pooling |
| B34 | P2 | DB | Concurrency races: oversell warnings/stocks, double undo, product ID generation, barcode insert | `db.py:647-761, 810-856` | Duplicate IDs/500s, double stock restore, inconsistent ledger | Transactions with row locking/unique retry; SQLite busy_timeout/WAL; atomic conditional updates |
| B35 | P2 | ML/Data | Missing raw/feature datasets and relative paths make training non-reproducible | `main.py:17`, `ml_preprocessing.py:15-16`, `.gitignore:14-15`, README | Cannot retrain from repo; cwd-dependent scripts | Commit small sample/schema or generator; use `BASE_DIR`; document data contract; add reproducible pipeline/versioning |
| B36 | P2 | Deps/Runtime | Unpinned requirements; missing `cryptography`/`httpx`; sklearn artifact version mismatch warning; unused deps | `requirements.txt`, observed warning, `scripts/make_self_signed_cert.py:23-30`, tests use TestClient | Fresh installs/tests/HTTPS helper may fail; unpickling compatibility risk | Pin versions/constraints, split optional deps, add `cryptography`/`httpx`, regenerate artifacts, add artifact version check |
| B37 | P2 | API/UX | New product predictions fabricated; catalog cost hardcoded; `/api/catalog` returns no barcode | `services/predict.py:144-167`, `db.py:842`, `app.py:425-440` | Misleading confidence for new SKUs | Return "insufficient data" state until enough sales; include barcode/product response; allow cost/lead input |
| B38 | P3 | Frontend | `switchTab` toggles wrong Tailwind classes; mobile/sidebar active states conflict | `app.js:62-87` vs `index.html` initial classes | Active/inactive styling inconsistent | Centralize class toggling with complete class sets or CSS state |
| B39 | P3 | Frontend | Duplicate `generateReorderText` dead code; unused `/api/quickpicks`; stale comments ("Bug 6", "not just top-12") | `app.js:435-438`, `app.py:278-281`, comments | Maintenance confusion | Remove dead code/update comments |
| B40 | P3 | Docs | README says `test_acceptance.py` deletes `app.db` (no longer true); voice entry referenced with no implementation; project structure incomplete | `README.md:25-26,132-133,150-163` | Misleads operators/developers | Update docs; remove phantom voice dependency or mark planned |
| B41 | P3 | UI | Duplicate/NaN concerns in `submitPurchaseStock`/`submitCatalogProduct`; hardcoded HTML counts (18, 0) | `app.js:1834-1854, 1865-1897`, `index.html:335-361` | Brief wrong placeholders; malformed input error messages poor | Add number validation/error mapping; render counts from API |
| B42 | P3 | Timezone | Backend returns UTC timestamps without timezone suffix; receipt parser doesn't replace space with `T`; `last_updated` local time | `db.py:713`, `app.py:183`, `app.js:1201-1207` vs `1294-1301` | Times shifted/incorrect in some browsers/timezones | Standardize ISO 8601 UTC (`Z`/offset) and parse consistently; use locale display |
| B43 | P3 | Unmet NLP | Grouping order/canonical newest-first; raw-string similarity misses variants; O(n²) | `services/unmet.py:31-55`, `db.py:801-807` | Inconsistent group names/splits, slow at scale | Normalize tokens/units, choose canonical by frequency/representative, precluster/cache/paginate |
| B44 | P3 | Test QA | `test_barcode_flow.py` has no `test_*` function (not pytest-collected); tests are print/assert scripts; no CI; unused imports | test files | Coverage not enforced automatically; regressions slip | Convert to pytest with fixtures, cleanup, CI workflow |
| B45 | P3 | Scripts | `run_lan.ps1` proceeds if cert generation fails; `make_certs.ps1` unused `$Port`; scripts assume Windows | `scripts/run_lan.ps1:46-49`, `scripts/make_certs.ps1:8/41` | Uvicorn fails confusingly if cert missing; Linux/macOS unsupported | Fail fast on cert errors (`$LASTEXITCODE`), validate files, document cross-platform |
| B46 | P3 | Repo hygiene | `.gitignore` ignores `.env.example`; generated ignored `barcode_labels.html` exists locally; large binary artifacts tracked; no license | `.gitignore:6`, repo files | Onboarding friction, binary bloat | Track `.env.example`, document generated/artifacts policy, add license/CI |

---

## 10. Incomplete / Missing Features

1. **Live learning loop:** no recomputation/update of features from live `orders`/inventory; model/analytics artifacts are frozen snapshots. No scheduled retraining or drift monitoring.
2. **Real analytics:** busy-hours heatmap is synthetic; product groups/quickpicks use static history; most-profitable UI missing profit values; no time-range filters or sales reports beyond last 50 orders.
3. **Unmet demand resolution:** no request→product link/status/resolve flow; catalog add doesn't close demand; category in catalog modal is discarded.
4. **Auth/user management:** no accounts, roles, sessions, audit trail/actor on stock movements or orders; Postgres "multi-user" claim unsupported.
5. **Customer management:** customer name/phone are free-text fields on orders; no customer list, lookup, repeat-customer analytics, or phone validation.
6. **Inventory completeness:** no suppliers, purchase orders, expiry/batch, reorder levels, soft delete/deactivation, stock-take session, or reason notes; no absolute count entry.
7. **POS completeness:** no payment method, discounts, tax, held bills, returns/refunds (only 60s undo), receipt numbering/printing, offline mode/queue, barcode scanning at POS (barcode used only for receiving).
8. **Offline-first:** no service worker/cache/local queue; dashboard depends on external CDN/fonts; "Offline Mode" pill only reflects failed fetches.
9. **Voice entry:** referenced in docs/requirements but no implementation.
10. **PostgreSQL production readiness:** no pooling/migrations framework/health checks; migration utility corrupts ledger; wrapper untested for edge cases.
11. **Observability/ops:** no structured logging, metrics, health/readiness endpoints, error tracking, audit logs, CI/CD, Docker, backup/restore.
12. **Testing:** no unit tests for undo/edge validation/migration/ML serving; no frontend E2E; no pytest config/CI; DB isolation inconsistent.
13. **Data privacy:** customer PII open via API; cost prices exposed in product/insights responses.

---

## 11. Technical Debt Register

| Category | Debt | Impact | Priority |
|---|---|---|---|
| DB access | Hand-rolled SQLite/Postgres compatibility wrapper (`?`→`%s`, `RETURNING` string matching, `CompatibleRow`), no ORM/query layer/migration framework | Fragile SQL portability, bugs like undo close/auto-RETURNING edge cases | High |
| Connections | New DB connection per operation, no pool, missing `try/finally` closes | Exhaustion/latency on Postgres; leaks on errors | High |
| Transactions | Read-then-write stock/undo/catalog ID/duplicate barcode not atomic; SQLite no WAL/busy_timeout/indexes | Races, lock errors, duplicate IDs, inconsistent ledger | High |
| ML serving | Static feature CSV + hard-coded thresholds/residuals; unused quantile models; no feature generation from live data; fabricated fallbacks | Stale/misleading predictions; retraining desync | High |
| Analytics | CSV re-read per request; synthetic heatmap; static history; duplicated logic between services/scripts | Performance, stale/incorrect insights | High |
| API validation | Weak Pydantic constraints; inconsistent errors; FK/DB exceptions become 500; no API versioning | Bad client UX, data corruption vector | High |
| Security | No auth/CORS wildcard/XSS/path confinement/credential print | Full compromise on LAN/deployed instances | Critical |
| Frontend | Large single `app.js` with template-string DOM/inline handlers; duplicate IDs; unescaped interpolation; dead code; CDN dependency | XSS, bugs, maintainability, offline breakage | High |
| Testing | Script-style tests, inconsistent isolation, missing coverage for critical paths/migration/ML, no pytest/CI | Regressions unguarded | Medium |
| Reproducibility | Missing raw/feature datasets; relative paths; unpinned deps; version-mismatched pickle; optional xgboost/crypto/httpx undocumented | Cannot reliably rebuild/retrain/deploy | High |
| Config | Hand-rolled `.env` parser swallowing errors; silences unknown DB URLs into SQLite; constants hard-coded instead of artifact/env | Surprising production behavior | Medium |
| Docs | README drift (test DB warning, voice entry, incomplete structure); stale comments (`Bug 4` etc.); PRD not linked to implementation | Onboarding errors | Medium |
| Observability | Print-centric scripts, no logging/health/metrics/audit | Hard to operate/debug | Medium |
| Repo | Binary artifacts tracked, ignored `.env.example`, large history CSV in git, no license/CI templates | Bloat/process debt | Low/Medium |

---

## 12. Prioritized Development Roadmap

Estimates are indicative for one developer. Ordering prioritizes security/data integrity/truthfulness before feature expansion.

### Phase 0 — Hotfixes & Safety Guardrails (0–3 days)
**Goal:** stop active data/security/trust failures.

| # | Task | Acceptance criteria | Effort |
|---|---|---|---|
| 0.1 | Fix stored XSS: escape all dynamic text in `app.js` (use `textContent`/escape helper) and remove user data from inline `onclick` strings; add CSP header | Product/customer/unmet names containing HTML render as text; no inline injection | 0.5–1d |
| 0.2 | Fix `undo_order` error paths (remove `conn.close()` inside `with`; add `finally`), map missing/expired/cancelled to 400/404 | POST undo for missing/cancelled/expired returns JSON error not 500 | 0.25d |
| 0.3 | Remove fabricated `/api/insights` fallback (return real 0 sales/orders and neutral top item) | Fresh DB shows ₹0/0; no hard-coded sales | 0.25d |
| 0.4 | Fix POS Repeat Items (`unit_price`, `stock`, unique button IDs) and remove `stock:99` hardcode | Repeat works, totals finite, low-stock warning works | 0.5d |
| 0.5 | Restrict CORS (default same-origin) and bind to localhost by default; document LAN opt-in; mask migration URL; fail `run_lan` if cert missing | No wildcard CORS; no password in output; explicit LAN flag | 0.5d |
| 0.6 | Catch-all: reject `/api/*` unknown with 404 JSON and confine static file resolution to `STATIC_DIR` | Unknown API GET returns JSON 404; traversal attempts rejected | 0.5d |

### Phase 1 — Security, Data Integrity & Migration Correctness (1–2 weeks)
**Goal:** safe to run on real shop data and LAN/remote devices.

| # | Task | Acceptance criteria | Effort |
|---|---|---|---|
| 1.1 | Add authentication/authorization (session or API key; roles owner/cashier), protect mutations/PII/cost fields, keep `/scan` token-protected | Unauthenticated API requests rejected; role tests pass; phone pairing uses QR/token | 3–5d |
| 1.2 | Rework Postgres migration: schema-only init (skip seed), single transaction, explicit upsert/truncate, copy barcodes, run barcode migration/indexes, sync stock from ledger, verify counts, masked logs | Migration test from seed + custom SQLite produces exact row counts, matching ledger sums/products/barcodes/sequences | 1–2d |
| 1.3 | Fix DB transaction/connection discipline: `try/finally` closes, connection pool (Postgres) / context manager, SQLite WAL + busy_timeout + missing indexes, row locks/atomic updates for stock/undo | Concurrency test (parallel orders/undo) leaves consistent ledger; no leaked connections | 2–3d |
| 1.4 | Resolve oversell/negative-stock policy: either allow negative stock and make discrepancy banner work, or record explicit adjustment/variance on oversell with UI warning; never silently consume receipts | Defined policy documented and tested; banner/ledger consistent; acceptance tests updated | 1–2d |
| 1.5 | Harden API validation/errors: non-empty order items, validate product IDs, merge duplicates; catalog name/stock/barcode/cost/lead; unmet text/qty; adjust reason/delta; friendly 400/404 | Invalid payloads return structured 4xx; no FK-driven 500s | 1–2d |
| 1.6 | Test isolation + CI: all tests set temp SQLite + clear `DATABASE_URL` + disable `.env`; convert `test_barcode_flow.py` to pytest; add CI running pytest | `pytest` runs all suites against temp DBs only; CI green | 1d |

### Phase 2 — Correctness of Analytics, ML Serving & Core Workflows (2–4 weeks)
**Goal:** dashboard numbers are truthful and workflows complete.

| # | Task | Acceptance criteria | Effort |
|---|---|---|---|
| 2.1 | Live feature/analytics pipeline: compute features from `orders`/`order_items`/`stock_movements` (or nightly job + on-demand incremental), update forecast/groups/quickpicks/busy-hours from DB instead of CSV; cache with TTL | New orders change stock, features, forecast, groups, busy hours; no CSV reads on request path | 5–8d |
| 2.2 | Serve trained artifact metadata correctly: read `threshold` and use `low`/`high` quantile models (or saved residual metadata); remove duplicate config constants; add artifact version/schema check; "insufficient data" state for new products | Served alerts/ranges match validated artifact; new product clearly marked untrained | 1–2d |
| 2.3 | Real busy-hours heatmap from order timestamps; label synthetic data if ever used | Heatmap sums match recorded order counts for selected period | 1–2d |
| 2.4 | Fix unmet-demand classification/grouping/resolution: normalize tokens/units, frequency-based canonical names, split in-stock/out-of-stock/not-in-catalog, link requests and resolve on catalog add, paginate | Unmet tests cover variants, classification, resolution; resolved requests excluded from active totals | 2–3d |
| 2.5 | Frontend correctness: load Missed Demand on Insights, plot `actual_14d`, recompute reorder cost/coverage on edit, section-scoped counts, show profit on Most Profitable, absolute count adjust UI, clear toast/undo timers, fix tab classes, optional walk-in customer + phone validation | UI regression/E2E tests for each flow; no stale display | 2–4d |
| 2.6 | Replace fabricated new-product/default behaviors; expose barcode in catalog response; allow cost/lead/category input; scanner uses create response and supports alphanumeric manual entry | Catalog flow test passes; scanner recovery from partial failure | 1–2d |
| 2.7 | Timezone/format consistency (ISO UTC everywhere, parse consistently) | Receipts/history/headers show correct local times across browsers | 0.5d |

### Phase 3 — Reproducibility, Offline-First & Product Depth (4–8 weeks)
**Goal:** maintainable, rebuildable, usable in a real kirana without internet.

| # | Task | Acceptance criteria | Effort |
|---|---|---|---|
| 3.1 | Reproducible ML pipeline: documented data contract/schema, sample/synthetic dataset generator, `BASE_DIR` paths, pinned dependencies/constraints, artifact regeneration + version metadata, tests for preprocessing/training/serving parity | Fresh clone can run pipeline end-to-end and reproduce metrics within tolerance; `pytest` includes ML tests | 3–5d |
| 3.2 | Offline/local-first dashboard: build Tailwind CSS locally, self-host fonts/icons (or system fallbacks), service worker shell, optional offline order queue with sync/conflict handling | Dashboard fully styled with network disabled; queued sale syncs when online | 3–6d |
| 3.3 | Complete POS/inventory features: payment method, discounts/tax (if required), returns/refund beyond undo, supplier/purchase orders, expiry/batch, soft-delete, audit actor/source, customer directory | Feature specs/tests; migration for schema additions | 2–3 weeks |
| 3.4 | Ops/observability: structured logging, request IDs, health/readiness, metrics, error reporting, backup/restore script, Dockerfile/compose (app+Postgres), deployment docs | `/health`/metrics live; backup restore drill documented; CI builds image | 2–4d |
| 3.5 | Accessibility & UX polish: remove zoom lock, ARIA labels/keyboard autocomplete, responsive QA, empty/error states, consistent currency/decimal formatting | Lighthouse/accessibility audit and manual mobile checks | 2–3d |

### Phase 4 — Scale & Advanced Intelligence (ongoing)
- Model monitoring/drift, scheduled retraining, per-store/category evaluation, calibration of reorder policy, backtesting framework.
- Multi-user collaboration/conflict handling, role permissions, customer segmentation/loyalty, demand sensing from festivals/weather (if data available).
- API versioning (`/api/v1`), OpenAPI examples, pagination/filtering, rate limiting, observability dashboards.

### Suggested "first sprint" order (strict)
1. `0.1` XSS + `0.2` undo + `0.3` fake KPIs + `0.4` repeat-order + `0.5`/`0.6` CORS/catch-all (Phase 0).
2. `1.2` migration fix + `1.3` DB connection/transaction/index fixes + `1.4` stock policy + `1.5` validation.
3. `1.1` auth + `1.6` test isolation/CI.
4. `2.1` live analytics/features + `2.2` artifact metadata serving + `2.5` UI correctness.
5. `3.1` reproducibility + `3.2` offline dashboard.

---

## 13. Test & QA Assessment

| File | What it covers | Gaps/issues |
|---|---|---|
| `test_barcode_flow.py` | Isolated temp SQLite; seeded unique barcodes; lookup found/404; receive stock + movement; atomic rollback; catalog create/lookup/duplicate; `/scan` & `scan.js` served | No `test_*` function (pytest won't discover unless executed as script); does not clear `DATABASE_URL`; only one happy/rollback path; no concurrency/scanner JS tests; no cleanup of `__pycache__` (fine) |
| `test_acceptance.py` | Temp SQLite; startup/model load timing; order stock drop; undo; over-order warning; adjust/purchase movements; unmet grouping + catalog add; low-stock risk/days_left; reorder/WA/CSV consistency; forbidden removed strings grep | Relies on print/assert; no cleanup temp DB; Test 3 accepts `"negative"` status that no longer exists; does not clear `DATABASE_URL`; brittle HTML class/substring greps; no auth/security tests |
| `test_responsive_bugs.py` | API groups heatmap shape/tip; stock non-negative/counts; forecast shape/range label; HTML/JS strings for responsive layout and post-action refreshes | **Does not set isolated DB** → reads/may touch real `app.db` (and remote Postgres if `.env` set); imports unused symbols; brittle string-matching tests instead of behavior; no cleanup |
| Manual/static checks | Observed `models.joblib` sklearn version warning; SQLite undo closed-connection behavior verified; DB/artifact snapshot inspected | No end-to-end browser tests, scanner hardware tests, Postgres integration tests, or migration round-trip test |

Recommendations: adopt `pytest` + fixtures that force temporary SQLite/Postgres test databases and block `.env`/network; add tests for undo error branches, validation boundaries, concurrency, Postgres migration, predictions/serving thresholds, frontend XSS/escaping, and CI.

---

## 14. Documentation & Repository Hygiene

- **README drift:**
  - Claims `test_acceptance.py` deletes `app.db` at start (`README.md:132-133`); code now isolates via temp `KIRANA_DB_PATH` (`test_acceptance.py:15-18`).
  - Says `faster-whisper` is only for voice entry (`README.md:25-26`), but no voice feature exists in code/tests/UI.
  - Project structure (`README.md:150-163`) omits `main.py`, `ml_preprocessing.py`, `train.py`, `experiments.py`, `migrate_to_postgres.py`, `test_responsive_bugs.py`, scan static files, scripts details.
  - README API additions table is accurate for barcode/receive/catalog.
- **Inline stale/debug comments:** `app.js` contains "Bug 1/2/3/4/5/6" historical comments and misleading comment "Fetch all products (not just top-12)" vs `/api/quickpicks`; `db.py`/tests retain legacy negative-stock expectations.
- **`.gitignore`:**
  - Ignores `.env.example` (line 6) — should normally be tracked as a template.
  - Ignores `certs/`, `app.db`, `static/barcode_labels.html`, `kirana_dataset.csv`, `kirana_features.csv` — good for secrets/generated data, but makes training non-reproducible since no data/contract is tracked elsewhere.
  - Does not ignore `*.db-wal`/`*.db-shm` for future WAL mode.
- **Tracked binaries/large files:** `PRD.pdf` (~2.9 MB), `artifacts/models.joblib` (~2.7 MB), `s001_history.csv` (~834 KB), vendored scanner (~375 KB), tuning CSV; acceptable for demo but should use artifact storage/release assets long-term.
- **Local secrets present but ignored:** `certs/key.pem` exists locally; ensure it is never force-added/committed.
- **No license, CONTRIBUTING, CI config, Dockerfile, `.env.example`, or changelog.**
- **PRD.pdf:** 12-page PDF included; machine text extraction returned blank (likely image/vector). It is not referenced by code/tests; recommend extracting requirements into a tracked markdown spec and tracing acceptance criteria to tests.

---

## 15. Appendix

### 15.1 Endpoint summary (quick reference)

```
GET  /                                  Dashboard index.html
GET  /scan                              Phone barcode receiving page
GET  /api/insights                      KPIs + alerts + reorder + product dropdown
GET  /api/forecast?product_id=          Actual 14d + 7d forecast + range
GET  /api/products?q=                   Product search (includes cost_price/barcode)
GET  /api/barcode/{code}                Barcode lookup (EAN/UPC/Code variants)
GET  /api/quickpicks                    Static-history top 12 (unused by UI)
GET  /api/orders                        Last 50 completed orders + items
POST /api/orders                        Create completed order + SALE movements
GET  /api/orders/last                   Last completed order
POST /api/orders/{order_id}/undo        60s undo with CANCEL movements
GET  /api/stock?section=&status=        Live stock, risk, runway, counts
POST /api/stock/purchase                Add delivery stock
POST /api/stock/receive                 Atomic batch receiving (RECEIVE)
POST /api/stock/adjust                  Damage/expired/count adjustment
POST /api/unmet                         Log unmet customer request
GET  /api/unmet                         Fuzzy grouped unmet demand
POST /api/catalog                       Create catalog product (+optional barcode)
GET  /api/groups                        Fast/slow/profitable + busy-hours heatmap
POST /api/feedback                      Record alert useful/not useful
GET  /api/feedback-stats                Feedback percentages
GET  /api/repeat-order                  Last completed order basket
GET  /static/*                          Static assets
GET  /{full_path:path}                  SPA/file fallback
```

### 15.2 Database snapshot at audit time (`app.db`, untracked local)

- Products 21: 18 seeded (`P101–P118`) + locally created `P119` Oats 500g, `P120` Nutri choice, `P121` Rin soap.
- Orders 4, order_items 13, stock_movements 38, unmet_requests 3, feedback 0.
- SQLite schema has `products.barcode` added via migration and unique partial index `idx_products_barcode`; no other non-auto indexes.
- Seed stock values range 0–53; current live stocks include zeros for `P106` (Milk Bread), `P114` (Fortune Oil).

### 15.3 Audit limitations

- Audit was read-only/static plus read-only SQLite/artifact inspection; no live server, browser E2E, or Postgres server tests were run.
- Path traversal note (B17) is a code-level risk requiring an encoded-request verification in a deployed server.
- Token counts/line numbers refer to the audited branch at commit `cac7109`.
- Business/PRD assumptions should be validated against the image-based `PRD.pdf` before implementing product decisions (e.g., whether walk-in sales require phone, whether negative stock should be allowed, whether synthetic demo data is acceptable for demos).

---

*End of audit.*
