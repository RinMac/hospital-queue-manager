-- Clinic Token Queue schema (Section 2 of the blueprint).
-- Owned by the database teammate. Their DB.zip (Dec 17) was written for a
-- one-doctor clinic; its constraints, triggers and indexes are merged in here
-- on top of the multi-doctor tables (departments, doctors, users).
-- The backend only touches these tables through repo.py.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS departments (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,          -- 'Cardiology'
    code TEXT NOT NULL UNIQUE           -- 'CARD' (token prefix)
);

CREATE TABLE IF NOT EXISTS doctors (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    department_id   INTEGER NOT NULL REFERENCES departments(id),
    room            TEXT NOT NULL,                 -- 'Room 2'
    status          TEXT NOT NULL DEFAULT 'available'
                    CHECK (status IN ('available','break','off')),
    avg_consult_min REAL NOT NULL DEFAULT 10 CHECK (avg_consult_min > 0)  -- starting guess for ETA
);

CREATE TABLE IF NOT EXISTS patients (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL CHECK (length(trim(name)) > 0),
    phone      TEXT,
    age        INTEGER CHECK (age IS NULL OR age BETWEEN 0 AND 130),
    gender     TEXT,                 -- 'Male' / 'Female' / 'Other' (optional)
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tokens (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    token_no      TEXT NOT NULL,        -- 'CARD-007' (shown to people)
    seq           INTEGER NOT NULL,     -- 7 (used to make the next number)
    public_code   TEXT NOT NULL UNIQUE, -- secret link for the QR code
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    department_id INTEGER NOT NULL REFERENCES departments(id),
    doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
    priority      INTEGER NOT NULL DEFAULT 2
                  CHECK (priority IN (0,1,2)), -- 0 emergency, 1 senior, 2 normal
    status        TEXT NOT NULL DEFAULT 'waiting'
                  CHECK (status IN ('waiting','called','done','skipped')),
    visit_date    TEXT NOT NULL,        -- '2026-12-20' (daily reset)
    created_at    TEXT NOT NULL,
    called_at     TEXT,
    completed_at  TEXT,
    UNIQUE (department_id, visit_date, seq)
);

-- Logins for everyone. username is the email address people sign in with.
-- Patients may also use the app without an account (walk-in + secret QR link).
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,              -- email, e.g. reception@careflow.clinic
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('reception','doctor','patient')),
    doctor_id     INTEGER REFERENCES doctors(id),    -- set for role 'doctor'
    patient_id    INTEGER REFERENCES patients(id),   -- set for role 'patient'
    display_name  TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tokens_queue
    ON tokens (doctor_id, visit_date, status, priority, id);

-- display board "recent calls" and stats (from DB.zip)
CREATE INDEX IF NOT EXISTS idx_tokens_called
    ON tokens (visit_date, called_at);

-- shared queue: "next waiting token of this doctor type today"
CREATE INDEX IF NOT EXISTS idx_tokens_department
    ON tokens (department_id, visit_date, status, priority, id);

-- ---------------------------------------------------------------------------
-- Safety nets enforced by the database itself (from DB.zip).
-- queue_logic.py checks ALLOWED_MOVES first and returns 409; these are the backstop.
-- ---------------------------------------------------------------------------

-- Only the moves in the state machine are legal:
--   waiting -> called -> done
--   called  -> skipped -> waiting (recall)
--   waiting -> skipped (reception removes someone from the waiting list)
CREATE TRIGGER IF NOT EXISTS trg_tokens_status_moves
BEFORE UPDATE OF status ON tokens
WHEN NEW.status IS NOT OLD.status
 AND NOT (
        (OLD.status = 'waiting' AND NEW.status = 'called')
     OR (OLD.status = 'called'  AND NEW.status IN ('done','skipped'))
     OR (OLD.status = 'skipped' AND NEW.status = 'waiting')
     OR (OLD.status = 'waiting' AND NEW.status = 'skipped')
 )
BEGIN
    SELECT RAISE(ABORT, 'illegal token status change');
END;

-- Identity fields of a token never change after creation.
-- (doctor_id is left out on purpose: on a shared General queue the doctor is
-- assigned when someone calls the token.)
CREATE TRIGGER IF NOT EXISTS trg_tokens_immutable
BEFORE UPDATE OF token_no, seq, public_code, patient_id, department_id, visit_date ON tokens
BEGIN
    SELECT RAISE(ABORT, 'token identity fields are immutable');
END;

-- Medical notes: one per visit (token), written by the doctor after the exam,
-- or handed to reception to type in (pending_reception = 1 until they do).
-- Staff see them on the patient's page; the patient sees their own in My Visits.
CREATE TABLE IF NOT EXISTS visit_notes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id          INTEGER NOT NULL UNIQUE REFERENCES tokens(id),
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    doctor_id         INTEGER REFERENCES doctors(id),
    diagnosis         TEXT,
    prescription      TEXT,
    advice            TEXT,                     -- advice / follow-up
    pending_reception INTEGER NOT NULL DEFAULT 0 CHECK (pending_reception IN (0,1)),
    handoff_note      TEXT,                     -- doctor's message to reception
    written_by        INTEGER REFERENCES users(id),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_visit_notes_patient ON visit_notes (patient_id);
CREATE INDEX IF NOT EXISTS idx_visit_notes_pending ON visit_notes (pending_reception);
