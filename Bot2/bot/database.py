"""SQLite хранилище: профили, Ozon ID, товары клиентов, заказы."""
import datetime
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "bot.db"

ORDER_STATUSES = {
    "in_transit": "В пути",
    "arrived": "Прибыл",
    "issued": "Выдана",
}


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS profiles (
                user_id INTEGER PRIMARY KEY,
                fio TEXT,
                phone TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS ozon_ids (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                ozon_id TEXT NOT NULL,
                created_at TEXT,
                UNIQUE(user_id)
            );
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id TEXT,
                product_name TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS barcode_scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                phone TEXT,
                order_number TEXT,
                barcode_value TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                fio TEXT,
                phone TEXT,
                delivery_address TEXT,
                barcode_value TEXT,
                status TEXT NOT NULL DEFAULT 'in_transit',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        _ensure_column(conn, "profiles", "delivery_address", "TEXT")


def get_profile(user_id: int):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM profiles WHERE user_id = ?", (user_id,)
        ).fetchone()
        return dict(row) if row else None


def upsert_profile(user_id: int, fio: str, phone: str):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO profiles (user_id, fio, phone, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
               fio = excluded.fio, phone = excluded.phone, updated_at = excluded.updated_at""",
            (user_id, fio, phone, now, now),
        )


def set_delivery_address(user_id: int, address: str) -> None:
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            "UPDATE profiles SET delivery_address = ?, updated_at = ? WHERE user_id = ?",
            (address.strip(), now, user_id),
        )


def get_ozon_id(user_id: int) -> str | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT ozon_id FROM ozon_ids WHERE user_id = ?", (user_id,)
        ).fetchone()
        return row["ozon_id"] if row else None


def set_ozon_id(user_id: int, ozon_id: str):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO ozon_ids (user_id, ozon_id, created_at)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET ozon_id = excluded.ozon_id""",
            (user_id, ozon_id.strip(), now),
        )


def get_products(user_id: int):
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM products WHERE user_id = ? ORDER BY id",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def add_product(user_id: int, product_name: str = "", product_id: str = ""):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO products (user_id, product_name, product_id, created_at) VALUES (?, ?, ?, ?)",
            (user_id, product_name, product_id, now),
        )


def delete_product(product_id: int, user_id: int):
    with get_connection() as conn:
        conn.execute("DELETE FROM products WHERE id = ? AND user_id = ?", (product_id, user_id))


def add_barcode_scan(user_id: int, username: str, phone: str | None, order_number: str | None, barcode_value: str):
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO barcode_scans (user_id, username, phone, order_number, barcode_value, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, username, phone or "", order_number or "", barcode_value, now),
        )


def create_order(
    user_id: int,
    username: str,
    fio: str,
    phone: str,
    barcode_value: str | None = None,
    delivery_address: str | None = None,
) -> int:
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            """INSERT INTO orders (user_id, username, fio, phone, delivery_address, barcode_value, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'in_transit', ?, ?)""",
            (user_id, username, fio, phone, delivery_address or "", barcode_value or "", now, now),
        )
        return cur.lastrowid


def get_order(order_id: int) -> dict | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return dict(row) if row else None


def get_orders_page(offset: int = 0, limit: int = 10, status: str | None = None) -> list[dict]:
    with get_connection() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM orders WHERE status = ? ORDER BY id DESC LIMIT ? OFFSET ?",
                (status, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM orders ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [dict(r) for r in rows]


def count_orders(status: str | None = None) -> int:
    with get_connection() as conn:
        if status:
            row = conn.execute("SELECT COUNT(*) FROM orders WHERE status = ?", (status,)).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) FROM orders").fetchone()
        return row[0]


def update_order_status(order_id: int, status: str) -> bool:
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, order_id),
        )
        return cur.rowcount > 0


def get_order_by_barcode(barcode_value: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE barcode_value = ?", (barcode_value,)
        ).fetchone()
        return dict(row) if row else None


def backfill_orders_profile(user_id: int, fio: str, phone: str) -> int:
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            """UPDATE orders SET fio = ?, phone = ?, updated_at = ?
               WHERE user_id = ?
                 AND (COALESCE(TRIM(fio),'') = '' OR COALESCE(TRIM(phone),'') = '')""",
            (fio, phone, now, user_id),
        )
        return cur.rowcount


def delete_order(order_id: int) -> bool:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))
        return cur.rowcount > 0
