"""Rebuild sales aggregates and product features from existing transactions.

Usage:
    python rebuild_features.py
    python rebuild_features.py --as-of 2026-12-17

Safe to run any number of times: rows are replaced inside one transaction, so
no duplicate sales_daily or product_features records are created.
"""
import argparse
import json

from db import init_db
from services.features import rebuild_all


def main():
    parser = argparse.ArgumentParser(
        description="Rebuild sales_daily aggregates and product_features from database transactions."
    )
    parser.add_argument(
        "--as-of",
        dest="as_of",
        default=None,
        help="Optional reference date (YYYY-MM-DD); defaults to today's UTC date.",
    )
    args = parser.parse_args()

    init_db()
    result = rebuild_all(as_of_date=args.as_of)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
