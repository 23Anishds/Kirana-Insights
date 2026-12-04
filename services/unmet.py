"""Unmet demand processing and fuzzy grouping service.
Groups unstocked or missed customer requests using difflib and estimates lost revenue.
"""
import difflib
from typing import List, Dict, Any
from db import get_unmet_requests, get_all_products, get_live_stock


def get_ranked_unmet_groups() -> Dict[str, List[Dict[str, Any]]]:
    """Retrieves all unmet requests, fuzzy-groups them, calculates counts & lost sales,
    and splits them into 'not_in_catalog' and 'out_of_stock'.
    """
    raw_requests = get_unmet_requests()
    products = get_all_products()
    live_stocks = get_live_stock()

    # Precalculate average prices per category and overall
    cat_prices = {}
    cat_counts = {}
    total_price = 0.0
    for p in products:
        cat = p["category"]
        sp = p["selling_price"]
        cat_prices[cat] = cat_prices.get(cat, 0.0) + sp
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        total_price += sp

    avg_cat_price = {cat: cat_prices[cat] / cat_counts[cat] for cat in cat_prices}
    overall_avg_price = total_price / max(len(products), 1)

    # Fuzzy group unmet requests
    groups = []  # List of {canonical_name, total_qty, requests: [...]}
    for req in raw_requests:
        text = req["raw_text"].strip()
        norm = req["normalized_text"].strip()
        qty = int(req.get("qty", 1))

        matched_group = None
        for grp in groups:
            sim = difflib.SequenceMatcher(None, norm, grp["canonical_norm"]).ratio()
            if sim >= 0.72:
                matched_group = grp
                break

        if matched_group:
            matched_group["total_qty"] += qty
            matched_group["requests"].append(req)
        else:
            # First occurrence becomes canonical title
            groups.append({
                "canonical_name": text.capitalize(),
                "canonical_norm": norm,
                "total_qty": qty,
                "requests": [req]
            })

    not_in_catalog = []
    out_of_stock = []

    for grp in groups:
        name = grp["canonical_name"]
        norm = grp["canonical_norm"]
        count = grp["total_qty"]

        # Check if matches any existing product in catalog
        best_prod = None
        best_sim = 0.0
        for p in products:
            p_norm = p["name"].lower()
            sim = difflib.SequenceMatcher(None, norm, p_norm).ratio()
            # Also check if text is a substring or word match
            if norm in p_norm or p_norm in norm:
                sim = max(sim, 0.85)
            if sim > best_sim:
                best_sim = sim
                best_prod = p

        if best_prod and best_sim >= 0.70:
            stock = live_stocks.get(best_prod["product_id"], best_prod["stock"])
            lost_sales = round(count * best_prod["selling_price"], 2)
            item_data = {
                "name": name,
                "matched_product": best_prod["name"],
                "product_id": best_prod["product_id"],
                "count": count,
                "stock": stock,
                "category": best_prod["category"],
                "selling_price": best_prod["selling_price"],
                "estimated_lost_sales": lost_sales,
                "note": f"In catalog: Current stock is {stock}"
            }
            if stock <= 0:
                out_of_stock.append(item_data)
            else:
                # If matched product is in stock, still classify under out_of_stock tab if customer requested it
                out_of_stock.append(item_data)
        else:
            # Not in catalog
            # Try to guess category or use overall average price
            matched_cat = "General"
            for cat in avg_cat_price.keys():
                if cat.lower() in norm:
                    matched_cat = cat
                    break
            unit_price = avg_cat_price.get(matched_cat, overall_avg_price)
            lost_sales = round(count * unit_price, 2)
            not_in_catalog.append({
                "name": name,
                "count": count,
                "category": matched_cat,
                "estimated_price": round(unit_price, 2),
                "estimated_lost_sales": lost_sales,
                "note": "Item not in shop inventory"
            })

    # Sort groups by count descending
    not_in_catalog.sort(key=lambda x: x["count"], reverse=True)
    out_of_stock.sort(key=lambda x: x["count"], reverse=True)

    return {
        "not_in_catalog": not_in_catalog,
        "out_of_stock": out_of_stock,
        "total_unmet_count": sum(g["total_qty"] for g in groups)
    }
