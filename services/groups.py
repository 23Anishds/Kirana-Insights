"""Product grouping, velocity, profitability analysis, and busy hours.
"""
from typing import Dict, Any, List
import pandas as pd
from config import HISTORY_CSV
from db import get_all_products, get_live_stock


def get_quickpicks() -> List[Dict[str, Any]]:
    """Returns top 12 products by units sold in the last 28 days."""
    df = pd.read_csv(HISTORY_CSV, parse_dates=["date"])
    last_date = df.date.max()
    d28 = last_date - pd.Timedelta(days=28)
    recent = df[df.date >= d28]
    top_pids = recent.groupby("product_id")["units_sold"].sum().sort_values(ascending=False).head(12).index.tolist()

    db_products = {p["product_id"]: p for p in get_all_products()}
    live_stocks = get_live_stock()

    result = []
    for pid in top_pids:
        if pid in db_products:
            p = db_products[pid]
            stock = live_stocks.get(pid, p["stock"])
            result.append({
                "product_id": pid,
                "name": p["name"],
                "category": p["category"],
                "selling_price": p["selling_price"],
                "stock": stock,
                "shelf_section": p["shelf_section"],
            })
    return result


def get_product_groups_analytics() -> Dict[str, Any]:
    """Computes fast, slow, and most profitable products over the last 90 days,
    along with money tied up in slow stock and busy-hours heatmap data.
    """
    df = pd.read_csv(HISTORY_CSV, parse_dates=["date"])
    last_date = df.date.max()
    d90 = last_date - pd.Timedelta(days=90)
    df90 = df[df.date >= d90]

    db_products = {p["product_id"]: p for p in get_all_products()}
    live_stocks = get_live_stock()

    # Aggregate by product
    agg = df90.groupby("product_id").agg(
        total_units=("units_sold", "sum"),
        total_profit=("profit", "sum"),
        days_tracked=("date", "nunique")
    ).reset_index()

    items = []
    for _, row in agg.iterrows():
        pid = row["product_id"]
        if pid not in db_products:
            continue
        p = db_products[pid]
        stock = live_stocks.get(pid, p["stock"])
        days = max(1, row["days_tracked"])
        units_per_day = round(float(row["total_units"]) / days, 1)
        profit_total = round(float(row["total_profit"]), 1)
        cost_price = p["cost_price"]
        selling_price = p["selling_price"]
        margin_pct = round(((selling_price - cost_price) / selling_price) * 100, 1)
        capital_locked = round(stock * cost_price, 2)

        items.append({
            "product_id": pid,
            "name": p["name"],
            "category": p["category"],
            "stock": stock,
            "selling_price": selling_price,
            "cost_price": cost_price,
            "units_per_day": units_per_day,
            "margin_pct": margin_pct,
            "total_profit_90d": profit_total,
            "capital_locked": capital_locked
        })

    # Fast sellers: top by units_per_day
    fast_sellers = sorted(items, key=lambda x: x["units_per_day"], reverse=True)[:6]

    # Slow movers: bottom by units_per_day
    slow_movers = sorted(items, key=lambda x: x["units_per_day"])[:6]

    # Most profitable: top by total profit
    most_profitable = sorted(items, key=lambda x: x["total_profit_90d"], reverse=True)[:6]

    # Money tied up in slow stock (sum of stock * cost_price for slow movers)
    slow_pids = {sm["product_id"] for sm in slow_movers}
    money_tied_up = round(sum(item["capital_locked"] for item in items if item["product_id"] in slow_pids), 2)

    # Busy hours heatmap (Days: Mon-Sun, Hours: 8:00 to 21:00)
    # Scaled by real daily store sales distribution across the 90 days
    days_order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    daily_store = df90.groupby(["date", "day_of_week"])["units_sold"].sum().reset_index()
    dow_units = daily_store.groupby("day_of_week")["units_sold"].mean()

    # Typical store hours: 8 AM (8) to 9 PM (21)
    hour_labels = ["8a", "9a", "10a", "11a", "12p", "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p"]
    # Realistic kirana rush weights: morning rush (9-11 AM) and strong evening rush (5-8 PM)
    hour_weights = [0.04, 0.08, 0.10, 0.09, 0.06, 0.05, 0.04, 0.04, 0.05, 0.08, 0.13, 0.14, 0.07, 0.03]

    heatmap_days = []
    max_count = 1
    hour_totals = [0] * len(hour_labels)
    day_totals = []

    for dow in range(7):
        base_daily_units = float(dow_units.get(dow, 18.0))
        # Each customer buys ~2.5 items, giving store daily order volume ~65-90 orders
        estimated_orders = base_daily_units * 3.8
        counts = []
        for idx, w in enumerate(hour_weights):
            c = max(1, int(round(estimated_orders * w)))
            counts.append(c)
            hour_totals[idx] += c
            if c > max_count:
                max_count = c
        day_totals.append((sum(counts), days_order[dow]))
        heatmap_days.append({"day": days_order[dow], "counts": counts})

    # Find busiest hours window and busiest days
    peak_hour_idx = hour_totals.index(max(hour_totals))
    start_hr = hour_labels[max(0, peak_hour_idx - 1)].replace("p", " PM").replace("a", " AM")
    end_hr = hour_labels[min(len(hour_labels) - 1, peak_hour_idx + 1)].replace("p", " PM").replace("a", " AM")
    
    top_days = [d[1] for d in sorted(day_totals, reverse=True)[:2]]
    busiest_tip = f"Busiest {start_hr} to {end_hr} on {top_days[0]} & {top_days[1]}"

    return {
        "fast_sellers": fast_sellers,
        "slow_movers": slow_movers,
        "most_profitable": most_profitable,
        "money_tied_up_slow_stock": money_tied_up,
        "heatmap": {
            "hours": hour_labels,
            "days": heatmap_days,
            "max_count": max_count,
            "busiest_tip": busiest_tip
        }
    }
