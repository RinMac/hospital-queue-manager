"""Data access layer: every SQL statement the backend runs lives here.

The schema belongs to the database teammate. queue_logic.py only calls the
functions below, so if a table or column changes, this is the one file to
update. Every function takes an open sqlite3 connection as its first argument
and returns sqlite3.Row objects (dict-like) or plain values.
"""

# A token joined with everything the pages need to show about it.
_TOKEN_SELECT = """
    SELECT t.*,
           p.name  AS patient_name, p.phone AS patient_phone, p.age AS patient_age,
           p.gender AS patient_gender,
           d.name  AS doctor_name,  d.room  AS room, d.status AS doctor_status,
           dep.name AS department_name, dep.code AS department_code
    FROM tokens t
    JOIN patients    p   ON p.id   = t.patient_id
    JOIN doctors     d   ON d.id   = t.doctor_id
    JOIN departments dep ON dep.id = t.department_id
"""


# ---- departments & doctors -------------------------------------------------

def insert_department(conn, name, code):
    cur = conn.execute("INSERT INTO departments (name, code) VALUES (?, ?)", (name, code))
    return cur.lastrowid


def insert_doctor(conn, name, department_id, room, avg_consult_min=10, status="available"):
    cur = conn.execute(
        "INSERT INTO doctors (name, department_id, room, avg_consult_min, status) "
        "VALUES (?, ?, ?, ?, ?)",
        (name, department_id, room, avg_consult_min, status))
    return cur.lastrowid


def get_department(conn, department_id):
    return conn.execute("SELECT * FROM departments WHERE id = ?", (department_id,)).fetchone()


def get_department_by_code(conn, code):
    return conn.execute("SELECT * FROM departments WHERE code = ?", (code,)).fetchone()


def list_departments(conn):
    return conn.execute("SELECT * FROM departments ORDER BY id").fetchall()


def get_doctor(conn, doctor_id):
    return conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()


def list_doctors(conn, department_id=None):
    if department_id is None:
        return conn.execute("SELECT * FROM doctors ORDER BY id").fetchall()
    return conn.execute("SELECT * FROM doctors WHERE department_id = ? ORDER BY id",
                        (department_id,)).fetchall()


def update_doctor(conn, doctor_id, name, department_id, room, avg_consult_min):
    conn.execute("UPDATE doctors SET name = ?, department_id = ?, room = ?, avg_consult_min = ? "
                 "WHERE id = ?", (name, department_id, room, avg_consult_min, doctor_id))


def count_open_tokens_of_doctor(conn, doctor_id, today, statuses):
    marks = ",".join("?" * len(statuses))
    return conn.execute(f"SELECT COUNT(*) AS n FROM tokens WHERE doctor_id = ? AND visit_date = ? "
                        f"AND status IN ({marks})", (doctor_id, today, *statuses)).fetchone()["n"]


def update_doctor_status(conn, doctor_id, status):
    conn.execute("UPDATE doctors SET status = ? WHERE id = ?", (status, doctor_id))


def least_busy_available_doctor(conn, department_id, today):
    return _least_busy_doctor(conn, department_id, today, "available")


def least_busy_doctor_on_break(conn, department_id, today):
    return _least_busy_doctor(conn, department_id, today, "break")


def _least_busy_doctor(conn, department_id, today, status):
    """Doctor with this status in the department with the fewest waiting + called tokens today."""
    return conn.execute("""
        SELECT d.*,
               (SELECT COUNT(*) FROM tokens t
                 WHERE t.doctor_id = d.id AND t.visit_date = :today
                   AND t.status IN ('waiting', 'called')) AS load
        FROM doctors d
        WHERE d.department_id = :dept AND d.status = :status
        ORDER BY load, d.id
        LIMIT 1
    """, {"dept": department_id, "today": today, "status": status}).fetchone()


def doctor_queue_counts(conn, today):
    """{doctor_id: {'waiting': n, 'called': n, 'done': n, 'skipped': n}} for today."""
    counts = {}
    for row in conn.execute("""
        SELECT doctor_id, status, COUNT(*) AS n FROM tokens
        WHERE visit_date = ? GROUP BY doctor_id, status
    """, (today,)):
        counts.setdefault(row["doctor_id"], {})[row["status"]] = row["n"]
    return counts


# ---- patients ----------------------------------------------------------------

def insert_patient(conn, name, phone, age, created_at, gender=None):
    cur = conn.execute(
        "INSERT INTO patients (name, phone, age, gender, created_at) VALUES (?, ?, ?, ?, ?)",
        (name, phone, age, gender, created_at))
    return cur.lastrowid


def update_patient(conn, patient_id, name, phone, age, gender):
    conn.execute("UPDATE patients SET name = ?, phone = ?, age = ?, gender = ? WHERE id = ?",
                 (name, phone, age, gender, patient_id))


def get_patient(conn, patient_id):
    return conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()


def search_patients(conn, text, limit=50):
    """Returning patients by name, phone or id, newest visit first."""
    like = f"%{text}%"
    pid = int(text) if text.isdigit() else -1
    return conn.execute("""
        SELECT p.*, MAX(t.visit_date) AS last_visit, COUNT(t.id) AS visits,
               (SELECT u.username FROM users u WHERE u.patient_id = p.id LIMIT 1) AS account_email
        FROM patients p LEFT JOIN tokens t ON t.patient_id = p.id
        WHERE ? = '' OR p.name LIKE ? OR p.phone LIKE ? OR p.id = ?
           OR p.id IN (SELECT patient_id FROM users WHERE username LIKE ?)
        GROUP BY p.id
        ORDER BY COALESCE(MAX(t.created_at), p.created_at) DESC, p.id DESC
        LIMIT ?
    """, (text, like, like, pid, like, limit)).fetchall()


# ---- tokens ------------------------------------------------------------------

def next_seq(conn, department_id, today):
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM tokens "
        "WHERE department_id = ? AND visit_date = ?", (department_id, today)).fetchone()
    return row["n"]


def insert_token(conn, *, token_no, seq, public_code, patient_id, department_id,
                 doctor_id, priority, visit_date, created_at):
    cur = conn.execute("""
        INSERT INTO tokens (token_no, seq, public_code, patient_id, department_id,
                            doctor_id, priority, status, visit_date, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?)
    """, (token_no, seq, public_code, patient_id, department_id, doctor_id,
          priority, visit_date, created_at))
    return cur.lastrowid


def get_token(conn, token_id):
    return conn.execute(_TOKEN_SELECT + " WHERE t.id = ?", (token_id,)).fetchone()


def get_token_by_code(conn, public_code):
    return conn.execute(_TOKEN_SELECT + " WHERE t.public_code = ?", (public_code,)).fetchone()


def set_token_status(conn, token_id, status, called_at=None, completed_at=None):
    """Change status; a timestamp is only written when one is given."""
    conn.execute("""
        UPDATE tokens SET status = ?,
               called_at    = COALESCE(?, called_at),
               completed_at = COALESCE(?, completed_at)
        WHERE id = ?
    """, (status, called_at, completed_at, token_id))


def current_called_token(conn, doctor_id, today):
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'called'
        ORDER BY t.called_at DESC, t.id DESC LIMIT 1
    """, (doctor_id, today)).fetchone()


def waiting_tokens(conn, doctor_id, today, limit=None):
    """Waiting tokens in serving order: emergency, senior, normal; then lowest id."""
    sql = _TOKEN_SELECT + """
        WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'waiting'
        ORDER BY t.priority, t.id
    """
    params = [doctor_id, today]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def skipped_tokens(conn, doctor_id, today):
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'skipped'
        ORDER BY t.id
    """, (doctor_id, today)).fetchall()


def count_waiting_ahead(conn, doctor_id, today, priority, token_id):
    row = conn.execute("""
        SELECT COUNT(*) AS n FROM tokens
        WHERE doctor_id = ? AND visit_date = ? AND status = 'waiting'
          AND (priority < ? OR (priority = ? AND id < ?))
    """, (doctor_id, today, priority, priority, token_id)).fetchone()
    return row["n"]


def recent_consult_minutes(conn, doctor_id, limit):
    """Consultation lengths (minutes) of the doctor's last `limit` finished visits."""
    rows = conn.execute("""
        SELECT (julianday(completed_at) - julianday(called_at)) * 1440.0 AS minutes
        FROM tokens
        WHERE doctor_id = ? AND status = 'done'
          AND called_at IS NOT NULL AND completed_at IS NOT NULL
        ORDER BY completed_at DESC, id DESC
        LIMIT ?
    """, (doctor_id, limit)).fetchall()
    return [r["minutes"] for r in rows]


def recent_calls(conn, today, limit):
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.visit_date = ? AND t.called_at IS NOT NULL
        ORDER BY t.called_at DESC, t.id DESC LIMIT ?
    """, (today, limit)).fetchall()


def status_totals(conn, today):
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM tokens WHERE visit_date = ? GROUP BY status",
        (today,)).fetchall()
    return {r["status"]: r["n"] for r in rows}


def average_minutes(conn, today):
    """Average wait (created -> called) and consult (called -> completed) for today."""
    return conn.execute("""
        SELECT
          AVG(CASE WHEN called_at IS NOT NULL
                   THEN (julianday(called_at) - julianday(created_at)) * 1440.0 END)
            AS avg_wait_min,
          AVG(CASE WHEN status = 'done' AND completed_at IS NOT NULL
                   THEN (julianday(completed_at) - julianday(called_at)) * 1440.0 END)
            AS avg_consult_min
        FROM tokens WHERE visit_date = ?
    """, (today,)).fetchone()


# ---- shared queues (general doctors): the queue belongs to the department ----

def waiting_tokens_in_department(conn, department_id, today, limit=None):
    sql = _TOKEN_SELECT + """
        WHERE t.department_id = ? AND t.visit_date = ? AND t.status = 'waiting'
        ORDER BY t.priority, t.id
    """
    params = [department_id, today]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def skipped_tokens_in_department(conn, department_id, today):
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.department_id = ? AND t.visit_date = ? AND t.status = 'skipped'
        ORDER BY t.id
    """, (department_id, today)).fetchall()


def count_waiting_ahead_in_department(conn, department_id, today, priority, token_id):
    row = conn.execute("""
        SELECT COUNT(*) AS n FROM tokens
        WHERE department_id = ? AND visit_date = ? AND status = 'waiting'
          AND (priority < ? OR (priority = ? AND id < ?))
    """, (department_id, today, priority, priority, token_id)).fetchone()
    return row["n"]


def count_busy_doctors(conn, department_id, today):
    """Doctors in the department who are with a patient right now."""
    row = conn.execute("""
        SELECT COUNT(DISTINCT doctor_id) AS n FROM tokens
        WHERE department_id = ? AND visit_date = ? AND status = 'called'
    """, (department_id, today)).fetchone()
    return row["n"]


def assign_doctor(conn, token_id, doctor_id):
    conn.execute("UPDATE tokens SET doctor_id = ? WHERE id = ?", (doctor_id, token_id))


def called_tokens_in_department(conn, department_id, today):
    """Tokens being seen right now in the department (one per busy doctor)."""
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.department_id = ? AND t.visit_date = ? AND t.status = 'called'
        ORDER BY t.called_at DESC, t.id DESC
    """, (department_id, today)).fetchall()


def find_department_by_name(conn, name):
    return conn.execute("SELECT * FROM departments WHERE lower(name) = lower(?)",
                        (name,)).fetchone()


def department_code_taken(conn, code):
    return conn.execute("SELECT 1 FROM departments WHERE code = ?", (code,)).fetchone() is not None


def seen_by_doctor(conn, doctor_id, day):
    """Patients this doctor finished today, latest first."""
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.doctor_id = ? AND t.visit_date = ? AND t.status = 'done'
        ORDER BY t.completed_at DESC, t.id DESC
    """, (doctor_id, day)).fetchall()


def tokens_for_day(conn, day):
    """Every token of the day for the reception table, in serving order."""
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.visit_date = ?
        ORDER BY CASE t.status WHEN 'called' THEN 0 WHEN 'waiting' THEN 1
                               WHEN 'skipped' THEN 2 ELSE 3 END,
                 t.priority, t.id
    """, (day,)).fetchall()


def doctor_day_stats(conn, day):
    """Per doctor: visits done and average consult minutes on that day."""
    return conn.execute("""
        SELECT d.id, d.name, d.room, d.department_id,
               SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END) AS done,
               AVG(CASE WHEN t.status = 'done' AND t.completed_at IS NOT NULL
                        THEN (julianday(t.completed_at) - julianday(t.called_at)) * 1440.0 END)
                 AS avg_consult_min
        FROM doctors d
        LEFT JOIN tokens t ON t.doctor_id = d.id AND t.visit_date = ?
        GROUP BY d.id ORDER BY d.id
    """, (day,)).fetchall()


# ---- staff users -------------------------------------------------------------

def insert_user(conn, username, password_hash, role, display_name, created_at,
                doctor_id=None, patient_id=None):
    cur = conn.execute("""
        INSERT INTO users (username, password_hash, role, doctor_id, patient_id,
                           display_name, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (username, password_hash, role, doctor_id, patient_id, display_name, created_at))
    return cur.lastrowid


def tokens_for_patient(conn, patient_id, limit=30):
    return conn.execute(_TOKEN_SELECT + """
        WHERE t.patient_id = ? ORDER BY t.id DESC LIMIT ?
    """, (patient_id, limit)).fetchall()


def get_user_by_doctor(conn, doctor_id):
    return conn.execute("SELECT * FROM users WHERE doctor_id = ? ORDER BY id LIMIT 1",
                        (doctor_id,)).fetchone()


def update_user_login(conn, user_id, username, display_name):
    conn.execute("UPDATE users SET username = ?, display_name = ? WHERE id = ?",
                 (username, display_name, user_id))


def get_user_by_patient(conn, patient_id):
    return conn.execute("SELECT * FROM users WHERE patient_id = ? ORDER BY id LIMIT 1",
                        (patient_id,)).fetchone()


def get_user(conn, user_id):
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_username(conn, username):
    return conn.execute("SELECT * FROM users WHERE lower(username) = lower(?)",
                        (username,)).fetchone()


def update_password(conn, user_id, password_hash):
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))


# ---- medical notes ---------------------------------------------------------------------

def get_note_for_token(conn, token_id):
    return conn.execute("""
        SELECT n.*, u.display_name AS written_by_name, u.role AS written_by_role
        FROM visit_notes n LEFT JOIN users u ON u.id = n.written_by
        WHERE n.token_id = ?""", (token_id,)).fetchone()


def notes_for_tokens(conn, token_ids):
    if not token_ids:
        return {}
    marks = ",".join("?" * len(token_ids))
    rows = conn.execute(f"""
        SELECT n.*, u.display_name AS written_by_name, u.role AS written_by_role
        FROM visit_notes n LEFT JOIN users u ON u.id = n.written_by
        WHERE n.token_id IN ({marks})""", tuple(token_ids)).fetchall()
    return {r["token_id"]: r for r in rows}


def save_note(conn, token_id, patient_id, doctor_id, *, diagnosis, prescription, advice,
              pending_reception, handoff_note, written_by, now):
    """Insert or replace the note of a visit (one per token)."""
    conn.execute("""
        INSERT INTO visit_notes (token_id, patient_id, doctor_id, diagnosis, prescription, advice,
                                 pending_reception, handoff_note, written_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(token_id) DO UPDATE SET
            diagnosis = excluded.diagnosis, prescription = excluded.prescription,
            advice = excluded.advice, pending_reception = excluded.pending_reception,
            handoff_note = excluded.handoff_note, written_by = excluded.written_by,
            updated_at = excluded.updated_at
    """, (token_id, patient_id, doctor_id, diagnosis, prescription, advice,
          pending_reception, handoff_note, written_by, now, now))


def pending_notes(conn):
    return conn.execute(_TOKEN_SELECT.replace("FROM tokens t", "FROM visit_notes n JOIN tokens t ON t.id = n.token_id", 1) + """
        WHERE n.pending_reception = 1 ORDER BY n.updated_at""").fetchall()
