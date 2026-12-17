"""Read-only views for the doctor panels, TV display and stats strip.

Every function takes an open connection and returns plain dicts/lists,
ready to pass to flask.jsonify(). Nothing here writes to the database.
All "today" filtering uses db.today() (local date).
"""
import db

PRIORITY_NAMES = {0: "emergency", 1: "senior", 2: "normal"}


def get_doctor(conn, doctor_id):
    row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
    return dict(row) if row else None


def list_doctors(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM doctors ORDER BY id")]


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


def doctor_queue(conn, doctor_id):
    """Doctor panel: who is in the room, who is waiting (in call order), who was skipped.
    Returns None if the doctor does not exist (API should answer 404)."""
    doctor = get_doctor(conn, doctor_id)
    if doctor is None:
        return None
    today = db.today()

    called = conn.execute(
        _TOKEN_SELECT + " WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'called' "
        "ORDER BY t.id LIMIT 1", (doctor_id, today)).fetchone()
    waiting = conn.execute(
        _TOKEN_SELECT + " WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'waiting' "
        "ORDER BY t.priority, t.id", (doctor_id, today)).fetchall()
    skipped = conn.execute(
        _TOKEN_SELECT + " WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'skipped' "
        "ORDER BY t.id", (doctor_id, today)).fetchall()

    return {
        "doctor": doctor,
        "now_serving": _token_row(called) if called else None,
        "waiting": [_token_row(r) for r in waiting],
        "skipped": [_token_row(r) for r in skipped],
        "waiting_count": len(waiting),
    }


def display_board(conn, recent_limit=5):
    """TV screen: per doctor, now serving + next 3; plus recent calls across the clinic.

    The page polls this every 3 seconds. A new (id, called_at) pair at the top
    of recent_calls is the cue to speak "Token A-002, please go to Room 1".
    """
    today = db.today()
    doctors_out = []
    for d in list_doctors(conn):
        serving = conn.execute(
            "SELECT token_no FROM tokens WHERE doctor_id = ? AND visit_date = ? "
            "AND status = 'called' ORDER BY id LIMIT 1", (d["id"], today)).fetchone()
        nxt = conn.execute(
            "SELECT token_no, priority FROM tokens WHERE doctor_id = ? AND visit_date = ? "
            "AND status = 'waiting' ORDER BY priority, id LIMIT 3", (d["id"], today)).fetchall()
        doctors_out.append({
            "id": d["id"],
            "name": d["name"],
            "room": d["room"],
            "status": d["status"],
            "now_serving": serving["token_no"] if serving else None,
            "next": [r["token_no"] for r in nxt],
            # lets the display highlight an emergency in the "next" list
            "next_detail": [{"token_no": r["token_no"], "priority": r["priority"],
                             "priority_name": PRIORITY_NAMES[r["priority"]]} for r in nxt],
        })

    recent = conn.execute(
        "SELECT t.id, t.token_no, t.called_at, d.room FROM tokens t "
        "JOIN doctors d ON d.id = t.doctor_id "
        "WHERE t.visit_date = ? AND t.called_at IS NOT NULL "
        "ORDER BY t.called_at DESC, t.id DESC LIMIT ?", (today, recent_limit)).fetchall()

    return {
        "doctors": doctors_out,
        "recent_calls": [{"id": r["id"], "token_no": r["token_no"], "room": r["room"],
                          "called_at": r["called_at"]} for r in recent],
    }


def stats_today(conn, doctor_id=None):
    """Stats strip: counts by status, average wait and average consultation (minutes).

    doctor_id=None -> whole clinic (also returns a by_doctor breakdown);
    doctor_id=N    -> just that doctor.
    """
    today = db.today()
    extra, params = "", [today]
    if doctor_id is not None:
        extra, params = " AND doctor_id = ?", [today, doctor_id]

    counts = {"waiting": 0, "called": 0, "done": 0, "skipped": 0}
    for r in conn.execute(
            "SELECT status, COUNT(*) n FROM tokens WHERE visit_date = ?" + extra +
            " GROUP BY status", params):
        counts[r["status"]] = r["n"]

    # wait = registered -> first called; consult = called -> completed
    # julianday difference is in days, so * 1440 gives minutes
    wait = conn.execute(
        "SELECT AVG((julianday(called_at) - julianday(created_at)) * 1440) a "
        "FROM tokens WHERE visit_date = ? AND called_at IS NOT NULL" + extra,
        params).fetchone()["a"]
    consult = conn.execute(
        "SELECT AVG((julianday(completed_at) - julianday(called_at)) * 1440) a "
        "FROM tokens WHERE visit_date = ? AND status = 'done' "
        "AND called_at IS NOT NULL AND completed_at IS NOT NULL" + extra,
        params).fetchone()["a"]

    out = {
        "date": today,
        "total": sum(counts.values()),
        "waiting": counts["waiting"],
        "in_consultation": counts["called"],
        "seen": counts["done"],
        "skipped": counts["skipped"],
        "avg_wait_min": round(wait, 1) if wait is not None else None,
        "avg_consult_min": round(consult, 1) if consult is not None else None,
    }
    if doctor_id is None:
        out["by_doctor"] = [
            {"doctor_id": d["id"], "name": d["name"],
             "waiting": s["waiting"], "seen": s["seen"], "total": s["total"]}
            for d in list_doctors(conn)
            for s in [stats_today(conn, d["id"])]
        ]
    return out
