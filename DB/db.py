"""Database helpers: open a connection, run a transaction, create the schema,
and the ONE place that decides what "now" and "today" are.

queue_logic.py functions take a connection `conn` and never open their own,
so tests can pass an in-memory database and the API passes the real one.
"""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

try:  # config.py is owned by the backend teammate; fall back if absent
    from config import DB_PATH
except ImportError:
    DB_PATH = os.environ.get("HOSPITAL_DB", os.path.join(BASE_DIR, "hospital.db"))


# --- Time: always the laptop's LOCAL clock, never UTC ----------------------
# Every created_at / called_at / completed_at / visit_date must come from here.
# If one part of the code used UTC, the daily reset would fire at 5:30 AM IST
# (when UTC rolls over) instead of midnight, and wait times would be off.

def now():
    """Local time as 'YYYY-MM-DDTHH:MM:SS' (sorts correctly as text)."""
    return datetime.now().replace(microsecond=0).isoformat()


def today():
    """Local date as 'YYYY-MM-DD'. Set env HOSPITAL_TODAY=2026-12-21 to
    pretend it is another day (for the 'numbering restarts' test/demo)."""
    return os.environ.get("HOSPITAL_TODAY") or datetime.now().strftime("%Y-%m-%d")


# --- Connections -----------------------------------------------------------

def connect(path=None):
    """Open a new connection with the settings this project needs.

    isolation_level=None -> we control transactions ourselves (BEGIN IMMEDIATE),
    instead of Python silently opening them.
    """
    conn = sqlite3.connect(path or DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")     # SQLite ignores FKs unless asked, per connection
    conn.execute("PRAGMA busy_timeout = 10000")  # wait for a lock instead of failing at once
    if (path or DB_PATH) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")  # TV display polling doesn't block writers
    return conn


@contextmanager
def transaction(conn):
    """BEGIN IMMEDIATE ... COMMIT, or ROLLBACK if anything raises.

    IMMEDIATE takes the write lock at the start, so two people registering
    at the same moment run one after the other and can't read the same MAX(seq).
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_db(conn):
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        conn.executescript(f.read())


# --- Flask glue: one connection per request --------------------------------
def get_db():
    from flask import g
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_exc=None):
    from flask import g
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_app(app):
    """Call from app.py: db.init_app(app)"""
    app.teardown_appcontext(close_db)
    conn = connect()
    init_db(conn)
    conn.close()


if __name__ == "__main__":
    c = connect()
    init_db(c)
    print("Database ready at", DB_PATH)
