"""SQLite persistence helpers for products and payment orders."""
import sqlite3
from contextlib import contextmanager

@contextmanager
def connect(path):
    con = sqlite3.connect(path, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    try:
        yield con
        con.commit()
    finally:
        con.close()

def init_db(path):
    with connect(path) as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS products (
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          price_toman INTEGER NOT NULL CHECK(price_toman > 0),
          delivery_type TEXT NOT NULL CHECK(delivery_type IN ('file','link')),
          delivery_value TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS orders (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          product_id INTEGER NOT NULL REFERENCES products(id),
          user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL,
          amount_toman INTEGER NOT NULL, authority TEXT UNIQUE,
          ref_id TEXT, state TEXT NOT NULL DEFAULT 'created',
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_orders_authority ON orders(authority);
        """)

def _dict(row):
    return dict(row) if row else None

def add_product(path, title, price_toman, delivery_type, delivery_value, active=True):
    with connect(path) as con:
        cur = con.execute("INSERT INTO products(title,price_toman,delivery_type,delivery_value,active) VALUES(?,?,?,?,?)",
                          (title, price_toman, delivery_type, delivery_value, int(active)))
        return cur.lastrowid

def edit_product(path, product_id, title, price_toman, delivery_type, delivery_value, active):
    with connect(path) as con:
        cur = con.execute("UPDATE products SET title=?,price_toman=?,delivery_type=?,delivery_value=?,active=? WHERE id=?",
                          (title, price_toman, delivery_type, delivery_value, int(active), product_id))
        if cur.rowcount != 1:
            raise ValueError("Product not found")

def list_products(path, include_inactive=False):
    with connect(path) as con:
        sql = "SELECT * FROM products" + ("" if include_inactive else " WHERE active=1") + " ORDER BY id"
        return [dict(r) for r in con.execute(sql)]

def get_product(path, product_id):
    with connect(path) as con:
        return _dict(con.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone())

def create_order(path, product_id, user_id, chat_id):
    with connect(path) as con:
        p = con.execute("SELECT price_toman FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
        if not p:
            raise ValueError("Product unavailable")
        cur = con.execute("INSERT INTO orders(product_id,user_id,chat_id,amount_toman,state) VALUES(?,?,?,?, 'created')",
                          (product_id, user_id, chat_id, p["price_toman"]))
        return cur.lastrowid

def set_payment_request(path, order_id, authority):
    with connect(path) as con:
        cur = con.execute("UPDATE orders SET authority=?,state='pending',updated_at=CURRENT_TIMESTAMP WHERE id=? AND state='created'",
                          (authority, order_id))
        if cur.rowcount != 1:
            raise ValueError("Order state changed")

def find_order_by_authority(path, authority):
    with connect(path) as con:
        return _dict(con.execute("SELECT * FROM orders WHERE authority=?", (authority,)).fetchone())

def get_order(path, order_id):
    with connect(path) as con:
        return _dict(con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone())

def claim_verification(path, order_id):
    with connect(path) as con:
        cur = con.execute("UPDATE orders SET state='verifying',updated_at=CURRENT_TIMESTAMP WHERE id=? AND state='pending'", (order_id,))
        return cur.rowcount == 1

def set_order_state(path, order_id, state):
    with connect(path) as con:
        con.execute("UPDATE orders SET state=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (state, order_id))

def mark_cancelled(path, order_id):
    with connect(path) as con:
        con.execute("UPDATE orders SET state='cancelled',updated_at=CURRENT_TIMESTAMP WHERE id=? AND state IN ('created','pending')", (order_id,))

def mark_paid_and_claim_delivery(path, order_id, ref_id):
    with connect(path) as con:
        cur = con.execute("UPDATE orders SET state='delivering',ref_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND state='verifying'", (ref_id, order_id))
        if cur.rowcount != 1:
            raise ValueError("Could not reserve delivery")

def mark_delivered(path, order_id):
    with connect(path) as con:
        con.execute("UPDATE orders SET state='delivered',updated_at=CURRENT_TIMESTAMP WHERE id=? AND state='delivering'", (order_id,))

def mark_delivery_error(path, order_id):
    # Deliberately do not automatically resend: a timeout can mean Telegram accepted the file.
    with connect(path) as con:
        con.execute("UPDATE orders SET state='delivery_error',updated_at=CURRENT_TIMESTAMP WHERE id=? AND state='delivering'", (order_id,))
