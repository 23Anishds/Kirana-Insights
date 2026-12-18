"""Database schema, seeding, and operations for Kirana Insight.
Supports PostgreSQL (for high volume, multi-user, and scalable production)
and SQLite (for zero-setup local edge/embedded deployments).
"""
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

from config import (
    DB_PATH,
    DATABASE_URL,
    DB_ENGINE,
    ORDER_UNDO_WINDOW_SECONDS
)

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
    HAS_POSTGRES = True
except ImportError:
    HAS_POSTGRES = False

INITIAL_PRODUCTS = [
    {"product_id": "P101", "name": "Parle-G 100g", "category": "Biscuits", "shelf_section": "counter", "selling_price": 10.0, "cost_price": 8.0, "stock": 50, "lead_days": 2},
    {"product_id": "P102", "name": "Good Day Biscuits 120g", "category": "Biscuits", "shelf_section": "counter", "selling_price": 20.0, "cost_price": 18.0, "stock": 26, "lead_days": 2},
    {"product_id": "P103", "name": "Maggi 2-Minute Noodles", "category": "Instant Food", "shelf_section": "counter", "selling_price": 14.0, "cost_price": 12.0, "stock": 28, "lead_days": 2},
    {"product_id": "P104", "name": "Haldiram Bhujia 150g", "category": "Snacks", "shelf_section": "counter", "selling_price": 20.0, "cost_price": 16.0, "stock": 16, "lead_days": 2},
    {"product_id": "P105", "name": "Lay's Classic Salted 50g", "category": "Snacks", "shelf_section": "counter", "selling_price": 10.0, "cost_price": 8.0, "stock": 32, "lead_days": 2},
    {"product_id": "P106", "name": "Milk Bread 400g", "category": "Bakery", "shelf_section": "counter", "selling_price": 40.0, "cost_price": 35.0, "stock": 2, "lead_days": 1},
    {"product_id": "P107", "name": "Amul Taaza Milk 1L", "category": "Dairy", "shelf_section": "aisle", "selling_price": 56.0, "cost_price": 50.0, "stock": 0, "lead_days": 1},
    {"product_id": "P108", "name": "Amul Dahi 400g", "category": "Dairy", "shelf_section": "aisle", "selling_price": 27.0, "cost_price": 24.0, "stock": 52, "lead_days": 1},
    {"product_id": "P109", "name": "Amul Paneer 200g", "category": "Dairy", "shelf_section": "aisle", "selling_price": 45.0, "cost_price": 38.0, "stock": 6, "lead_days": 1},
    {"product_id": "P110", "name": "Basmati Rice 1kg", "category": "Staples", "shelf_section": "aisle", "selling_price": 110.0, "cost_price": 95.0, "stock": 4, "lead_days": 3},
    {"product_id": "P111", "name": "Sugar 1kg", "category": "Staples", "shelf_section": "aisle", "selling_price": 46.0, "cost_price": 40.0, "stock": 12, "lead_days": 2},
    {"product_id": "P112", "name": "Toor Dal 500g", "category": "Staples", "shelf_section": "aisle", "selling_price": 58.0, "cost_price": 48.0, "stock": 23, "lead_days": 3},
    {"product_id": "P113", "name": "Aashirvaad Atta 1kg", "category": "Staples", "shelf_section": "aisle", "selling_price": 45.0, "cost_price": 38.0, "stock": 3, "lead_days": 2},
    {"product_id": "P114", "name": "Fortune Oil 1L", "category": "Staples", "shelf_section": "aisle", "selling_price": 140.0, "cost_price": 120.0, "stock": 0, "lead_days": 3},
    {"product_id": "P115", "name": "Basmati Rice 5kg", "category": "Staples", "shelf_section": "backroom", "selling_price": 150.0, "cost_price": 130.0, "stock": 9, "lead_days": 3},
    {"product_id": "P116", "name": "Dettol Soap 75g", "category": "Personal Care", "shelf_section": "counter", "selling_price": 38.0, "cost_price": 30.0, "stock": 16, "lead_days": 3},
    {"product_id": "P117", "name": "Clinic Plus Sachet", "category": "Personal Care", "shelf_section": "counter", "selling_price": 2.0, "cost_price": 1.5, "stock": 53, "lead_days": 2},
    {"product_id": "P118", "name": "Tata Tea 100g", "category": "Beverages", "shelf_section": "counter", "selling_price": 20.0, "cost_price": 16.0, "stock": 29, "lead_days": 2},
]


# ---------------------------------------------------------------- Barcode helpers
def ean13_check_digit(body12: str) -> str:
    """Returns the EAN-13 check digit for a 12-digit body."""
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body12))
    return str((10 - total % 10) % 10)


def make_test_ean13(sequence: int) -> str:
    """Builds a valid, deterministic EAN-13 code using the India GS1 prefix (890)."""
    body = "890" + f"{int(sequence) % 10**9:09d}"
    return body + ean13_check_digit(body)


def default_barcode_for(product_id: str) -> str:
    """Deterministic demo barcode derived from a product id such as P101."""
    match = re.search(r"(\d+)$", str(product_id))
    sequence = int(match.group(1)) if match else 0
    if sequence <= 0:
        sequence = sum(ord(c) for c in str(product_id)) + 1000
    return make_test_ean13(sequence)


def migrate_barcode_schema(conn=None):
    """Adds products.barcode on existing databases and backfills demo barcodes.

    Safe to call repeatedly: the column and partial unique index are created only
    when missing, and only products with an empty barcode are filled in.
    """
    close_when_done = False
    if conn is None:
        conn = get_db()
        close_when_done = True

    try:
        with conn:
            cur = conn.cursor()
            if DB_ENGINE == "postgresql":
                cur.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'products'"
                )
                columns = {row[0] for row in cur.fetchall()}
            else:
                cur.execute("PRAGMA table_info(products)")
                # PRAGMA rows are (cid, name, type, notnull, default, pk)
                columns = {row[1] for row in cur.fetchall()}
            if "barcode" not in columns:
                if DB_ENGINE == "postgresql":
                    conn.execute("ALTER TABLE products ADD COLUMN barcode VARCHAR(64)")
                else:
                    conn.execute("ALTER TABLE products ADD COLUMN barcode TEXT")

            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_products_barcode "
                "ON products(barcode) WHERE barcode IS NOT NULL"
            )

            cur.execute("SELECT barcode FROM products WHERE barcode IS NOT NULL AND barcode != ''")
            used = {row[0] for row in cur.fetchall()}
            cur.execute("SELECT product_id FROM products WHERE barcode IS NULL OR barcode = '' ORDER BY product_id")
            pending = [row[0] for row in cur.fetchall()]

            for index, product_id in enumerate(pending):
                candidate = default_barcode_for(product_id)
                bump = 0
                while candidate in used:
                    bump += 1
                    candidate = make_test_ean13(900000000 + index + bump)
                cur.execute("UPDATE products SET barcode = ? WHERE product_id = ?", (candidate, product_id))
                used.add(candidate)
    finally:
        if close_when_done:
            conn.close()


def ensure_demand_tables(conn=None):
    """Creates tables used for manual demand-group match corrections."""
    close_when_done = False
    if conn is None:
        conn = get_db()
        close_when_done = True
    try:
        if DB_ENGINE == "postgresql":
            conn.execute("""
                CREATE TABLE IF NOT EXISTS demand_match_overrides (
                    id SERIAL PRIMARY KEY,
                    group_key VARCHAR(255) NOT NULL UNIQUE,
                    sample_text TEXT,
                    override_type VARCHAR(20) NOT NULL,
                    product_id VARCHAR(50),
                    note TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                )
            """)
        else:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS demand_match_overrides (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    group_key TEXT NOT NULL UNIQUE,
                    sample_text TEXT,
                    override_type TEXT NOT NULL,
                    product_id TEXT,
                    note TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_demand_overrides_group ON demand_match_overrides(group_key);")
        if close_when_done:
            conn.commit()
    finally:
        if close_when_done:
            conn.close()


class CompatibleRow:
    """Wrapper around dictionary rows so they support both dict['col'] and tuple[index]

    access, matching sqlite3.Row behavior seamlessly.
    """
    def __init__(self, data: Dict[str, Any]):
        self._dict = dict(data)
        self._values = list(self._dict.values())
        self._keys = list(self._dict.keys())
        self._lower_map = {k.lower(): k for k in self._keys}

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        if key in self._dict:
            return self._dict[key]
        lower_k = str(key).lower()
        if lower_k in self._lower_map:
            return self._dict[self._lower_map[lower_k]]
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._dict:
            return self._dict[key]
        lower_k = key.lower()
        if lower_k in self._lower_map:
            return self._dict[self._lower_map[lower_k]]
        return default

    def keys(self):
        return self._keys

    def values(self):
        return self._values

    def items(self):
        return self._dict.items()

    def __iter__(self):
        return iter(self._keys)

    def __len__(self):
        return len(self._dict)

    def __contains__(self, key: Any) -> bool:
        return key in self._dict or str(key).lower() in self._lower_map

    def __repr__(self):
        return f"CompatibleRow({self._dict})"


class PostgresCursorWrapper:
    """PostgreSQL cursor that translates ? placeholders and captures auto-increment lastrowid."""
    def __init__(self, cursor):
        self._cursor = cursor
        self.lastrowid = None

    def execute(self, query: str, params: Any = None):
        # Convert SQLite style ? placeholders to PostgreSQL %s
        converted = query.replace("?", "%s")
        # Normalize date functions
        converted = converted.replace("DATE('now')", "CURRENT_DATE").replace("date('now')", "CURRENT_DATE")

        # Auto-append RETURNING id for primary key generation on orders/items if needed
        upper_q = converted.strip().upper()
        if upper_q.startswith("INSERT INTO") and "RETURNING" not in upper_q:
            if any(t in upper_q for t in ["INTO ORDERS ", "INTO ORDERS(", "INTO ORDER_ITEMS ", "INTO ORDER_ITEMS(", "INTO STOCK_MOVEMENTS ", "INTO STOCK_MOVEMENTS(", "INTO UNMET_REQUESTS ", "INTO FEEDBACK "]):
                converted += " RETURNING id"
                if params:
                    self._cursor.execute(converted, params)
                else:
                    self._cursor.execute(converted)
                row = self._cursor.fetchone()
                if row:
                    self.lastrowid = row["id"] if isinstance(row, dict) else row[0]
                return self

        if params:
            self._cursor.execute(converted, params)
        else:
            self._cursor.execute(converted)
        return self

    def fetchone(self) -> Optional[CompatibleRow]:
        row = self._cursor.fetchone()
        if row is None:
            return None
        return CompatibleRow(row)

    def fetchall(self) -> List[CompatibleRow]:
        rows = self._cursor.fetchall()
        return [CompatibleRow(r) for r in rows]

    def __iter__(self):
        for r in self._cursor:
            yield CompatibleRow(r)

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    def close(self):
        self._cursor.close()


class PostgresConnectionWrapper:
    """PostgreSQL connection wrapper providing a consistent context manager and API."""
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self):
        return PostgresCursorWrapper(self._conn.cursor(cursor_factory=RealDictCursor))

    def execute(self, query: str, params: Any = None):
        cur = self.cursor()
        cur.execute(query, params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self._conn.rollback()
        else:
            self._conn.commit()


def get_db():
    """Returns an active database connection (PostgreSQL or SQLite based on configuration)."""
    if DB_ENGINE == "postgresql":
        if not HAS_POSTGRES:
            raise RuntimeError("PostgreSQL engine requested but psycopg2 is not installed. Run: pip install psycopg2-binary")
        raw_conn = psycopg2.connect(DATABASE_URL)
        return PostgresConnectionWrapper(raw_conn)
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn


def init_postgres(conn=None):
    """Initializes PostgreSQL schema with indexing and seeds initial catalog if empty."""
    close_when_done = False
    if conn is None:
        conn = get_db()
        close_when_done = True

    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                product_id VARCHAR(50) PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                category VARCHAR(100) NOT NULL,
                shelf_section VARCHAR(50) NOT NULL,
                selling_price DOUBLE PRECISION NOT NULL,
                cost_price DOUBLE PRECISION NOT NULL,
                stock INTEGER NOT NULL DEFAULT 0,
                lead_days INTEGER NOT NULL DEFAULT 2
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id SERIAL PRIMARY KEY,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                status VARCHAR(50) NOT NULL DEFAULT 'COMPLETED',
                customer_name VARCHAR(255) DEFAULT 'Walk-in Customer',
                customer_phone VARCHAR(50) DEFAULT '',
                total_amount DOUBLE PRECISION DEFAULT 0.0
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS order_items (
                id SERIAL PRIMARY KEY,
                order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                product_id VARCHAR(50) NOT NULL REFERENCES products(product_id),
                qty INTEGER NOT NULL,
                unit_price DOUBLE PRECISION NOT NULL
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS stock_movements (
                id SERIAL PRIMARY KEY,
                product_id VARCHAR(50) NOT NULL REFERENCES products(product_id),
                delta INTEGER NOT NULL,
                reason VARCHAR(255) NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS unmet_requests (
                id SERIAL PRIMARY KEY,
                raw_text TEXT NOT NULL,
                normalized_text TEXT NOT NULL,
                qty INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                id SERIAL PRIMARY KEY,
                alert_id VARCHAR(100),
                product_id VARCHAR(50),
                useful INTEGER NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            );
        """)

        # Performance Indexes for high volume and scale
        conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_movements_pid ON stock_movements(product_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_order_items_oid ON order_items(order_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_order_items_pid ON order_items(product_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_unmet_norm ON unmet_requests(normalized_text);")

        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM products")
        if cur.fetchone()[0] == 0:
            for p in INITIAL_PRODUCTS:
                cur.execute("""
                    INSERT INTO products (product_id, name, category, shelf_section, selling_price, cost_price, stock, lead_days)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """, (p["product_id"], p["name"], p["category"], p["shelf_section"], p["selling_price"], p["cost_price"], p["stock"], p["lead_days"]))

                if p["stock"] > 0:
                    cur.execute("""
                        INSERT INTO stock_movements (product_id, delta, reason)
                        VALUES (%s, %s, 'PURCHASE')
                    """, (p["product_id"], p["stock"]))

    if close_when_done:
        conn.close()


def init_sqlite(conn=None):
    """Initializes SQLite schema and seeds initial products if table is empty."""
    close_when_done = False
    if conn is None:
        conn = get_db()
        close_when_done = True

    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                product_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                shelf_section TEXT NOT NULL,
                selling_price REAL NOT NULL,
                cost_price REAL NOT NULL,
                stock INTEGER NOT NULL DEFAULT 0,
                lead_days INTEGER NOT NULL DEFAULT 2
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL DEFAULT 'COMPLETED',
                customer_name TEXT DEFAULT 'Walk-in Customer',
                customer_phone TEXT DEFAULT '',
                total_amount REAL DEFAULT 0.0
            )
        """)

        # Backward compatibility column check
        try:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(orders)")
            cols = [c[1] for c in cur.fetchall()]
            if "customer_name" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN customer_name TEXT DEFAULT 'Walk-in Customer'")
            if "customer_phone" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN customer_phone TEXT DEFAULT ''")
            if "total_amount" not in cols:
                conn.execute("ALTER TABLE orders ADD COLUMN total_amount REAL DEFAULT 0.0")
        except Exception:
            pass

        conn.execute("""
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id TEXT NOT NULL,
                qty INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id),
                FOREIGN KEY(product_id) REFERENCES products(product_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS stock_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT NOT NULL,
                delta INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(product_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS unmet_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                raw_text TEXT NOT NULL,
                normalized_text TEXT NOT NULL,
                qty INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_id TEXT,
                product_id TEXT,
                useful INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM products")
        if cur.fetchone()[0] == 0:
            for p in INITIAL_PRODUCTS:
                cur.execute("""
                    INSERT INTO products (product_id, name, category, shelf_section, selling_price, cost_price, stock, lead_days)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (p["product_id"], p["name"], p["category"], p["shelf_section"], p["selling_price"], p["cost_price"], p["stock"], p["lead_days"]))

                if p["stock"] > 0:
                    cur.execute("""
                        INSERT INTO stock_movements (product_id, delta, reason)
                        VALUES (?, ?, 'PURCHASE')
                    """, (p["product_id"], p["stock"]))

    if close_when_done:
        conn.close()


def init_db():
    """Initializes database based on configured engine (PostgreSQL or SQLite)."""
    if DB_ENGINE == "postgresql":
        init_postgres()
    else:
        init_sqlite()
    migrate_barcode_schema()
    from services.features import ensure_feature_tables
    ensure_feature_tables()
    ensure_demand_tables()


def sync_product_stock(conn, product_id: str):
    """Ensure products.stock matches sum(delta) in stock_movements, bounded to >= 0."""
    cur = conn.cursor()
    cur.execute("SELECT COALESCE(SUM(delta), 0) FROM stock_movements WHERE product_id = ?", (product_id,))
    total = cur.fetchone()[0]
    # Physical stock can never be negative: 0 means out of stock / empty, >0 is shelf stock
    effective_stock = max(0, total)
    cur.execute("UPDATE products SET stock = ? WHERE product_id = ?", (effective_stock, product_id))
    return effective_stock


def get_live_stock(product_id: Optional[str] = None) -> Any:
    conn = get_db()
    cur = conn.cursor()
    if product_id:
        cur.execute("SELECT stock FROM products WHERE product_id = ?", (product_id,))
        row = cur.fetchone()
        conn.close()
        return max(0, row[0]) if row else 0
    else:
        cur.execute("SELECT product_id, stock FROM products")
        rows = cur.fetchall()
        conn.close()
        return {r["product_id"]: max(0, r["stock"]) for r in rows}


def get_all_products(section: Optional[str] = None, q: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_db()
    cur = conn.cursor()
    query = "SELECT * FROM products WHERE 1=1"
    params = []
    if section and section.lower() != "all":
        query += " AND shelf_section = ?"
        params.append(section)
    if q:
        query += " AND (name LIKE ? OR category LIKE ? OR product_id LIKE ?)"
        term = f"%{q.strip()}%"
        params.extend([term, term, term])
    query += " ORDER BY name ASC"
    cur.execute(query, params)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_product(product_id: str) -> Optional[Dict[str, Any]]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM products WHERE product_id = ?", (product_id,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def create_order(items: List[Dict[str, Any]], customer_name: str = "Walk-in Customer", customer_phone: str = "") -> Dict[str, Any]:
    """Saves order, writes SALE stock_movements, records customer details, never blocks on low stock."""
    conn = get_db()
    warnings = []
    order_id = None
    ordered_items_summary = []
    total_amount = 0.0

    with conn:
        cur = conn.cursor()

        for item in items:
            pid = item["product_id"]
            qty = int(item["qty"])
            if qty <= 0:
                continue

            cur.execute("SELECT name, selling_price, stock FROM products WHERE product_id = ?", (pid,))
            p = cur.fetchone()
            if not p:
                continue

            unit_price = float(p["selling_price"])
            curr_stock = int(p["stock"])
            line_total = round(qty * unit_price, 2)
            total_amount += line_total

            if qty > curr_stock:
                warnings.append(f"Ordered {qty}x {p['name']} but only {curr_stock} in stock.")

            ordered_items_summary.append({
                "product_id": pid,
                "name": p["name"],
                "qty": qty,
                "unit_price": unit_price,
                "line_total": line_total
            })

        safe_customer = (customer_name or "Walk-in Customer").strip() or "Walk-in Customer"
        safe_phone = (customer_phone or "").strip()
        cur.execute("""
            INSERT INTO orders (status, customer_name, customer_phone, total_amount)
            VALUES ('COMPLETED', ?, ?, ?)
        """, (safe_customer, safe_phone, round(total_amount, 2)))
        order_id = cur.lastrowid

        for it in ordered_items_summary:
            cur.execute("""
                INSERT INTO order_items (order_id, product_id, qty, unit_price)
                VALUES (?, ?, ?, ?)
            """, (order_id, it["product_id"], it["qty"], it["unit_price"]))

            # Stock movement (SALE: delta negative)
            cur.execute("""
                INSERT INTO stock_movements (product_id, delta, reason)
                VALUES (?, ?, 'SALE')
            """, (it["product_id"], -it["qty"]))
            sync_product_stock(conn, it["product_id"])

    conn.close()
    return {
        "order_id": order_id,
        "customer_name": safe_customer,
        "customer_phone": safe_phone,
        "total_amount": round(total_amount, 2),
        "items": ordered_items_summary,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "warnings": warnings
    }


def undo_order(order_id: int) -> Dict[str, Any]:
    """Reverses order with CANCEL movements if within ORDER_UNDO_WINDOW_SECONDS."""
    conn = get_db()
    with conn:
        cur = conn.cursor()
        cur.execute("SELECT id, created_at, status FROM orders WHERE id = ?", (order_id,))
        order = cur.fetchone()
        if not order:
            conn.close()
            return {"success": False, "error": "Order not found"}

        if order["status"] == "CANCELLED":
            conn.close()
            return {"success": False, "error": "Order already cancelled"}

        # Handle datetime parsing across PostgreSQL datetime objects and SQLite text timestamps
        created_val = order["created_at"]
        if isinstance(created_val, datetime):
            created_dt = created_val.astimezone(timezone.utc) if created_val.tzinfo else created_val.replace(tzinfo=timezone.utc)
        else:
            try:
                created_dt = datetime.strptime(str(created_val)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            except Exception:
                created_dt = datetime.fromisoformat(str(created_val).replace("Z", "+00:00"))

        now = datetime.now(timezone.utc)
        elapsed = (now - created_dt).total_seconds()
        if elapsed > ORDER_UNDO_WINDOW_SECONDS:
            conn.close()
            return {"success": False, "error": f"Undo window expired ({int(elapsed)}s > {ORDER_UNDO_WINDOW_SECONDS}s)"}

        cur.execute("SELECT product_id, qty FROM order_items WHERE order_id = ?", (order_id,))
        items = cur.fetchall()
        for it in items:
            cur.execute("""
                INSERT INTO stock_movements (product_id, delta, reason)
                VALUES (?, ?, 'CANCEL')
            """, (it["product_id"], it["qty"]))
            sync_product_stock(conn, it["product_id"])

        cur.execute("UPDATE orders SET status = 'CANCELLED' WHERE id = ?", (order_id,))

    conn.close()
    return {"success": True, "message": f"Order #{order_id} reversed successfully"}


def add_stock_purchase(product_id: str, qty: int) -> int:
    conn = get_db()
    with conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO stock_movements (product_id, delta, reason)
            VALUES (?, ?, 'PURCHASE')
        """, (product_id, qty))
        new_stock = sync_product_stock(conn, product_id)
    conn.close()
    return new_stock


def adjust_stock(product_id: str, delta: int, reason: str) -> int:
    conn = get_db()
    with conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO stock_movements (product_id, delta, reason)
            VALUES (?, ?, ?)
        """, (product_id, delta, f"ADJUSTMENT: {reason}"))
        new_stock = sync_product_stock(conn, product_id)
    conn.close()
    return new_stock


def add_unmet_request(raw_text: str, qty: int = 1):
    norm = raw_text.strip().lower()
    conn = get_db()
    with conn:
        conn.execute("""
            INSERT INTO unmet_requests (raw_text, normalized_text, qty)
            VALUES (?, ?, ?)
        """, (raw_text.strip(), norm, qty))
    conn.close()


def get_unmet_requests():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM unmet_requests ORDER BY created_at DESC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def normalise_barcode(raw: Optional[str]) -> str:
    """Normalises a scanned code: trims, removes spaces and maps UPC-A (12) to EAN-13 (13)."""
    code = str(raw or "").strip().replace(" ", "")
    if not code:
        return ""
    if code.isdigit():
        if len(code) == 12:
            return "0" + code
        if len(code) in (8, 13):
            return code
    return code.upper()


def barcode_lookup_candidates(raw: Optional[str]) -> List[str]:
    """All plausible stored forms for a scanned code (handles UPC-A/EAN-13 variants)."""
    text = str(raw or "").strip()
    candidates = {text, normalise_barcode(text)}
    digits = "".join(ch for ch in text if ch.isdigit())
    if digits:
        candidates.add(digits)
        if len(digits) == 12:
            candidates.add("0" + digits)
        if len(digits) == 13 and digits.startswith("0"):
            candidates.add(digits[1:])
    candidates.discard("")
    return list(candidates)


def get_product_by_barcode(code: str) -> Optional[Dict[str, Any]]:
    """Finds a product by scanned barcode, accepting UPC-A/EAN-13 variants."""
    candidates = barcode_lookup_candidates(code)
    if not candidates:
        return None

    conn = get_db()
    cur = conn.cursor()
    placeholders = ",".join("?" for _ in candidates)
    cur.execute(f"SELECT * FROM products WHERE barcode IN ({placeholders}) LIMIT 1", candidates)
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def get_demand_overrides():
    """Returns manual match corrections keyed by demand group key."""
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT group_key, sample_text, override_type, product_id, note, created_at FROM demand_match_overrides")
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return {str(row["group_key"]): row for row in rows}


def set_demand_override(group_key: str, override_type: str, product_id: Optional[str], sample_text: str, note: str):
    conn = get_db()
    with conn:
        cur = conn.cursor()
        if DB_ENGINE == "postgresql":
            cur.execute("""
                INSERT INTO demand_match_overrides (group_key, override_type, product_id, sample_text, note)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (group_key) DO UPDATE SET
                    override_type = EXCLUDED.override_type,
                    product_id = EXCLUDED.product_id,
                    sample_text = EXCLUDED.sample_text,
                    note = EXCLUDED.note,
                    created_at = CURRENT_TIMESTAMP
            """, (group_key, override_type, product_id, sample_text, note))
        else:
            cur.execute("""
                INSERT INTO demand_match_overrides (group_key, override_type, product_id, sample_text, note)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(group_key) DO UPDATE SET
                    override_type = EXCLUDED.override_type,
                    product_id = EXCLUDED.product_id,
                    sample_text = EXCLUDED.sample_text,
                    note = EXCLUDED.note,
                    created_at = CURRENT_TIMESTAMP
            """, (group_key, override_type, product_id, sample_text, note))


def clear_demand_override(group_key: str):
    conn = get_db()
    with conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM demand_match_overrides WHERE group_key = ?", (group_key,))
    conn.close()


def create_catalog_product(name: str, price: float, stock: int, category: str = "General", shelf_section: str = "counter"):
    conn = get_db()
    with conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(CAST(SUBSTR(product_id, 2) AS INTEGER)) FROM products WHERE product_id LIKE 'P%'")
        max_num = cur.fetchone()[0] or 118
        new_pid = f"P{max_num + 1}"
        cost_price = round(price * 0.85, 2)
        cur.execute("""
            INSERT INTO products (product_id, name, category, shelf_section, selling_price, cost_price, stock, lead_days)
            VALUES (?, ?, ?, ?, ?, ?, ?, 2)
        """, (new_pid, name.strip(), category, shelf_section, price, cost_price, stock))

        if stock > 0:
            cur.execute("""
                INSERT INTO stock_movements (product_id, delta, reason)
                VALUES (?, ?, 'INITIAL')
            """, (new_pid, stock))
            sync_product_stock(conn, new_pid)

    conn.close()
    return new_pid


def record_feedback(alert_id: str, product_id: str, useful: int):
    conn = get_db()
    with conn:
        conn.execute("""
            INSERT INTO feedback (alert_id, product_id, useful)
            VALUES (?, ?, ?)
        """, (alert_id, product_id, useful))
    conn.close()


def get_last_completed_order() -> Optional[Dict[str, Any]]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, created_at, customer_name, customer_phone, total_amount FROM orders WHERE status = 'COMPLETED' ORDER BY id DESC LIMIT 1")
    row = cur.fetchone()
    if not row:
        conn.close()
        return None
    
    if hasattr(row, "keys") and callable(row.keys):
        keys = row.keys()
        order_id = row["id"]
        created_at = row["created_at"]
        customer_name = row["customer_name"] if "customer_name" in keys else "Walk-in Customer"
        customer_phone = row["customer_phone"] if "customer_phone" in keys else ""
        total_amount = row["total_amount"] if "total_amount" in keys else 0.0
    elif hasattr(row, "__getitem__"):
        try:
            order_id = row["id"]
            created_at = row["created_at"]
            customer_name = row["customer_name"]
            customer_phone = row["customer_phone"] if "customer_phone" in row else ""
            total_amount = row["total_amount"]
        except Exception:
            order_id = row[0]
            created_at = row[1]
            customer_name = row[2] if len(row) > 2 else "Walk-in Customer"
            customer_phone = row[3] if len(row) > 3 else ""
            total_amount = row[4] if len(row) > 4 else 0.0
    else:
        order_id = row[0]
        created_at = row[1]
        customer_name = row[2] if len(row) > 2 else "Walk-in Customer"
        customer_phone = row[3] if len(row) > 3 else ""
        total_amount = row[4] if len(row) > 4 else 0.0

    cur.execute("""
        SELECT oi.product_id, oi.qty, oi.unit_price, (oi.qty * oi.unit_price) as line_total, p.name 
        FROM order_items oi
        JOIN products p ON oi.product_id = p.product_id
        WHERE oi.order_id = ?
    """, (order_id,))
    items = [dict(r) for r in cur.fetchall()]
    if not total_amount and items:
        total_amount = sum(it.get("line_total", 0.0) for it in items)

    conn.close()
    return {
        "order_id": order_id,
        "created_at": str(created_at),
        "customer_name": customer_name or "Walk-in Customer",
        "customer_phone": customer_phone or "",
        "total_amount": round(float(total_amount), 2),
        "items": items
    }


def get_order_history(limit: int = 50) -> List[Dict[str, Any]]:
    """Returns recent completed orders with customer details, phone number, and items purchased."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, created_at, customer_name, customer_phone, total_amount 
        FROM orders 
        WHERE status = 'COMPLETED' 
        ORDER BY id DESC 
        LIMIT ?
    """, (limit,))
    rows = cur.fetchall()
    if not rows:
        conn.close()
        return []

    orders = []
    order_ids = []
    for row in rows:
        if hasattr(row, "keys") and callable(row.keys):
            keys = row.keys()
            oid = row["id"]
            cat = str(row["created_at"])
            cname = row["customer_name"] if "customer_name" in keys else "Walk-in Customer"
            cphone = row["customer_phone"] if "customer_phone" in keys else ""
            tot = row["total_amount"] if "total_amount" in keys else 0.0
        elif hasattr(row, "__getitem__"):
            try:
                oid = row["id"]
                cat = str(row["created_at"])
                cname = row["customer_name"]
                cphone = row["customer_phone"] if "customer_phone" in row else ""
                tot = row["total_amount"]
            except Exception:
                oid = row[0]
                cat = str(row[1])
                cname = row[2] if len(row) > 2 else "Walk-in Customer"
                cphone = row[3] if len(row) > 3 else ""
                tot = row[4] if len(row) > 4 else 0.0
        else:
            oid = row[0]
            cat = str(row[1])
            cname = row[2] if len(row) > 2 else "Walk-in Customer"
            cphone = row[3] if len(row) > 3 else ""
            tot = row[4] if len(row) > 4 else 0.0

        orders.append({
            "order_id": oid,
            "created_at": cat,
            "customer_name": cname or "Walk-in Customer",
            "customer_phone": cphone or "",
            "total_amount": round(float(tot or 0.0), 2),
            "items": []
        })
        order_ids.append(oid)

    if order_ids:
        placeholders = ",".join(["?"] * len(order_ids))
        cur.execute(f"""
            SELECT oi.order_id, oi.product_id, oi.qty, oi.unit_price, (oi.qty * oi.unit_price) as line_total, p.name 
            FROM order_items oi
            JOIN products p ON oi.product_id = p.product_id
            WHERE oi.order_id IN ({placeholders})
            ORDER BY oi.id ASC
        """, order_ids)
        items_by_order = {}
        for r in cur.fetchall():
            oid = r["order_id"] if hasattr(r, "__getitem__") and "order_id" in r else r[0]
            pid = r["product_id"] if hasattr(r, "__getitem__") and "product_id" in r else r[1]
            qty = r["qty"] if hasattr(r, "__getitem__") and "qty" in r else r[2]
            uprice = r["unit_price"] if hasattr(r, "__getitem__") and "unit_price" in r else r[3]
            ltot = r["line_total"] if hasattr(r, "__getitem__") and "line_total" in r else r[4]
            name = r["name"] if hasattr(r, "__getitem__") and "name" in r else r[5]
            if oid not in items_by_order:
                items_by_order[oid] = []
            items_by_order[oid].append({
                "product_id": pid,
                "name": name,
                "qty": qty,
                "unit_price": round(float(uprice), 2),
                "line_total": round(float(ltot), 2)
            })

        for o in orders:
            o["items"] = items_by_order.get(o["order_id"], [])
            if not o["total_amount"] and o["items"]:
                o["total_amount"] = round(sum(it["line_total"] for it in o["items"]), 2)

    conn.close()
    return orders
