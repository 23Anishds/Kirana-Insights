"""End-to-end tests for Feature 3: Customer Demand Intelligence.

Runs against an isolated SQLite database and exercises the real FastAPI routes,
the local Sentence-BERT grouping/matching pipeline, dashboard metrics and
manual match corrections.
"""
import os
import sys
import tempfile
import time

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["KIRANA_DB_PATH"] = os.path.join(
    tempfile.gettempdir(), f"kirana_demand_test_{os.getpid()}.db"
)

from app import app  # noqa: E402
from db import get_unmet_requests, init_db  # noqa: E402

client = TestClient(app)


def _group_with_request(data, raw_text):
    matches = [
        g for g in data["groups"]
        if any(r["raw_text"] == raw_text for r in g.get("requests", []))
    ]
    assert matches, f"Group containing request {raw_text!r} not found"
    return matches[0]


def test_customer_demand_intelligence():
    print("============================================================")
    print("RUNNING CUSTOMER DEMAND INTELLIGENCE TESTS")
    print("============================================================")

    db_path = os.environ["KIRANA_DB_PATH"]
    if os.path.exists(db_path):
        os.remove(db_path)
    init_db()

    # 1. Empty dashboard should be honest: no fabricated metrics.
    empty = client.get("/api/demand-intelligence")
    assert empty.status_code == 200, empty.text
    empty_data = empty.json()
    assert empty_data["has_data"] is False
    assert empty_data["total_requests"] == 0
    assert empty_data["total_groups"] == 0
    assert empty_data["most_requested"] == []
    assert empty_data["demand_trend"] == []
    assert len(empty_data["recommendations"]) == 1
    print("[PASS] Empty demand dashboard returns zero metrics and no fabricated data")

    # 2. Log natural-language requests (original text + timestamp stored).
    samples = [
        ("oats", 1),
        ("Oats", 1),
        ("oatz", 1),
        ("Amul milk 500ml", 1),
        ("Amul milk 1 litre", 1),
        ("Amul Taaza Milk 1L", 1),
        ("Amul milk 1L", 2),
        ("Mother Dairy milk 1L", 1),
        ("Dettol soap", 1),
        ("Dettol Soap 75g", 1),
        ("Dettol handwash", 1),
        ("Basmati rice 5kg", 1),
        ("Basmati rice 1kg", 1),
        ("Lays chips", 1),
        ("Maggi noodles", 1),
        ("Parle G biscuits", 1),
        ("Good Day biscuits", 1),
        ("Tata Tea 100g", 1),
        ("sugar", 1),
        ("Sugar", 1),
        ("Fortune Oil 1L", 1),
    ]
    for text, qty in samples:
        res = client.post("/api/unmet", json={"text": text, "qty": qty})
        assert res.status_code == 200, res.text

    stored = get_unmet_requests()
    assert len(stored) == len(samples)
    assert all(r["raw_text"] and r["created_at"] for r in stored)
    assert any(r["raw_text"] == "Amul milk 500ml" for r in stored)
    print(f"[PASS] {len(samples)} natural-language requests stored with original text and timestamp")

    # 3. First analysis loads the local model and returns full dashboard payload.
    t0 = time.time()
    res = client.get("/api/demand-intelligence")
    assert res.status_code == 200, res.text
    data = res.json()
    first_seconds = time.time() - t0
    expected_requests = len(samples)
    expected_quantity = sum(qty for _, qty in samples)
    assert data["has_data"] is True
    assert data["total_requests"] == expected_requests
    assert data["total_quantity"] == expected_quantity
    assert data["total_groups"] < expected_requests
    assert data["total_groups"] == len(data["groups"])
    assert data["missing_groups"] + data["out_of_stock_groups"] + data["in_stock_groups"] == data["total_groups"]
    assert data["missing_requests"] + data["out_of_stock_requests"] + data["in_stock_requests"] == expected_requests
    print(f"[PASS] Demand analysis returned {data['total_groups']} groups from {expected_requests} requests in {first_seconds:.2f}s")

    # 4. Small-data typo/duplicate handling: oats, Oats, oatz -> one group of 3 asks.
    oats_group = _group_with_request(data, "oats")
    assert _group_with_request(data, "Oats")["group_key"] == oats_group["group_key"]
    assert _group_with_request(data, "oatz")["group_key"] == oats_group["group_key"]
    assert oats_group["request_count"] == 3
    assert oats_group["status"] == "missing_from_catalog"
    print("[PASS] Similar duplicates/typo (oats/Oats/oatz) grouped into one demand group")

    # 5. Size guard: 500ml does NOT merge with or match the 1L Amul milk group.
    amul_500 = _group_with_request(data, "Amul milk 500ml")
    amul_1l = _group_with_request(data, "Amul milk 1 litre")
    amul_1l_product = _group_with_request(data, "Amul Taaza Milk 1L")
    amul_1l_exact = _group_with_request(data, "Amul milk 1L")
    assert amul_500["group_key"] != amul_1l["group_key"]
    assert amul_1l["group_key"] == amul_1l_product["group_key"] == amul_1l_exact["group_key"]
    assert amul_500["status"] == "missing_from_catalog"
    assert "size" in (amul_500["closest_match"] or {}).get("conflicts", [])
    assert amul_1l["status"] == "out_of_stock"
    assert amul_1l["matched_product"] == "Amul Taaza Milk 1L"
    assert amul_1l["request_count"] == 3
    assert amul_1l["total_qty"] == 4
    print("[PASS] 500ml variant separated from 1L; 1L phrasings grouped and matched out-of-stock milk")

    # 6. Brand guard: Mother Dairy does not match/merge with Amul.
    mother = _group_with_request(data, "Mother Dairy milk 1L")
    assert mother["group_key"] != amul_1l["group_key"]
    assert mother["status"] == "missing_from_catalog"
    assert "brand" in (mother["closest_match"] or {}).get("conflicts", [])
    print("[PASS] Different brand (Mother Dairy) kept separate from Amul")

    # 7. Product-type guard: Dettol handwash does not merge with/map to Dettol soap.
    handwash = _group_with_request(data, "Dettol handwash")
    dettol_soap = _group_with_request(data, "Dettol soap")
    dettol_soap_75 = _group_with_request(data, "Dettol Soap 75g")
    assert handwash["group_key"] != dettol_soap["group_key"]
    assert handwash["status"] == "missing_from_catalog"
    assert "type" in (handwash["closest_match"] or {}).get("conflicts", [])
    assert dettol_soap["group_key"] == dettol_soap_75["group_key"]
    assert dettol_soap["status"] == "in_stock"
    assert dettol_soap["matched_product"] == "Dettol Soap 75g"
    print("[PASS] Dettol handwash separated from Dettol soap; soap matched in stock")

    # 8. Different sizes of Basmati rice stay separate and match their own SKU.
    rice_5 = _group_with_request(data, "Basmati rice 5kg")
    rice_1 = _group_with_request(data, "Basmati rice 1kg")
    assert rice_5["group_key"] != rice_1["group_key"]
    assert rice_5["matched_product"] == "Basmati Rice 5kg"
    assert rice_1["matched_product"] == "Basmati Rice 1kg"
    assert rice_5["status"] == "in_stock" and rice_1["status"] == "in_stock"
    print("[PASS] Basmati rice 5kg and 1kg stay separate and map to the correct catalogue SKU")

    # 9. Catalogue matching for common natural-language requests.
    assert _group_with_request(data, "Lays chips")["matched_product"].startswith("Lay's")
    assert _group_with_request(data, "Maggi noodles")["matched_product"] == "Maggi 2-Minute Noodles"
    assert _group_with_request(data, "Parle G biscuits")["matched_product"] == "Parle-G 100g"
    assert _group_with_request(data, "Good Day biscuits")["matched_product"] == "Good Day Biscuits 120g"
    assert _group_with_request(data, "Tata Tea 100g")["matched_product"] == "Tata Tea 100g"
    assert _group_with_request(data, "sugar")["group_key"] == _group_with_request(data, "Sugar")["group_key"]
    assert _group_with_request(data, "sugar")["matched_product"] == "Sugar 1kg"
    fortune = _group_with_request(data, "Fortune Oil 1L")
    assert fortune["status"] == "out_of_stock"
    assert fortune["matched_product"] == "Fortune Oil 1L"
    print("[PASS] Common requests matched to catalogue; duplicate sugar requests grouped")

    # 10. Clear missing-vs-stock-shortage distinction in metrics and opportunities.
    assert data["missing_groups"] >= 4
    assert data["out_of_stock_groups"] >= 2
    assert data["in_stock_groups"] >= 6
    for group in data["opportunities"]:
        assert group["status"] in ("missing_from_catalog", "out_of_stock")
    opp_keys = {g["group_key"] for g in data["opportunities"]}
    assert amul_500["group_key"] in opp_keys
    assert amul_1l["group_key"] in opp_keys
    assert dettol_soap["group_key"] not in opp_keys
    assert data["estimated_lost_sales_total"] > 0
    print("[PASS] Missing products and out-of-stock catalogue items are clearly separated")

    # 11. Charts and frequency-based recommendations are DB-driven.
    assert len(data["most_requested"]) > 0
    assert data["most_requested"][0]["request_count"] == max(
        g["request_count"] for g in data["groups"]
    )
    assert len(data["demand_trend"]) == 14
    assert sum(point["count"] for point in data["demand_trend"]) == expected_requests
    assert len(data["recommendations"]) >= 2
    rec_text = " ".join(data["recommendations"]).lower()
    assert "restock" in rec_text or "adding" in rec_text
    assert any(g["needs_review"] for g in data["groups"]), "Expected uncertain matches flagged for review"
    print("[PASS] Most-requested chart, 14-day trend and frequency-based recommendations populated")

    # 12. Existing Unmet Demand API still works and now has explicit buckets.
    unmet = client.get("/api/unmet")
    assert unmet.status_code == 200, unmet.text
    unmet_data = unmet.json()
    assert set(["not_in_catalog", "out_of_stock"]).issubset(unmet_data.keys())
    assert "in_stock" in unmet_data
    oats_legacy = next(g for g in unmet_data["not_in_catalog"] if "oat" in g["name"].lower())
    assert oats_legacy["count"] == 3
    assert any(g.get("product_id") == "P107" for g in unmet_data["out_of_stock"])
    assert any(g.get("product_id") == "P116" for g in unmet_data["in_stock"])
    print("[PASS] Existing /api/unmet preserved with not_in_catalog, out_of_stock and in_stock buckets")

    # 13. Manual correction for uncertain match, then reset.
    override = client.post("/api/demand/override", json={
        "group_key": mother["group_key"],
        "sample_text": "Mother Dairy milk 1L",
        "action": "match",
        "product_id": "P107",
    })
    assert override.status_code == 200, override.text
    after_override = client.get("/api/demand-intelligence").json()
    mother_after = next(g for g in after_override["groups"] if g["group_key"] == mother["group_key"])
    assert mother_after["manual_override"] is True
    assert mother_after["matched_product"] == "Amul Taaza Milk 1L"
    assert mother_after["status"] == "out_of_stock"
    assert mother_after["needs_review"] is False

    force_missing = client.post("/api/demand/override", json={
        "group_key": dettol_soap["group_key"],
        "sample_text": "Dettol soap",
        "action": "missing",
    })
    assert force_missing.status_code == 200, force_missing.text
    after_missing = client.get("/api/demand-intelligence").json()
    soap_after = next(g for g in after_missing["groups"] if g["group_key"] == dettol_soap["group_key"])
    assert soap_after["status"] == "missing_from_catalog"
    assert soap_after["manual_override"] is True
    assert soap_after["matched_product"] is None

    reset = client.post("/api/demand/override", json={"group_key": mother["group_key"], "action": "clear"})
    assert reset.status_code == 200, reset.text
    reset_soap = client.post("/api/demand/override", json={"group_key": dettol_soap["group_key"], "action": "clear"})
    assert reset_soap.status_code == 200, reset_soap.text
    restored = client.get("/api/demand-intelligence").json()
    mother_restored = next(g for g in restored["groups"] if g["group_key"] == mother["group_key"])
    soap_restored = next(g for g in restored["groups"] if g["group_key"] == dettol_soap["group_key"])
    assert mother_restored["manual_override"] is False and mother_restored["status"] == "missing_from_catalog"
    assert soap_restored["manual_override"] is False and soap_restored["status"] == "in_stock"

    bad = client.post("/api/demand/override", json={
        "group_key": mother["group_key"], "action": "match", "product_id": "NOPE"
    })
    assert bad.status_code == 404
    print("[PASS] Manual match corrections (match / mark missing / reset) applied and validated")

    # 14. Adding a new request refreshes the analysis immediately.
    add_res = client.post("/api/unmet", json={"text": "Amul milk 1 litre", "qty": 2})
    assert add_res.status_code == 200, add_res.text
    refreshed = client.get("/api/demand-intelligence").json()
    refreshed_group = next(g for g in refreshed["groups"] if g["group_key"] == amul_1l["group_key"])
    assert refreshed["total_requests"] == expected_requests + 1
    assert refreshed["total_quantity"] == expected_quantity + 2
    assert refreshed_group["request_count"] == amul_1l["request_count"] + 1
    assert refreshed_group["total_qty"] == amul_1l["total_qty"] + 2
    assert sum(point["count"] for point in refreshed["demand_trend"]) == expected_requests + 1
    print("[PASS] New request immediately refreshes demand totals, groups and trend")

    # 15. Business-friendly UI check: no NLP/ML jargon in the customer facing page.
    html = open("static/index.html", "r", encoding="utf-8").read().lower()
    js = open("static/app.js", "r", encoding="utf-8").read().lower()
    for term in ("sentence-bert", "sentence transformer", "embedding", "cosine similarity",
                 "agglomerative", "nlp", "k-means"):
        assert term not in html, f"Technical term leaked into index.html: {term}"
        assert term not in js, f"Technical term leaked into app.js: {term}"
    assert 'id="view-demand"' in html
    assert "customer demand intelligence" in html
    assert "ranked stocking opportunities" in html
    print("[PASS] Customer Demand Intelligence page and friendly labels verified")

    print("============================================================")
    print("ALL CUSTOMER DEMAND INTELLIGENCE TESTS PASSED")
    print("============================================================")


if __name__ == "__main__":
    test_customer_demand_intelligence()
