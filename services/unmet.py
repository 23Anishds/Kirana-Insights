"""Unmet demand grouping for the existing Unmet Demand page.

Delegates to the Customer Demand Intelligence service so both pages share the
same labels, catalogue matching and manual corrections, then keeps the legacy
``not_in_catalog`` / ``out_of_stock`` API shape while also exposing an
``in_stock`` bucket for matched requests that are currently available.
"""
from typing import Any, Dict, List, Optional

from services.demand_intelligence import (
    STATUS_IN,
    STATUS_MISSING,
    STATUS_OUT,
    get_demand_intelligence,
)


def _legacy_item(group: Dict[str, Any]) -> Dict[str, Any]:
    status = group.get("status")
    item: Dict[str, Any] = {
        "group_key": group.get("group_key"),
        "name": group.get("name"),
        "count": group.get("count", group.get("total_qty", 0)),
        "request_count": group.get("request_count", 0),
        "total_qty": group.get("total_qty", 0),
        "category": group.get("category"),
        "estimated_lost_sales": group.get("estimated_lost_sales", 0.0),
        "note": group.get("note", ""),
        "confidence": group.get("confidence"),
        "needs_review": bool(group.get("needs_review")),
        "manual_override": bool(group.get("manual_override")),
        "matched_product": group.get("matched_product"),
        "product_id": group.get("product_id"),
        "stock": group.get("stock"),
        "selling_price": group.get("selling_price"),
        "estimated_price": group.get("estimated_price"),
    }
    if status in (STATUS_OUT, STATUS_IN):
        item["matched_product"] = group.get("matched_product")
        item["product_id"] = group.get("product_id")
        item["stock"] = group.get("stock")
        item["selling_price"] = group.get("selling_price")
        item["category"] = group.get("category")
    return item


def get_ranked_unmet_groups() -> Dict[str, List[Dict[str, Any]]]:
    """Returns grouped unmet requests split into catalogue buckets.

    - ``not_in_catalog``: no suitable catalogue match (missing product/variant)
    - ``out_of_stock``: matched catalogue product with zero live stock
    - ``in_stock``: matched catalogue product currently available on shelf
    """
    data = get_demand_intelligence()
    not_in_catalog: List[Dict[str, Any]] = []
    out_of_stock: List[Dict[str, Any]] = []
    in_stock: List[Dict[str, Any]] = []

    for group in data.get("groups", []):
        status: Optional[str] = group.get("status")
        item = _legacy_item(group)
        if status == STATUS_MISSING:
            not_in_catalog.append(item)
        elif status == STATUS_OUT:
            out_of_stock.append(item)
        elif status == STATUS_IN:
            in_stock.append(item)

    sort_key = lambda item: (
        -int(item.get("count", 0)),
        -int(item.get("request_count", 0)),
        str(item.get("name", "")).lower(),
    )
    not_in_catalog.sort(key=sort_key)
    out_of_stock.sort(key=sort_key)
    in_stock.sort(key=sort_key)

    return {
        "not_in_catalog": not_in_catalog,
        "out_of_stock": out_of_stock,
        "in_stock": in_stock,
        "total_unmet_count": data.get("total_quantity", 0),
        "total_requests": data.get("total_requests", 0),
        "total_groups": data.get("total_groups", 0),
    }
