-- Clinic Token Queue: database schema (SQLite), clinic with 2 doctors.
-- Run via db.init_db(). Safe to re-run: every statement is IF NOT EXISTS.

CREATE TABLE IF NOT EXISTS doctors (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    room            TEXT NOT NULL,                      -- 'Room 1'
    token_prefix    TEXT NOT NULL UNIQUE,               -- 'A' -> tokens look like 'A-007'
    status          TEXT NOT NULL DEFAULT 'available'
                    CHECK (status IN ('available','break','off')),
    avg_consult_min REAL NOT NULL DEFAULT 10 CHECK (avg_consult_min > 0)  -- starting guess for ETA
);

CREATE TABLE IF NOT EXISTS patients (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL CHECK (length(trim(name)) > 0),
    phone      TEXT,
    age        INTEGER CHECK (age IS NULL OR age BETWEEN 0 AND 130),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tokens (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    token_no     TEXT NOT NULL,                 -- 'A-007' (shown to people)
    seq          INTEGER NOT NULL,              -- 7 (used to make the next number)
    public_code  TEXT NOT NULL UNIQUE,          -- 'x7k2m9Qa' (secret link for QR)
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    doctor_id    INTEGER NOT NULL REFERENCES doctors(id),
    priority     INTEGER NOT NULL DEFAULT 2
                 CHECK (priority IN (0,1,2)),   -- 0 emergency, 1 senior, 2 normal
    status       TEXT NOT NULL DEFAULT 'waiting'
                 CHECK (status IN ('waiting','called','done','skipped')),
    visit_date   TEXT NOT NULL,                 -- '2026-12-20' (daily reset)
    created_at   TEXT NOT NULL,
    called_at    TEXT,
    completed_at TEXT,
    UNIQUE (doctor_id, visit_date, seq)         -- numbering is per doctor, per day
);

-- "next waiting token for doctor X today", ordered by priority then arrival
CREATE INDEX IF NOT EXISTS idx_tokens_queue
    ON tokens (doctor_id, visit_date, status, priority, id);

-- display board "recent calls" and stats
CREATE INDEX IF NOT EXISTS idx_tokens_called
    ON tokens (visit_date, called_at);

-- ---------------------------------------------------------------------------
-- Safety nets enforced by the database itself.
-- ---------------------------------------------------------------------------

-- Only the moves in the state machine are legal:
--   waiting -> called -> done
--   called  -> skipped -> waiting (recall)
-- queue_logic.py checks ALLOWED_MOVES first and returns 409; this is the backstop.
CREATE TRIGGER IF NOT EXISTS trg_tokens_status_moves
BEFORE UPDATE OF status ON tokens
WHEN NEW.status IS NOT OLD.status
 AND NOT (
        (OLD.status = 'waiting' AND NEW.status = 'called')
     OR (OLD.status = 'called'  AND NEW.status IN ('done','skipped'))
     OR (OLD.status = 'skipped' AND NEW.status = 'waiting')
 )
BEGIN
    SELECT RAISE(ABORT, 'illegal token status change');
END;

-- Identity fields never change after creation (token_no contains the doctor's
-- prefix, so a token also can't be moved to the other doctor).
CREATE TRIGGER IF NOT EXISTS trg_tokens_immutable
BEFORE UPDATE OF token_no, seq, public_code, patient_id, doctor_id, visit_date ON tokens
BEGIN
    SELECT RAISE(ABORT, 'token identity fields are immutable');
END;
