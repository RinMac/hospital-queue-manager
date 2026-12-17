"""All settings in one place. Override any of them with an environment variable."""
import os
import socket

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.environ.get("QUEUE_DB_PATH", os.path.join(BASE_DIR, "hospital_queue.db"))
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

HOST = os.environ.get("QUEUE_HOST", "0.0.0.0")   # 0.0.0.0 = accept phones on the Wi-Fi
PORT = int(os.environ.get("QUEUE_PORT", "5000"))
DEBUG = False   # never turn this on over shared Wi-Fi (see blueprint section 6)


def _secret_key():
    """Signs the login cookie. Kept in a local file so logins survive a restart."""
    if os.environ.get("QUEUE_SECRET_KEY"):
        return os.environ["QUEUE_SECRET_KEY"]
    path = os.path.join(BASE_DIR, ".secret_key")
    if not os.path.exists(path):
        import secrets
        with open(path, "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


SECRET_KEY = _secret_key()

CLINIC_NAME = os.environ.get("QUEUE_CLINIC_NAME", "City Clinic")

# Staff sign-up code: a receptionist or doctor must enter it on the staff
# sign-up page, so a patient can't make themselves a staff account.
# Change it for real use (env QUEUE_STAFF_CODE) and only tell your staff.
STAFF_SIGNUP_CODE = os.environ.get("QUEUE_STAFF_CODE", "CAREFLOW-STAFF")

# Departments (doctor types) whose doctors share ONE queue: whichever doctor is
# free calls the next patient. Every other department (a specialist) gives each
# doctor their own queue. Matched against departments.code.
SHARED_QUEUE_CODES = set(
    c.strip().upper() for c in os.environ.get("QUEUE_SHARED_CODES", "GEN").split(",") if c.strip())

# When every doctor of the chosen type is on a short break, reception can still
# register patients (they wait). 'off' always blocks. The blueprint's original
# rule (409 when all are on break) is REGISTER_DURING_BREAK = False.
REGISTER_DURING_BREAK = os.environ.get("QUEUE_REGISTER_DURING_BREAK", "1") == "1"

# Priorities: lower number is served first, so SQL can ORDER BY priority.
PRIORITIES = {"emergency": 0, "senior": 1, "normal": 2}
PRIORITY_NAMES = {v: k for k, v in PRIORITIES.items()}
SENIOR_AGE = 60          # age at or above which 'normal' becomes 'senior'
MAX_AGE = 130

DOCTOR_STATUSES = ("available", "break", "off")

ETA_HISTORY = 10         # average over the doctor's last N finished visits
ETA_MIN_SAMPLES = 3      # below this, fall back to doctors.avg_consult_min
DISPLAY_NEXT_COUNT = 3   # "next 3" on the TV display
RECENT_CALLS_COUNT = 5   # recent calls for voice announcements


def lan_ip():
    """The laptop's Wi-Fi IP, so QR links work on phones (never 'localhost').

    Connecting a UDP socket sends no packets; it only makes the OS pick the
    outgoing interface, whose address we read back.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


PUBLIC_BASE_URL = os.environ.get("QUEUE_PUBLIC_BASE_URL") or f"http://{lan_ip()}:{PORT}"
