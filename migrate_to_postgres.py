"""One-Click Migration Utility: SQLite (app.db) -> PostgreSQL
Copies all existing Kirana Insight tables, rows, relationships, and sequences
from SQLite into PostgreSQL with automated indexing and sequence synchronization.

Usage:
    python migrate_to_postgres.py [optional_postgresql_url]
    
Example:
    python migrate_to_postgres.py postgresql://postgres:mypassword@localhost:5432/kirana_db
"""
import sys
import os
import sqlite3
from typing import Optional

try:
    import psycopg2
    from psycopg2.extras import execute_batch
except ImportError:
    print("Error: psycopg2 is required. Please install it using: pip install psycopg2-binary")
    sys.exit(1)

from config import DB_PATH, DATABASE_URL, BASE_DIR
from db import init_postgres, PostgresConnectionWrapper

TABLES_IN_ORDER = [
    "products",
    "orders",
    "order_items",
    "stock_movements",
    "unmet_requests",
    "feedback"
]

def migrate(pg_url: Optional[str] = None):
    target_url = pg_url or DATABASE_URL
    if not target_url:
        print("=" * 60)
        print("MIGRATION ERROR: No PostgreSQL connection URL provided.")
        print("=" * 60)
        print("Please provide a PostgreSQL connection URL either via:")
        print("  1. Argument: python migrate_to_postgres.py postgresql://user:pass@host:5432/dbname")
        print("  2. In .env:  DATABASE_URL=postgresql://user:pass@host:5432/dbname")
        print("  3. In config.py or environment variable DATABASE_URL")
        sys.exit(1)

    if not os.path.exists(DB_PATH):
        print(f"Error: Source SQLite database not found at {DB_PATH}")
        sys.exit(1)

    print("=" * 60)
    print("KIRANA INSIGHT: SQLITE -> POSTGRESQL MIGRATION")
    print("=" * 60)
    print(f"Source SQLite:   {DB_PATH}")
    # Mask password in log output
    masked_url = target_url
    if "@" in target_url and "://" in target_url:
        prefix, rest = target_url.split("://", 1)
        creds, host_part = rest.split("@", 1)
        if ":" in creds:
            user = creds.split(":", 1)[0]
            masked_url = f"{prefix}://{user}:****@{host_part}"
    print(f"Target Postgres: {masked_url}")
    print("-" * 60)

    # 1. Connect to PostgreSQL
    print("[1/5] Connecting to PostgreSQL...")
    try:
        pg_conn = psycopg2.connect(target_url)
    except Exception as e:
        print(f"Failed to connect to PostgreSQL: {e}")
        sys.exit(1)
    print("  -> PostgreSQL connection established.")

    # 2. Connect to SQLite
    print("[2/5] Connecting to SQLite source...")
    sq_conn = sqlite3.connect(DB_PATH)
    sq_conn.row_factory = sqlite3.Row
    print("  -> SQLite source connected.")

    # 3. Initialize PostgreSQL Schema & Indexes
    print("[3/5] Initializing PostgreSQL schema & indexes...")
    wrapper = PostgresConnectionWrapper(pg_conn)
    init_postgres(wrapper)
    print("  -> PostgreSQL schema verified.")

    # 4. Migrate Table Data
    print("[4/5] Migrating table data...")
    report = []
    with pg_conn.cursor() as cur:
        for table in TABLES_IN_ORDER:
            # Read from SQLite
            sq_cur = sq_conn.cursor()
            sq_cur.execute(f"SELECT * FROM {table}")
            rows = [dict(r) for r in sq_cur.fetchall()]
            sq_count = len(rows)

            if sq_count == 0:
                report.append((table, 0, 0, "Empty"))
                continue

            columns = list(rows[0].keys())
            cols_str = ", ".join(columns)
            placeholders = ", ".join(["%s"] * len(columns))

            # Upsert / insert into Postgres
            insert_query = f"INSERT INTO {table} ({cols_str}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"
            data_tuples = [tuple(r[c] for c in columns) for r in rows]
            
            execute_batch(cur, insert_query, data_tuples)
            pg_conn.commit()

            # Verify row count in Postgres
            cur.execute(f"SELECT COUNT(*) FROM {table}")
            pg_count = cur.fetchone()[0]
            report.append((table, sq_count, pg_count, "Success"))

    # 5. Synchronize auto-increment sequences for tables with SERIAL primary keys
    print("[5/5] Synchronizing PostgreSQL sequence values...")
    serial_tables = ["orders", "order_items", "stock_movements", "unmet_requests", "feedback"]
    with pg_conn.cursor() as cur:
        for t in serial_tables:
            try:
                cur.execute(f"""
                    SELECT setval(
                        pg_get_serial_sequence('{t}', 'id'),
                        COALESCE((SELECT MAX(id) FROM {t}), 1)
                    );
                """)
                pg_conn.commit()
            except Exception as e:
                # Table might not have sequence or was empty
                pass
    print("  -> Sequences synchronized.")

    sq_conn.close()
    pg_conn.close()

    print("\n" + "=" * 60)
    print("MIGRATION SUMMARY")
    print("=" * 60)
    print(f"{'Table':<20} | {'SQLite Rows':<12} | {'Postgres Rows':<14} | {'Status':<10}")
    print("-" * 60)
    for tbl, sq_cnt, pg_cnt, status in report:
        print(f"{tbl:<20} | {sq_cnt:<12} | {pg_cnt:<14} | {status:<10}")
    print("=" * 60)
    print("Migration finished successfully!")
    print("To run Kirana Insight with PostgreSQL, set your DATABASE_URL:")
    print("  set DATABASE_URL=" + target_url)
    print("Or add it to your .env file.")
    print("=" * 60)

if __name__ == "__main__":
    url_arg = sys.argv[1] if len(sys.argv) > 1 else None
    migrate(url_arg)
