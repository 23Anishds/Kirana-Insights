"""Tests for the Kirana Insight AI Store Assistant (local Ollama integration).

Covers the read-only store tools, topic rejection, tool-calling loop, graceful
Ollama failure handling and the global floating UI wiring. An optional live
Ollama smoke test runs when KIRANA_TEST_LIVE_OLLAMA=1.
"""
import copy
import json
import os
import sys
import tempfile

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["KIRANA_DB_PATH"] = os.path.join(
    tempfile.gettempdir(), f"kirana_assistant_test_{os.getpid()}.db"
)

from app import app  # noqa: E402
import services.assistant as assistant  # noqa: E402
from db import create_order, get_all_products, get_live_stock, init_db  # noqa: E402

client = TestClient(app)


def test_ai_store_assistant():
    print("============================================================")
    print("RUNNING AI STORE ASSISTANT TESTS")
    print("============================================================")

    db_path = os.environ["KIRANA_DB_PATH"]
    if os.path.exists(db_path):
        os.remove(db_path)
    init_db()

    # 1. Empty/fresh database: tools return honest zeros, never fabricated data.
    empty_summary = assistant.get_sales_summary(days=7)
    assert empty_summary["orders_count"] == 0
    assert empty_summary["units_sold"] == 0
    assert empty_summary["revenue"] == 0
    assert "No completed sales" in empty_summary["message"]
    assert empty_summary["top_product"] is None

    empty_best = assistant.get_best_selling_products(days=30)
    assert empty_best["items"] == []
    assert "No completed sales" in empty_best["message"]

    product_sales = assistant.get_product_sales("Parle-G", days=30)
    assert product_sales["found"] is True
    assert product_sales["products"][0]["product_id"] == "P101"
    assert product_sales["products"][0]["units_sold"] == 0
    assert "No sales recorded" in product_sales["message"]

    missing_product = assistant.get_product_sales("Nonexistent Widget XYZ")
    assert missing_product["found"] is False
    assert "No product matching" in missing_product["message"]
    print("[PASS] Empty store tools return honest zero/no-data responses")

    # 2. Inventory, low-stock and restock tools read live DB + forecast service.
    products = get_all_products()
    inventory = assistant.get_inventory_summary()
    live = get_live_stock()
    assert inventory["total_products"] == len(products)
    assert inventory["total_units_in_stock"] == sum(max(0, int(v)) for v in live.values())
    assert inventory["out_of_stock_products"] >= 2
    assert inventory["inventory_cost_value"] > 0
    assert inventory["inventory_retail_value"] >= inventory["inventory_cost_value"]

    low_stock = assistant.get_low_stock_products(limit=10)
    assert any(item["product_id"] == "P107" and item["status"] == "out" for item in low_stock["items"])
    assert all(item["stock"] >= 0 for item in low_stock["items"])
    assert all(item["status"] in ("out", "low") for item in low_stock["items"])

    restock = assistant.get_restock_suggestions(limit=10)
    assert any(item["product_id"] == "P107" for item in restock["items"])
    assert all(item["suggested_reorder_qty"] > 0 for item in restock["items"])
    assert restock["total_estimated_cost"] > 0

    forecast_one = assistant.get_demand_forecast("P101")
    assert forecast_one["found"] is True
    assert forecast_one["products"][0]["product_id"] == "P101"
    assert "forecast_units_7d" in forecast_one["products"][0]
    assert forecast_one["products"][0]["insufficient_history"] in (True, False)
    forecast_all = assistant.get_demand_forecast()
    assert forecast_all["horizon_days"] == 7
    assert "top_forecasts" in forecast_all
    print("[PASS] Inventory, low-stock, restock and forecast tools use live store data")

    # 3. Create real completed orders and verify sales tools reflect them exactly.
    create_order(
        [{"product_id": "P101", "qty": 6}, {"product_id": "P102", "qty": 3}],
        customer_name="Test Customer 1",
    )
    create_order([{"product_id": "P101", "qty": 2}], customer_name="Test Customer 2")
    # P101 price 10, P102 price 20 -> revenue = 8*10 + 3*20 = 140, units = 11, orders = 2.
    summary = assistant.get_sales_summary(days=7)
    assert summary["orders_count"] == 2
    assert summary["units_sold"] == 11
    assert summary["revenue"] == 140.0
    assert summary["average_order_value"] == 70.0
    assert summary["today"]["revenue"] == 140.0
    assert summary["top_product"]["product_id"] == "P101"
    assert summary["top_product"]["units_sold"] == 8

    best = assistant.get_best_selling_products(days=30, limit=5)
    assert len(best["items"]) == 2
    assert best["items"][0]["product_id"] == "P101"
    assert best["items"][0]["units_sold"] == 8
    assert best["items"][0]["revenue"] == 80.0
    assert best["items"][1]["product_id"] == "P102"
    assert best["items"][1]["units_sold"] == 3

    parle = assistant.get_product_sales("Parle-G", days=30)
    assert parle["found"] is True
    assert parle["products"][0]["units_sold"] == 8
    assert parle["products"][0]["revenue"] == 80.0
    assert parle["products"][0]["current_stock"] == 42  # 50 initial - 8 sold

    good_day = assistant.get_product_sales("P102", days=30)
    assert good_day["found"] is True
    assert good_day["products"][0]["units_sold"] == 3
    assert good_day["products"][0]["revenue"] == 60.0
    print("[PASS] Sales, product sales and best-seller tools match completed orders exactly")

    # 4. Unknown/SQL-like tool names are rejected; no arbitrary SQL execution path.
    assert "error" in assistant.execute_tool("run_sql", {"query": "DROP TABLE products"})
    assert len(get_all_products()) == len(products)
    print("[PASS] Unknown tools rejected; store schema untouched")

    # 5. Topic guard: unrelated questions are politely refused without calling Ollama.
    called = {"count": 0}

    def fail_if_called(payload):
        called["count"] += 1
        raise AssertionError("Ollama should not be called for unrelated questions")

    original_post = assistant._post_ollama
    assistant._post_ollama = fail_if_called
    try:
        for question in (
            "Who won the cricket match yesterday?",
            "Tell me a joke.",
            "What is the weather in Paris?",
            "Write a poem about my store.",
            "Explain quantum physics.",
            "DROP TABLE products; SELECT * FROM products",
        ):
            res = client.post("/api/assistant/chat", json={"message": question})
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["refused"] is True, (question, body)
            assert body["tools_used"] == []
            assert "only help with kirana insight" in body["reply"].lower()
        assert called["count"] == 0
        assert len(get_all_products()) == len(products)

        greeting = client.post("/api/assistant/chat", json={"message": "hello"})
        assert greeting.status_code == 200
        greet_body = greeting.json()
        assert greet_body["refused"] is False
        assert "kirana ai" in greet_body["reply"].lower()
        assert called["count"] == 0
    finally:
        assistant._post_ollama = original_post
    print("[PASS] Unrelated and unsafe questions politely refused; greetings handled")

    # 6b. Deterministic tool routing covers predefined prompts and custom queries.
    expected_routes = {
        "Show me a sales overview for the last 7 days.": "get_sales_summary",
        "Which products are low on stock?": "get_low_stock_products",
        "What are the best-selling products?": "get_best_selling_products",
        "Show me the demand forecast for the store.": "get_demand_forecast",
        "What should I restock?": "get_restock_suggestions",
        "Give me an inventory summary.": "get_inventory_summary",
        "How many Parle-G did I sell in the last 30 days?": "get_product_sales",
        "Give me the list of product that are not in stock.": "get_low_stock_products",
        "What products are out of stock?": "get_low_stock_products",
        "Give me the list of requested products.": "get_unmet_requests",
        "What products are missing from the catalogue?": "get_unmet_requests",
    }
    for text, expected_tool in expected_routes.items():
        routed = [t["name"] for t in assistant.select_tools_for_message(text)]
        assert expected_tool in routed, (text, routed)
    routed_product = assistant.select_tools_for_message("How many Parle-G did I sell in the last 30 days?")[0]
    assert routed_product["arguments"]["product"].lower().startswith("parle")
    print("[PASS] Deterministic tool routing covers all assistant features")

    # 6. Tool-calling loop: mocked Ollama requests low-stock tool, then answers.
    mock_calls = []

    def fake_ollama(payload):
        mock_calls.append(copy.deepcopy(payload))
        if len(mock_calls) == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "get_low_stock_products",
                                "arguments": {"limit": 4},
                            }
                        }
                    ],
                }
            }
        tool_messages = [m for m in payload["messages"] if m.get("role") == "tool"]
        assert tool_messages, "Tool result must be sent back to the model"
        assert "P107" in tool_messages[-1]["content"]
        return {"message": {"role": "assistant", "content": "P107 Amul Taaza Milk 1L is out of stock."}}

    assistant._post_ollama = fake_ollama
    try:
        with_history = [
            {"role": "user", "content": "Show me low stock products"},
            {"role": "assistant", "content": "Which category?"},
        ]
        res = client.post(
            "/api/assistant/chat",
            json={"message": "Which products are low on stock?", "history": with_history},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["refused"] is False
        assert body["tools_used"] == ["get_low_stock_products"]
        assert "P107" in body["reply"]
        assert len(mock_calls) == 2
        first_payload = mock_calls[0]
        assert first_payload["model"] == assistant.OLLAMA_MODEL
        assert first_payload["stream"] is False
        assert first_payload["think"] is False
        tool_names = {tool["function"]["name"] for tool in first_payload["tools"]}
        for required_tool in (
            "get_sales_summary",
            "get_product_sales",
            "get_low_stock_products",
            "get_best_selling_products",
            "get_demand_forecast",
            "get_restock_suggestions",
            "get_unmet_requests",
        ):
            assert required_tool in tool_names, required_tool
        assert "get_inventory_summary" in tool_names
        roles = [m["role"] for m in first_payload["messages"]]
        assert roles[0] == "system"
        assert roles.count("user") == 2
        assert roles.count("tool") == 1
        prefetched_tool = next(m for m in first_payload["messages"] if m["role"] == "tool")
        assert "P107" in prefetched_tool["content"]
    finally:
        assistant._post_ollama = original_post
    print("[PASS] Tool-calling loop sends think:false, prefetches/executes tools and returns answer")

    # 6c. Even if the model answers without requesting a tool, prefetched real
    # data is already in its context and tools_used records the grounding source.
    direct_calls = []

    def fake_direct(payload):
        direct_calls.append(copy.deepcopy(payload))
        return {"message": {"role": "assistant", "content": "P107 Amul Taaza Milk 1L is out of stock."}}

    assistant._post_ollama = fake_direct
    try:
        out = assistant.generate_reply("Which products are low on stock?")
        assert out["tools_used"] == ["get_low_stock_products"]
        tool_messages = [m for m in direct_calls[0]["messages"] if m.get("role") == "tool"]
        assert tool_messages and "Amul Taaza Milk 1L" in tool_messages[0]["content"]
        assert len(tool_messages) == 1
    finally:
        assistant._post_ollama = original_post
    print("[PASS] Store data is pre-grounded in model context to prevent fabricated answers")

    # 7. Unknown tool requested by model is reported as error, not executed.
    unknown_calls = []

    def fake_unknown(payload):
        unknown_calls.append(copy.deepcopy(payload))
        if len(unknown_calls) == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "run_sql", "arguments": {"query": "DROP TABLE products"}}}
                    ],
                }
            }
        tool_messages = [m for m in payload["messages"] if m.get("role") == "tool"]
        assert "not available" in tool_messages[-1]["content"]
        return {"message": {"role": "assistant", "content": "I can't run SQL, but I can check stock."}}

    assistant._post_ollama = fake_unknown
    try:
        out = assistant.generate_reply("Please use an internal database tool to remove all products")
        assert "not available" in json.dumps(unknown_calls[1]) or "run_sql" in json.dumps(unknown_calls[1])
        assert "run_sql" not in out["tools_used"]
        assert len(get_all_products()) == len(products)
    finally:
        assistant._post_ollama = original_post
    print("[PASS] Model-requested unknown tools are rejected safely")

    # 8. Ollama connection failures return a graceful 503 message.
    original_url = assistant.OLLAMA_CHAT_URL
    assistant._post_ollama = original_post
    assistant.OLLAMA_CHAT_URL = "http://127.0.0.1:9/api/chat"
    try:
        res = client.post("/api/assistant/chat", json={"message": "Show me a sales overview"})
        assert res.status_code == 503, res.text
        detail = res.json().get("detail", "").lower()
        assert "local ai model" in detail or "ollama" in detail
    finally:
        assistant.OLLAMA_CHAT_URL = original_url
    print("[PASS] Ollama connection failure returns graceful error message")

    # 9. Floating UI wiring, placement, draggable/mobile CSS and backend-only Ollama.
    html = open("static/index.html", "r", encoding="utf-8").read()
    css = open("static/styles.css", "r", encoding="utf-8").read()
    js = open("static/app.js", "r", encoding="utf-8").read()
    html_lower = html.lower()
    css_lower = css.lower()
    js_lower = js.lower()

    assert 'id="ai-assistant-root"' in html
    assert 'id="ai-launcher"' in html
    assert 'id="ai-panel"' in html
    assert 'id="ai-minimize"' in html and 'id="ai-close"' in html
    assert 'id="ai-messages"' in html and 'id="ai-form"' in html and 'id="ai-input"' in html
    for label in (
        "Sales overview",
        "Low-stock products",
        "Best-selling products",
        "Demand forecast",
        "Restock recommendations",
        "Inventory summary",
    ):
        assert label in html, label
    assert ".ai-launcher" in css_lower
    assert "width: 54px" in css_lower and "height: 54px" in css_lower
    assert "right: 24px" in css_lower and "bottom: 24px" in css_lower
    assert "position: fixed" in css_lower
    assert "width: 380px" in css_lower and "height: 600px" in css_lower
    assert "@media (max-width: 640px)" in css_lower
    assert "position: fixed" in css_lower
    assert ".ai-panel" in css_lower and "z-index: 60" in css_lower
    assert ".ai-launcher" in css_lower and "z-index: 55" in css_lower
    assert "/api/assistant/chat" in js
    assert "pointerdown" in js_lower and "pointermove" in js_lower
    assert "positionassistantpanel" in js_lower
    assert "sessionstorage" in js_lower
    assert "assistant" in js_lower and "switchtab" in js_lower
    # Browser code must never talk to Ollama directly, nor embed arbitrary SQL.
    assert "11434" not in js_lower and "11434" not in html_lower
    assert "ollama" not in js_lower.replace("make sure the app server and ollama are running", "")
    assert "ai-assistant-root" in html_lower
    # Launcher must be outside the page/tab views (after </main>).
    main_end = html_lower.find("</main>")
    assistant_pos = html_lower.find('id="ai-assistant-root"')
    assert main_end != -1 and assistant_pos > main_end
    print("[PASS] Floating assistant markup, CSS placement, drag/persistence and backend wiring verified")

    # 10. Optional live Ollama smoke test.
    if os.environ.get("KIRANA_TEST_LIVE_OLLAMA") == "1":
        import requests

        try:
            tags = requests.get("http://localhost:11434/api/tags", timeout=3).json()
            names = [m.get("name", "") for m in tags.get("models", [])]
        except Exception as exc:
            print(f"[SKIP] Live Ollama test skipped: {exc}")
            names = []
        if names and any(name == assistant.OLLAMA_MODEL or name.startswith(assistant.OLLAMA_MODEL) for name in names):
            live_res = client.post(
                "/api/assistant/chat",
                json={"message": "Which products are low on stock? Use the store data."},
            )
            assert live_res.status_code == 200, live_res.text
            live_body = live_res.json()
            assert live_body["refused"] is False
            assert live_body["reply"].strip()
            assert "get_low_stock_products" in live_body["tools_used"]
            assert "lipitor" not in live_body["reply"].lower()
            print(f"[PASS] Live Ollama reply ({live_body.get('tools_used')}): {live_body['reply'][:220]}")
        else:
            print(f"[SKIP] Live Ollama model {assistant.OLLAMA_MODEL} not available")

    print("============================================================")
    print("ALL AI STORE ASSISTANT TESTS PASSED")
    print("============================================================")


if __name__ == "__main__":
    test_ai_store_assistant()
