"""Read-only views for the doctor panel, TV display and stats strip.

Every function takes an open connection and returns plain dicts/lists,
ready to pass to flask.jsonify(). Nothing here writes to the database.
All "today" filtering uses db.today() (local date).
"""
import db

PRIORITY_NAMES = {0: "emergency", 1: "senior", 2: "normal"}


def _doctor(conn):
    row = conn.execute("SELECT * FROM doctor WHERE id = 1").fetchone()
    return dict(row) if row else None


def _token_row(r):
    return {
        "id": r["id"],
        "token_no": r["token_no"],
        "patient_name": r["name"],
        "age": r["age"],
        "priority": r["priority"],
        "priority_name": PRIORITY_NAMES[r["priority"]],
        "status": r["status"],
        "created_at": r["created_at"],
        "called_at": r["called_at"],
    }


_TOKEN_SELECT = """
    SELECT t.id, t.token_no, t.priority, t.status, t.created_at, t.called_at,
           p.name, p.age
    FROM tokens t JOIN patients p ON p.id = t.patient_id
"""


def doctor_queue(conn):
    """Doctor panel: who is in the room, who is waiting (in call order), who was skipped."""
    today = db.today()

    called = conn.execute(
        _TOKEN_SELECT + " WHERE t.visit_date = ? AND t.status = 'called' ORDER BY t.id LIMIT 1",
        (today,)).fetchone()

    waiting = conn.execute(
        _TOKEN_SELECT + " WHERE t.visit_date = ? AND t.status = 'waiting' ORDER BY t.priority, t.id",
        (today,)).fetchall()

    skipped = conn.execute(
        _TOKEN_SELECT + " WHERE t.visit_date = ? AND t.status = 'skipped' ORDER BY t.id",
        (today,)).fetchall()

    return {
        "doctor": _doctor(conn),
        "now_serving": _token_row(called) if called else None,
        "waiting": [_token_row(r) for r in waiting],
        "skipped": [_token_row(r) for r in skipped],
        "waiting_count": len(waiting),
    }


def display_board(conn, recent_limit=5):
    """TV screen: now serving, next 3, and recent calls.

    The page polls this every 3 seconds. A new (id, called_at) pair at the top
    of recent_calls is the cue to speak "Token T-002, please go to Room 1".
    """
    today = db.today()
    doctor = _doctor(conn)

    now_serving = conn.execute(
        "SELECT token_no FROM tokens WHERE visit_date = ? AND status = 'called' "
        "ORDER BY id LIMIT 1", (today,)).fetchone()

    nxt = conn.execute(
        "SELECT token_no, priority FROM tokens WHERE visit_date = ? AND status = 'waiting' "
        "ORDER BY priority, id LIMIT 3", (today,)).fetchall()

    recent = conn.execute(
        "SELECT id, token_no, called_at FROM tokens "
        "WHERE visit_date = ? AND called_at IS NOT NULL "
        "ORDER BY called_at DESC, id DESC LIMIT ?", (today, recent_limit)).fetchall()

    room = doctor["room"] if doctor else None
    return {
        "doctor": ({"name": doctor["name"], "room": room, "status": doctor["status"]}
                   if doctor else None),
        "now_serving": now_serving["token_no"] if now_serving else None,
        "next": [r["token_no"] for r in nxt],
        # lets the display highlight an emergency in the "next" list
        "next_detail": [{"token_no": r["token_no"], "priority": r["priority"],
                         "priority_name": PRIORITY_NAMES[r["priority"]]} for r in nxt],
        "recent_calls": [{"id": r["id"], "token_no": r["token_no"], "room": room,
                          "called_at": r["called_at"]} for r in recent],
    }


def stats_today(conn):
    """Stats strip: counts by status, average wait and average consultation (minutes)."""
    today = db.today()

    counts = {"waiting": 0, "called": 0, "done": 0, "skipped": 0}
    for r in conn.execute(
            "SELECT status, COUNT(*) n FROM tokens WHERE visit_date = ? GROUP BY status", (today,)):
        counts[r["status"]] = r["n"]

    # wait = registered -> first called; consult = called -> completed
    # julianday difference is in days, so * 1440 gives minutes
    wait = conn.execute(
        "SELECT AVG((julianday(called_at) - julianday(created_at)) * 1440) a "
        "FROM tokens WHERE visit_date = ? AND called_at IS NOT NULL", (today,)).fetchone()["a"]
    consult = conn.execute(
        "SELECT AVG((julianday(completed_at) - julianday(called_at)) * 1440) a "
        "FROM tokens WHERE visit_date = ? AND status = 'done' "
        "AND called_at IS NOT NULL AND completed_at IS NOT NULL", (today,)).fetchone()["a"]

    return {
        "date": today,
        "total": sum(counts.values()),
        "waiting": counts["waiting"],
        "in_consultation": counts["called"],
        "seen": counts["done"],
        "skipped": counts["skipped"],
        "avg_wait_min": round(wait, 1) if wait is not None else None,
        "avg_consult_min": round(consult, 1) if consult is not None else None,
    }
