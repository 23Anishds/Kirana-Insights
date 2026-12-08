"""Barcode receiving workflow tests.

Run with:  python test_barcode_flow.py

Uses an isolated temporary SQLite database (KIRANA_DB_PATH), so it never
touches your real app.db.
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

TEST_DB = os.path.join(tempfile.gettempdir(), f"kirana_barcode_test_{os.getpid()}.db")
os.environ["KIRANA_DB_PATH"] = TEST_DB
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402
import db  # noqa: E402


def run():
    print("=" * 52)
    print("BARCODE RECEIVING FLOW TESTS")
    print("=" * 52)

    with TestClient(app) as client:
        products = db.get_all_products()
        assert products, "No products were seeded"
        codes = [p.get("barcode") for p in products]
        assert all(codes), "Every seeded product should have a barcode"
        assert len(set(codes)) == len(codes), "Barcodes must be unique"
        print(f"[PASS] {len(products)} products seeded with unique barcodes")

        target = products[0]
        pid, barcode = target["product_id"], target["barcode"]

        res = client.get(f"/api/barcode/{barcode}")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["found"] is True and body["product"]["product_id"] == pid
        print(f"[PASS] Lookup {barcode} -> {body['product']['name']}")

        res = client.get("/api/barcode/0000000000000")
        assert res.status_code == 404, res.text
        assert res.json()["found"] is False
        print("[PASS] Unknown barcode returns 404 with found=false")

        before = db.get_live_stock(pid)
        res = client.post(
            "/api/stock/receive",
            json={"items": [{"product_id": pid, "qty": 6}], "note": "test delivery"},
        )
        assert res.status_code == 200, res.text
        received = res.json()
        assert received["total_units"] == 6
        assert received["items"][0]["new_stock"] == before + 6
        assert db.get_live_stock(pid) == before + 6
        print(f"[PASS] Receiving 6 units moved stock {before} -> {before + 6}")

        conn = db.get_db()
        cur = conn.cursor()
        cur.execute(
            "SELECT delta, reason FROM stock_movements WHERE product_id = ? ORDER BY id DESC LIMIT 1",
            (pid,),
        )
        movement = cur.fetchone()
        conn.close()
        assert movement["delta"] == 6 and str(movement["reason"]).startswith("RECEIVE")
        print("[PASS] Stock movement recorded with RECEIVE reason")

        # A bad line must roll back the whole batch.
        before = db.get_live_stock(pid)
        res = client.post(
            "/api/stock/receive",
            json={"items": [{"product_id": pid, "qty": 2}, {"product_id": "NOPE", "qty": 1}]},
        )
        assert res.status_code == 400, res.text
        assert db.get_live_stock(pid) == before
        print("[PASS] Invalid batch rejected atomically (no partial stock change)")

        new_code = "8901112223334"
        res = client.post(
            "/api/catalog",
            json={"name": "Test Oats 500g", "price": 55, "stock": 0, "barcode": new_code},
        )
        assert res.status_code == 200, res.text
        new_pid = res.json()["product_id"]
        print(f"[PASS] Created catalog product {new_pid} with barcode {new_code}")

        res = client.get(f"/api/barcode/{new_code}")
        assert res.status_code == 200
        assert res.json()["product"]["name"] == "Test Oats 500g"
        print("[PASS] New product is immediately scannable")

        res = client.post(
            "/api/catalog",
            json={"name": "Duplicate", "price": 10, "stock": 0, "barcode": new_code},
        )
        assert res.status_code == 400, res.text
        print("[PASS] Duplicate barcode rejected")

        res = client.get("/scan")
        assert res.status_code == 200 and "Receive Stock" in res.text
        print("[PASS] /scan page is served")

        res = client.get("/static/scan.js")
        assert res.status_code == 200 and "lookupBarcode" in res.text
        print("[PASS] Scanner JavaScript is served")

    print("\nAll barcode flow tests passed.")


if __name__ == "__main__":
    try:
        run()
    finally:
        if os.path.exists(TEST_DB):
            os.remove(TEST_DB)
