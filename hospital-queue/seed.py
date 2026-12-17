"""Reset the database.

    python seed.py                   # real start: empty clinic, only the reception login.
                                     #   Reception then adds the doctors (+ button).
    python seed.py --clean           # keep the database and the staff you added, but delete
                                     #   every patient, visit and note, and the demo doctors
    python seed.py --demo            # demo: 2 general doctors sharing one queue + demo logins
    python seed.py --demo --mixed    # demo: 1 general doctor + 1 specialist
    python seed.py --with-patients   # demo plus a morning of sample patients
    python seed.py --hospital ...    # hospital mode (on hold): 4 departments, 6 doctors

WARNING: deletes the existing database file first.
"""
import argparse
import os

import auth
import config
import db
import queue_logic as q
import repo

# Clinic setups: (department name, code, [(doctor, room, avg minutes)]).
# Code GEN = general doctors, who share one queue (config.SHARED_QUEUE_CODES).
CLINIC_SETUPS = {
    # default: 2 general doctors, one shared queue
    "general": [("General", "GEN", [("Dr. Sharma", "Room 1", 10), ("Dr. Iyer", "Room 2", 10)])],
    # 1 general doctor + 1 specialist, each with their own queue
    "mixed": [("General", "GEN", [("Dr. Sharma", "Room 1", 10)]),
              ("Paediatrics", "PAED", [("Dr. Nair", "Room 2", 15)])],
}

# (name, phone, age, priority, department code)
CLINIC_PATIENTS = [
    ("Ravi Kumar", "9876500001", 34, "normal", "GEN"),
    ("Sunita Patil", "9876500002", 71, "normal", "GEN"),     # auto senior
    ("Arjun Singh", "9876500003", 25, "normal", "GEN"),
    ("Meera Joshi", "9876500004", 45, "normal", "GEN"),
    ("Anita Desai", "9876500005", 67, "normal", "GEN"),      # auto senior
    ("Vikram Shah", "9876500006", 52, "normal", "GEN"),
    ("Farah Khan", "9876500007", 58, "normal", "GEN"),
    ("Kiran Reddy", "9876500009", 29, "normal", "GEN"),
    ("Baby Aarav", "9876500012", 2, "normal", "PAED"),
    ("Kabir Das", "9876500014", 11, "emergency", "PAED"),
]

# ---- hospital mode (on hold) ----
DEPARTMENTS = [
    ("General Medicine", "GEN", [("Dr. Sharma", "Room 1", 8), ("Dr. Iyer", "Room 2", 8)]),
    ("Cardiology", "CARD", [("Dr. Mehta", "Room 3", 15), ("Dr. Rao", "Room 4", 15)]),
    ("Orthopaedics", "ORTH", [("Dr. Kapoor", "Room 5", 12)]),
    ("Paediatrics", "PAED", [("Dr. Nair", "Room 6", 10)]),
]

# (name, phone, age, department code, priority)
PATIENTS = [
    ("Ravi Kumar", "9876500001", 34, "GEN", "normal"),
    ("Sunita Patil", "9876500002", 71, "GEN", "normal"),     # auto senior
    ("Arjun Singh", "9876500003", 25, "GEN", "normal"),
    ("Meera Joshi", "9876500004", 45, "GEN", "normal"),
    ("Anita Desai", "9876500005", 67, "CARD", "normal"),     # auto senior
    ("Vikram Shah", "9876500006", 52, "CARD", "normal"),
    ("Farah Khan", "9876500007", 58, "CARD", "normal"),
    ("Rahul Verma", "9876500008", 39, "CARD", "normal"),
    ("Kiran Reddy", "9876500009", 29, "ORTH", "normal"),
    ("Deepak Gupta", "9876500010", 63, "ORTH", "normal"),
    ("Pooja Nair", "9876500011", 31, "ORTH", "normal"),
    ("Baby Aarav", "9876500012", 2, "PAED", "normal"),
    ("Isha Menon", "9876500013", 8, "PAED", "normal"),
    ("Kabir Das", "9876500014", 11, "PAED", "emergency"),
]


# Demo logins. Change them with environment variables before a real deployment.
EMAIL_DOMAIN = os.environ.get("QUEUE_EMAIL_DOMAIN", "careflow.clinic")
RECEPTION_LOGIN = (f"reception@{EMAIL_DOMAIN}",
                   os.environ.get("QUEUE_RECEPTION_PASSWORD", "reception123"))
DOCTOR_PASSWORD = os.environ.get("QUEUE_DOCTOR_PASSWORD", "doctor123")
PATIENT_LOGIN = (f"patient@{EMAIL_DOMAIN}", os.environ.get("QUEUE_PATIENT_PASSWORD", "patient123"))


def doctor_username(name):
    """'Dr. Arjun Mehta' -> 'mehta@careflow.clinic'"""
    return name.replace("Dr.", "").split()[-1].lower() + "@" + EMAIL_DOMAIN


def create_reception_login(conn):
    with db.transaction(conn):
        if repo.get_user_by_username(conn, RECEPTION_LOGIN[0]) is None:
            auth.create_user(conn, *RECEPTION_LOGIN, "reception", "Front Desk")


def seed_empty(conn):
    """A fresh clinic with no people at all: only the General doctor type.
    The receptionist signs up at /signup/staff, adds the doctors, and patients
    sign up themselves."""
    db.init_schema(conn)
    with db.transaction(conn):
        if repo.get_department_by_code(conn, "GEN") is None:
            repo.insert_department(conn, "General", "GEN")


def demo_doctor_names():
    names = {n for _, _, docs in DEPARTMENTS for n, _, _ in docs}
    names |= {n for setup in CLINIC_SETUPS.values() for _, _, docs in setup for n, _, _ in docs}
    return names


def clean(conn):
    """Start using the clinic for real without losing the staff accounts:
    deletes all patients (and patient logins), tokens and notes, and the demo
    doctors with their demo logins. Doctors and receptionists you added stay."""
    db.init_schema(conn)
    demo_logins = {doctor_username(n) for n in demo_doctor_names()} | {PATIENT_LOGIN[0]}
    with db.transaction(conn):
        conn.execute("DELETE FROM visit_notes")
        conn.execute("DELETE FROM tokens")
        conn.execute("DELETE FROM users WHERE role = 'patient'")
        conn.execute("DELETE FROM patients")
        demo_ids = []
        for d in repo.list_doctors(conn):
            user = repo.get_user_by_doctor(conn, d["id"])
            if d["name"] in demo_doctor_names() and (user is None or user["username"] in demo_logins):
                demo_ids.append(d["id"])
        for doctor_id in demo_ids:
            conn.execute("DELETE FROM users WHERE doctor_id = ?", (doctor_id,))
            conn.execute("DELETE FROM doctors WHERE id = ?", (doctor_id,))
        conn.execute("DELETE FROM departments WHERE code != 'GEN' AND id NOT IN "
                     "(SELECT department_id FROM doctors)")
        if repo.get_department_by_code(conn, "GEN") is None:
            repo.insert_department(conn, "General", "GEN")
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('patients', 'tokens', 'visit_notes')")
    create_reception_login(conn)
    return len(demo_ids)


def create_logins(conn):
    """Demo: reception account, one login per doctor (username = surname), a demo patient."""
    with db.transaction(conn):
        if repo.get_user_by_username(conn, RECEPTION_LOGIN[0]) is None:
            auth.create_user(conn, *RECEPTION_LOGIN, "reception", "Front Desk")
        for d in repo.list_doctors(conn):
            username = doctor_username(d["name"])
            if repo.get_user_by_username(conn, username) is None:
                auth.create_user(conn, username, DOCTOR_PASSWORD, "doctor", d["name"], d["id"])
        if repo.get_user_by_username(conn, PATIENT_LOGIN[0]) is None:   # a demo patient
            pid = repo.insert_patient(conn, "Demo Patient", "9000000001", 35,
                                      q._timestamp(), gender="Female")
            auth.create_user(conn, *PATIENT_LOGIN, "patient", "Demo Patient", patient_id=pid)


# Sample genders for the demo patients (by name)
GENDERS = {"Ravi Kumar": "Male", "Sunita Patil": "Female", "Arjun Singh": "Male",
           "Meera Joshi": "Female", "Anita Desai": "Female", "Vikram Shah": "Male",
           "Farah Khan": "Female", "Kiran Reddy": "Male", "Baby Aarav": "Male",
           "Kabir Das": "Male", "Deepak Gupta": "Male", "Pooja Nair": "Female",
           "Isha Menon": "Female", "Rahul Verma": "Male"}


def seed_clinic(conn, with_patients=False, setup="general"):
    db.init_schema(conn)
    departments = CLINIC_SETUPS[setup]
    codes = {}
    with db.transaction(conn):
        for name, code, doctors in departments:
            codes[code] = repo.insert_department(conn, name, code)
            for doc_name, room, avg in doctors:
                repo.insert_doctor(conn, doc_name, codes[code], room, avg_consult_min=avg)
    create_logins(conn)
    if with_patients:
        for name, phone, age, priority, code in CLINIC_PATIENTS:
            q.create_token(conn, {"name": name, "phone": phone, "age": age, "priority": priority,
                                  "gender": GENDERS.get(name),
                                  "department_id": codes.get(code, codes["GEN"])})
        for doctor in repo.list_doctors(conn):       # each doctor has called someone
            q.call_next(conn, doctor["id"])
    return codes


def seed(conn, with_patients=False):
    """Hospital mode: several departments."""
    db.init_schema(conn)
    codes = {}
    with db.transaction(conn):
        for name, code, doctors in DEPARTMENTS:
            dep_id = repo.insert_department(conn, name, code)
            codes[code] = dep_id
            for doc_name, room, avg in doctors:
                repo.insert_doctor(conn, doc_name, dep_id, room, avg_consult_min=avg)
    create_logins(conn)
    if with_patients:
        for name, phone, age, code, priority in PATIENTS:
            q.create_token(conn, {"name": name, "phone": phone, "age": age,
                                  "gender": GENDERS.get(name),
                                  "department_id": codes[code], "priority": priority})
        # Start the day: each doctor has called their first patient.
        for doctor in repo.list_doctors(conn):
            q.call_next(conn, doctor["id"])
    return codes


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--with-patients", action="store_true",
                        help="also register sample patients for the demo")
    parser.add_argument("--clean", action="store_true",
                        help="keep staff you added; delete all patients, visits, notes and demo doctors")
    parser.add_argument("--demo", action="store_true",
                        help="add demo doctors and logins (default: empty clinic)")
    parser.add_argument("--mixed", action="store_true",
                        help="clinic with 1 general doctor + 1 specialist (own queue)")
    parser.add_argument("--hospital", action="store_true",
                        help="hospital mode (several departments) instead of one clinic")
    parser.add_argument("--db", default=config.DB_PATH, help="database file to reset")
    args = parser.parse_args()

    if args.clean:
        conn = db.connect(args.db)
        try:
            removed = clean(conn)
            print(f"Cleaned {args.db}: no patients or visits left, {removed} demo doctor(s) removed.")
            print("  Staff accounts kept:")
            for u in conn.execute("SELECT username, role, display_name FROM users ORDER BY role, id"):
                print(f"    {u['role']:<9} {u['username']:<30} ({u['display_name']})")
        finally:
            conn.close()
        return
    for suffix in ("", "-journal", "-wal", "-shm"):
        if os.path.exists(args.db + suffix):
            os.remove(args.db + suffix)
    conn = db.connect(args.db)
    try:
        if not (args.demo or args.with_patients or args.mixed or args.hospital):
            seed_empty(conn)
        elif args.hospital:
            seed(conn, with_patients=args.with_patients)
        else:
            seed_clinic(conn, with_patients=args.with_patients,
                        setup="mixed" if args.mixed else "general")
        print(f"Seeded {args.db}")
        print(f"  doctor types/departments: {len(repo.list_departments(conn))}, "
              f"doctors: {len(repo.list_doctors(conn))}")
        if args.with_patients:
            print(f"  patients today: {q.stats_today(conn)['registered']}")
        print("\n  Logins (change before real use):" if args.demo or args.with_patients or args.mixed
              or args.hospital else "\n  No accounts yet. The receptionist signs up at /signup/staff.")
        for u in conn.execute("SELECT username, role, display_name FROM users ORDER BY id"):
            pw = {"reception": RECEPTION_LOGIN[1], "doctor": DOCTOR_PASSWORD,
                  "patient": PATIENT_LOGIN[1]}[u["role"]]
            print(f"    {u['role']:<9} {u['username']:<26} / {pw}   ({u['display_name']})")
        print(f"\n  Staff sign-up code (/signup/staff): {config.STAFF_SIGNUP_CODE}"
              "   (set QUEUE_STAFF_CODE to change it)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
