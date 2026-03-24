"""SQLite хранилище: профили, Ozon ID, товары клиентов."""
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "bot.db"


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
        """)
        _ensure_column(conn, "profiles", "delivery_address", "TEXT")


def get_profile(user_id: int):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM profiles WHERE user_id = ?", (user_id,)
        ).fetchone()
        return dict(row) if row else None


def upsert_profile(user_id: int, fio: str, phone: str):
    import datetime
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
    import datetime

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
    import datetime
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
    import datetime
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
    import datetime
    now = datetime.datetime.now().isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO barcode_scans (user_id, username, phone, order_number, barcode_value, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, username, phone or "", order_number or "", barcode_value, now),
        )
