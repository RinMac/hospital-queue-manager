"""Open/close the SQLite connection and run transactions.

queue_logic.py never imports Flask. It receives a connection from here,
either per request (get_db) or directly (connect) in seed.py and tests.
"""
import sqlite3
from contextlib import contextmanager

import config


def connect(path=None):
    # isolation_level=None: we issue BEGIN ourselves, so we control the lock type.
    # check_same_thread=False: Flask may close the connection from another thread.
    conn = sqlite3.connect(path or config.DB_PATH, isolation_level=None,
                           check_same_thread=False, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if (path or config.DB_PATH) != ":memory:":
        # from DB.zip: the TV display's polling doesn't block writers
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn):
    # Triggers are CREATE ... IF NOT EXISTS, so drop the ones whose rules changed.
    conn.execute("DROP TRIGGER IF EXISTS trg_tokens_status_moves")
    with open(config.SCHEMA_PATH, encoding="utf-8") as f:
        conn.executescript(f.read())
    # Upgrade databases made before patients.gender existed.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(patients)")}
    if "gender" not in cols:
        conn.execute("ALTER TABLE patients ADD COLUMN gender TEXT")
    # Upgrade a users table made before patient accounts existed (the CHECK
    # constraint can't be altered in SQLite, so copy into a new table).
    ucols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    if "patient_id" not in ucols:
        conn.executescript("""
            ALTER TABLE users RENAME TO users_old;
        """)
        with open(config.SCHEMA_PATH, encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.executescript("""
            INSERT INTO users (id, username, password_hash, role, doctor_id, display_name, created_at)
              SELECT id, username, password_hash, role, doctor_id, display_name, created_at FROM users_old;
            DROP TABLE users_old;
        """)


@contextmanager
def transaction(conn):
    """BEGIN IMMEDIATE takes the write lock up front, so two receptionists
    registering at the same moment are serialised and can't get the same number."""
    if conn.in_transaction:          # already inside one: just join it
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


# ---- Flask glue (only imported by app/api/pages) ---------------------------

def get_db():
    from flask import current_app, g
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc=None):
    from flask import g
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()
