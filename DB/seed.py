"""Reset and fill the database with sample data.

    python seed.py                   # the doctor only
    python seed.py --with-patients   # also a demo queue (needs queue_logic.create_token)

Always wipes existing data first: the "one command to reset before the demo".
"""
import argparse
import db

DOCTOR = {"name": "Dr. Mehta", "room": "Room 1", "token_prefix": "T", "avg_consult_min": 10}

# (name, phone, age, priority)  priority: 0 emergency, 1 senior, 2 normal
PATIENTS = [
    ("Anita Desai",  "9876543210", 67, 2),   # auto-upgraded to senior
    ("Rohan Verma",  "9876500001", 34, 2),
    ("Priya Singh",  "9876500002", 29, 2),
    ("Kabir Joshi",  "9876500003", 45, 2),
    ("Meera Pillai", "9876500004", 72, 1),
    ("Arjun Das",    "9876500005", 8,  2),
    ("Vikram Patel", "9876500006", 51, 2),
]


def reset(conn):
    with db.transaction(conn):
        for t in ("tokens", "patients", "doctor"):   # children first (foreign keys)
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM sqlite_sequence")  # ids restart at 1


def seed_doctor(conn):
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO doctor (id, name, room, token_prefix, avg_consult_min) "
            "VALUES (1, :name, :room, :token_prefix, :avg_consult_min)", DOCTOR)


def seed_patients(conn):
    try:
        from queue_logic import create_token
    except ImportError:
        raise SystemExit("--with-patients needs queue_logic.create_token (build step 3). "
                         "The doctor was seeded; run again once it exists.")
    for name, phone, age, priority in PATIENTS:
        create_token(conn, name=name, phone=phone, age=age, priority=priority)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-patients", action="store_true")
    args = ap.parse_args()

    conn = db.connect()
    db.init_db(conn)
    reset(conn)
    seed_doctor(conn)
    print(f"Seeded {DOCTOR['name']} into {db.DB_PATH}")
    if args.with_patients:
        seed_patients(conn)
        print(f"Registered {len(PATIENTS)} demo patients")


if __name__ == "__main__":
    main()
