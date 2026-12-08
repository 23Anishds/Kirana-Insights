# Kirana Insight

Local-first shop management and demand forecasting for a small kirana store.
It combines a counter POS, live inventory, unmet-demand capture, product
analytics, and a LightGBM forecast that warns what will run out and what to
reorder.

The FastAPI backend serves a responsive dashboard in `static/`, backed by
SQLite (`app.db`) by default or PostgreSQL when `DATABASE_URL` is set.

---

## Quick start

```powershell
cd Kirana-Insights
python -m pip install -r requirements.txt
python -m uvicorn app:app --reload
```

Open <http://localhost:8000>. The database is created and seeded on first run,
and the pre-trained models in `artifacts/` load automatically (no retraining
needed).

> `faster-whisper` in `requirements.txt` is only needed for voice entry and is a
> heavy install. Everything else works without it.

---

## Barcode receiving workflow

A phone scans product barcodes and adds received units to stock on the PC.

1. On the PC, start the server on the LAN (see below).
2. On the phone, open `http://<pc-ip>:8000/scan` (or **Stock → Scan barcode to
   receive stock**).
3. Tap **Start camera** and scan an item — or type the number under *Enter
   barcode manually*.
4. The matching product appears with its current stock. Set the quantity and
   tap **Add to receiving list**. Scanning the same item again increments it.
5. Repeat for the whole delivery, then tap **Done — Update Stock**.

The whole receiving list is committed in **one transaction**: each line writes
a positive `stock_movements` row with reason `RECEIVE` and re-syncs
`products.stock`. If any line is invalid, nothing is changed.

Unknown barcode? The page offers a short form to create the product, link the
barcode, and add it to the receiving list in one step.

### Generate demo barcodes

The seeded products use valid demo EAN-13 codes (India GS1 prefix `890`).

```powershell
python scripts/generate_test_barcodes.py
```

Then open <http://localhost:8000/static/barcode_labels.html> and print the
labels (or scan them from a second screen).

### Phone access over the LAN

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1
```

It prints your phone URL and starts Uvicorn on `0.0.0.0`. If the phone cannot
connect, allow Python through **Windows Firewall** and make sure both devices
are on the same Wi-Fi (guest networks often block device-to-device traffic).

### Camera needs HTTPS

Browsers block `getUserMedia` on plain `http://` LAN addresses. The manual
barcode entry always works. For the camera, run the server in HTTPS mode:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_lan.ps1 -Https
```

That generates a self-signed certificate covering this PC's IP and starts
Uvicorn on `https://<pc-ip>:8443`. On the phone, open
`https://<pc-ip>:8443/scan`, tap **Advanced → Proceed** once (the warning is
expected for a self-signed cert), then allow the camera. If the PC's IP
changes, rerun the command to regenerate the certificate.

**Warning-free option (mkcert):** install a locally-trusted certificate and the
matching root CA on the phone.

```powershell
winget install FiloSottile.mkcert
powershell -ExecutionPolicy Bypass -File scripts/make_certs.ps1
python -m uvicorn app:app --host 0.0.0.0 --port 8443 `
  --ssl-keyfile certs/key.pem --ssl-certfile certs/cert.pem
```

Run `mkcert -CAROOT`, copy `rootCA.pem` to the phone and install it as a CA
certificate, then open `https://<pc-ip>:8443/scan` with no warning.

Other options: on Android Chrome you can whitelist the HTTP origin via
`chrome://flags/#unsafely-treat-insecure-origin-as-secure`; or run
`cloudflared tunnel --url http://localhost:8000` for a temporary public HTTPS
URL (requires internet and exposes the app).

The scanner page uses the vendored `html5-qrcode` library, so it does not need
internet access at scan time. It reads EAN-13, EAN-8, UPC-A/E and Code 128/39.

---

## API additions

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/barcode/{code}` | Look up a product by EAN-13/EAN-8/UPC-A. Returns 404 with `found: false` when unknown. |
| `POST` | `/api/stock/receive` | Commit a receiving session: `{ "items": [{"product_id": "P101", "qty": 5}], "note": "optional" }`. Atomic. |
| `POST` | `/api/catalog` | Now accepts an optional `barcode`; generates one when omitted. |

`products.barcode` is a nullable, uniquely-indexed column. Existing databases
are migrated automatically on startup, and missing demo barcodes are
backfilled.

---

## Tests

```powershell
python test_barcode_flow.py
```

Runs against an isolated temporary SQLite database, so it will not touch your
`app.db`.

`python test_acceptance.py` covers the original demo criteria but **deletes
`app.db`** at the start — do not run it against data you care about.

---

## Configuration

`config.py` reads an optional `.env` file in the project root.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | _(empty)_ | PostgreSQL connection string. Empty = SQLite. |
| `POSTGRES_*` | | Individual Postgres parts if `DATABASE_URL` is not set. |
| `STORE_ID` / `STORE_NAME` | `S001` / `Kirana Insight` | Store identity used by the model and header. |
| `KIRANA_DB_PATH` | `app.db` | Alternate SQLite file (used by tests). |

---

## Project structure

```
app.py                  FastAPI app, JSON API, static/scan routes
db.py                   Schema, seeding, barcode migration, orders/stock/receiving
config.py               Paths, thresholds, env loading
services/predict.py     Model loading + live-stock-aware predictions
services/unmet.py       Fuzzy grouping of unmet requests
services/groups.py      Fast/slow/profitable products + busy hours
static/                 Dashboard SPA, phone scanner page, vendored scanner lib
scripts/                LAN helper, HTTPS cert helper, barcode label generator
artifacts/              Trained models and feature snapshots
test_barcode_flow.py    Receiving/scanning integration tests
```
