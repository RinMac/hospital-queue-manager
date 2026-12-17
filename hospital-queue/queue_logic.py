"""THE BRAIN: create tokens, call next, skip, recall, positions and ETAs.

No Flask in here. Every function takes an open sqlite3 connection, so the API,
seed.py and the tests all share exactly the same rules. All SQL lives in repo.py.

Errors are raised as QueueError(status_code, message); app.py turns them into
{"error": message} JSON responses (400 bad input, 404 not found, 409 not allowed now).
"""
import re
import secrets
from datetime import datetime

import config
import repo
from db import transaction

# The token state machine (blueprint section 3). Any other move -> 409.
# "call" (waiting -> called) only happens through call_next(), which picks the
# right token itself, so it is not a public action here.
ALLOWED_MOVES = {
    "done":   ("called", "done"),
    "skip":   ("called", "skipped"),
    "recall": ("skipped", "waiting"),
    "remove": ("waiting", "skipped"),   # reception takes someone off the waiting list
}

_PHONE_RE = re.compile(r"^\d{10}$")


class QueueError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ---- clock (tests replace now() to simulate another day or time) ------------

def now():
    return datetime.now()


def _timestamp():
    return now().isoformat(timespec="seconds")


def _today():
    return now().date().isoformat()


# ---- input checks --------------------------------------------------------------

def _parse_int(value, field):
    if isinstance(value, bool):
        raise QueueError(400, f"{field} must be a whole number")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    raise QueueError(400, f"{field} must be a whole number")


def parse_priority(value):
    """Accepts 'normal'/'senior'/'emergency' (any case) or 0/1/2. Default: normal."""
    if value is None or value == "":
        return config.PRIORITIES["normal"]
    if isinstance(value, str) and value.strip().lower() in config.PRIORITIES:
        return config.PRIORITIES[value.strip().lower()]
    if not isinstance(value, bool) and value in config.PRIORITY_NAMES:
        return value
    raise QueueError(400, "priority must be one of: emergency, senior, normal")


def _validate_registration(data):
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise QueueError(400, "name is required")
    name = name.strip()
    if len(name) > 100:
        raise QueueError(400, "name is too long (max 100 characters)")

    phone = data.get("phone")
    if phone in (None, ""):
        phone = None
    else:
        phone = re.sub(r"[\s-]", "", str(phone))
        if not _PHONE_RE.match(phone):
            raise QueueError(400, "phone must be 10 digits")

    age = data.get("age")
    if age in (None, ""):
        age = None
    else:
        age = _parse_int(age, "age")
        if not 0 <= age <= config.MAX_AGE:
            raise QueueError(400, f"age must be between 0 and {config.MAX_AGE}")

    # Clinic mode: department_id may be left out when there is only one department.
    department_id = data.get("department_id")
    department_id = None if department_id in (None, "") else _parse_int(department_id, "department_id")

    doctor_id = data.get("doctor_id")
    doctor_id = None if doctor_id in (None, "") else _parse_int(doctor_id, "doctor_id")

    priority = parse_priority(data.get("priority"))
    if priority == config.PRIORITIES["normal"] and age is not None and age >= config.SENIOR_AGE:
        priority = config.PRIORITIES["senior"]

    gender = data.get("gender")
    if gender in (None, ""):
        gender = None
    elif not isinstance(gender, str) or gender.strip().lower() not in ("male", "female", "other"):
        raise QueueError(400, "gender must be Male, Female or Other")
    else:
        gender = gender.strip().title()

    patient_id = data.get("patient_id")
    patient_id = None if patient_id in (None, "") else _parse_int(patient_id, "patient_id")

    return {"name": name, "phone": phone, "age": age, "gender": gender,
            "department_id": department_id, "doctor_id": doctor_id, "priority": priority,
            "patient_id": patient_id}


# ---- shaping rows into JSON-ready dicts -------------------------------------------

def _avg_consult_min(conn, doctor):
    samples = repo.recent_consult_minutes(conn, doctor["id"], config.ETA_HISTORY)
    if len(samples) < config.ETA_MIN_SAMPLES:
        return float(doctor["avg_consult_min"])
    return sum(samples) / len(samples)


def _position(conn, token):
    """(people_ahead, eta_min) for a token; (None, None) once it is finished/skipped."""
    if token["status"] == "called":
        return 0, 0
    if token["status"] != "waiting":
        return None, None
    if is_shared(token["department_code"]):
        # Shared queue: the people ahead are spread over the doctors on duty.
        dep_id, day = token["department_id"], token["visit_date"]
        ahead = repo.count_waiting_ahead_in_department(conn, dep_id, day,
                                                       token["priority"], token["id"])
        on_duty = [d for d in repo.list_doctors(conn, dep_id) if d["status"] != "off"]
        if not on_duty:
            return ahead, None
        avg = sum(_avg_consult_min(conn, d) for d in on_duty) / len(on_duty)
        busy = repo.count_busy_doctors(conn, dep_id, day)
        # Everyone ahead must be called, and someone must free up for me
        # (only if no doctor is idle).
        wait_slots = ahead + (1 if busy >= len(on_duty) else 0)
        return ahead, round(wait_slots * avg / len(on_duty))
    ahead = repo.count_waiting_ahead(conn, token["doctor_id"], token["visit_date"],
                                     token["priority"], token["id"])
    doctor = repo.get_doctor(conn, token["doctor_id"])
    busy = repo.current_called_token(conn, token["doctor_id"], token["visit_date"]) is not None
    eta = (ahead + (1 if busy else 0)) * _avg_consult_min(conn, doctor)
    return ahead, round(eta)


def _token_dict(conn, token, base_url=None, with_position=True):
    if token is None:
        return None
    d = {
        "id": token["id"],
        "token_no": token["token_no"],
        "public_code": token["public_code"],
        "priority": config.PRIORITY_NAMES[token["priority"]],
        "status": token["status"],
        "patient_name": token["patient_name"],
        "patient_id": token["patient_id"],
        "patient_phone": token["patient_phone"],
        "patient_age": token["patient_age"],
        "patient_gender": token["patient_gender"],
        "department_id": token["department_id"],
        "department_name": token["department_name"],
        "department_code": token["department_code"],
        "doctor_id": token["doctor_id"],
        "doctor_name": token["doctor_name"],
        "room": token["room"],
        "visit_date": token["visit_date"],
        "created_at": token["created_at"],
        "called_at": token["called_at"],
        "completed_at": token["completed_at"],
        "track_url": f"{(base_url or config.PUBLIC_BASE_URL).rstrip('/')}/t/{token['public_code']}",
    }
    d["shared_queue"] = is_shared(token["department_code"])
    if d["shared_queue"] and token["status"] in ("waiting", "skipped"):
        # Not assigned yet: the doctor is decided when someone calls them.
        d["doctor_id"] = d["doctor_name"] = d["room"] = None
        # who might see them: the doctors of this type who are on duty today
        doctors = repo.list_doctors(conn, token["department_id"])
        d["possible_doctors"] = [doc["name"] for doc in doctors if doc["status"] != "off"]
    d["doctor_notice"] = None
    if token["status"] == "waiting":
        n = _doctor_notice(d, token, doctors if d["shared_queue"] else None)
        d["doctor_notice"] = {"kind": n[0], "text": n[1]} if n else None
    if with_position:
        d["people_ahead"], d["eta_min"] = _position(conn, token)
    return d


def _doctor_notice(d, token, shared_doctors):
    """What a waiting patient should know when reception has set their doctor
    off duty or on break (None when all is normal)."""
    if shared_doctors is not None:
        statuses = [doc["status"] for doc in shared_doctors]
        if not any(s != "off" for s in statuses):
            return ("off", "No doctor is on duty right now. Please ask at the reception desk.")
        if "available" not in statuses:
            return ("break", "The doctors are on a short break. Your place in the queue is kept.")
        return None
    if token["doctor_status"] == "off":
        return ("off", f"{token['doctor_name']} is off duty now. Please ask at the reception desk.")
    if token["doctor_status"] == "break":
        return ("break", f"{token['doctor_name']} is on a short break. Your place in the queue is kept.")
    return None


def _shared_waiting(conn, doctor, today):
    """Waiting count of the shared queue a doctor belongs to, else None."""
    dep = repo.get_department(conn, doctor["department_id"])
    if not is_shared(dep["code"]):
        return None
    return len(repo.waiting_tokens_in_department(conn, dep["id"], today))


def _doctor_dict(doctor, counts=None, shared_waiting=None):
    """waiting_count is the doctor's own queue, or the shared queue for general doctors."""
    c = (counts or {}).get(doctor["id"], {})
    return {
        "id": doctor["id"],
        "name": doctor["name"],
        "department_id": doctor["department_id"],
        "room": doctor["room"],
        "status": doctor["status"],
        "avg_consult_min": doctor["avg_consult_min"],
        "waiting_count": c.get("waiting", 0) if shared_waiting is None else shared_waiting,
    }


def _get_doctor_or_404(conn, doctor_id):
    doctor = repo.get_doctor(conn, doctor_id)
    if doctor is None:
        raise QueueError(404, "Doctor not found")
    return doctor


def is_shared(department_code):
    """General doctors share one queue; a specialist has their own."""
    return department_code.upper() in config.SHARED_QUEUE_CODES


def _department_of(conn, doctor):
    return repo.get_department(conn, doctor["department_id"])


def _waiting_for(conn, doctor, today, limit=None):
    """The queue this doctor calls from, in serving order."""
    dep = _department_of(conn, doctor)
    if is_shared(dep["code"]):
        return repo.waiting_tokens_in_department(conn, dep["id"], today, limit)
    return repo.waiting_tokens(conn, doctor["id"], today, limit)


def _skipped_for(conn, doctor, today):
    dep = _department_of(conn, doctor)
    if is_shared(dep["code"]):
        return repo.skipped_tokens_in_department(conn, dep["id"], today)
    return repo.skipped_tokens(conn, doctor["id"], today)


def _only_department(conn):
    """Clinic mode: the single department, so callers don't need to pass department_id."""
    deps = repo.list_departments(conn)
    if len(deps) != 1:
        raise QueueError(400, "department_id is required")
    return deps[0]


# ---- 4.1 register a patient ----------------------------------------------------

def create_token(conn, data, base_url=None):
    """Register a patient and give them the next token. Returns the token dict."""
    v = _validate_registration(data)
    today, ts = _today(), _timestamp()

    with transaction(conn):   # BEGIN IMMEDIATE: one registration at a time
        if v["department_id"] is None:
            department = _only_department(conn)
        else:
            department = repo.get_department(conn, v["department_id"])
        if department is None:
            raise QueueError(400, "Department not found")

        if v["doctor_id"] is not None:
            doctor = repo.get_doctor(conn, v["doctor_id"])
            if doctor is None or doctor["department_id"] != department["id"]:
                raise QueueError(400, "Doctor not found in this department")
            if doctor["status"] == "off":
                raise QueueError(409, "This doctor is off duty")
            if is_shared(department["code"]):
                raise QueueError(400, "General doctors share one queue; leave doctor_id out")
        else:
            doctor = repo.least_busy_available_doctor(conn, department["id"], today)
            if doctor is None:
                # Every doctor of this type is on a short break: register anyway and
                # let the patient wait (config.REGISTER_DURING_BREAK). 'off' blocks.
                if config.REGISTER_DURING_BREAK:
                    doctor = repo.least_busy_doctor_on_break(conn, department["id"], today)
                if doctor is None:
                    raise QueueError(409, "No doctor available")

        if v["patient_id"] is not None:          # returning patient from the directory
            if repo.get_patient(conn, v["patient_id"]) is None:
                raise QueueError(400, "Patient not found")
            patient_id = v["patient_id"]
            repo.update_patient(conn, patient_id, v["name"], v["phone"], v["age"], v["gender"])
        else:
            patient_id = repo.insert_patient(conn, v["name"], v["phone"], v["age"], ts,
                                             gender=v["gender"])
        seq = repo.next_seq(conn, department["id"], today)
        public_code = secrets.token_urlsafe(6)   # secrets, not random: unguessable
        while repo.get_token_by_code(conn, public_code) is not None:
            public_code = secrets.token_urlsafe(6)

        token_id = repo.insert_token(
            conn, token_no=f"{department['code']}-{seq:03d}", seq=seq,
            public_code=public_code, patient_id=patient_id,
            # In a shared queue this doctor is only a placeholder (the column is
            # NOT NULL); call_next() assigns whoever actually calls the patient.
            department_id=department["id"], doctor_id=doctor["id"],
            priority=v["priority"], visit_date=today, created_at=ts)

        return _token_dict(conn, repo.get_token(conn, token_id), base_url)


def _patient_doctor_choice(conn, department_id, doctor_id):
    """Patients may pick a specialist; in a shared (General) queue a picked
    doctor is ignored, since whichever general doctor is free sees them."""
    if doctor_id in (None, "") or department_id in (None, ""):
        return None
    try:
        dep = repo.get_department(conn, int(department_id))
    except (TypeError, ValueError):
        return doctor_id
    return None if dep is not None and is_shared(dep["code"]) else doctor_id


def self_checkin(conn, data, base_url=None):
    """Patient portal walk-in: same as reception, but a patient can't claim
    emergency (staff decide that). They may pick a specialist doctor; General
    stays one shared queue. Age 60+ still becomes senior."""
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")
    clean = {k: data.get(k) for k in ("name", "phone", "age", "gender", "department_id", "doctor_id")}
    if not clean.get("phone"):
        raise QueueError(400, "phone is required")
    clean["priority"] = "normal"
    clean["doctor_id"] = _patient_doctor_choice(conn, clean.get("department_id"), clean.get("doctor_id"))
    return create_token(conn, clean, base_url)


# ---- patient accounts ---------------------------------------------------------------

def validate_patient_profile(data):
    """name, phone, age, gender for a patient account (same rules as registration)."""
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")
    v = _validate_registration({**data, "department_id": None, "doctor_id": None,
                                "priority": None, "patient_id": None})
    if v["phone"] is None:
        raise QueueError(400, "phone is required")
    return {k: v[k] for k in ("name", "phone", "age", "gender")}


def create_patient(conn, profile):
    return repo.insert_patient(conn, profile["name"], profile["phone"], profile["age"],
                               _timestamp(), gender=profile["gender"])


def patient_profile(conn, patient_id):
    p = repo.get_patient(conn, patient_id)
    if p is None:
        raise QueueError(404, "Patient not found")
    return {"id": p["id"], "patient_code": f"PT-{p['id']:04d}", "name": p["name"],
            "phone": p["phone"], "age": p["age"], "gender": p["gender"]}


def update_patient_profile(conn, patient_id, data):
    profile = validate_patient_profile(data)
    with transaction(conn):
        repo.update_patient(conn, patient_id, profile["name"], profile["phone"],
                            profile["age"], profile["gender"])
    return patient_profile(conn, patient_id)


def patient_details(conn, patient_id, base_url=None):
    """Reception's view of one patient: saved details, account email (if they
    signed up), visit counts and the visit history."""
    p = patient_profile(conn, patient_id)
    patient = repo.get_patient(conn, patient_id)
    account = repo.get_user_by_patient(conn, patient_id)
    visits = _with_notes(conn, [_token_dict(conn, t, base_url, with_position=False)
                                for t in repo.tokens_for_patient(conn, patient_id, limit=100)])
    p.update(created_at=patient["created_at"],
             account_email=account["username"] if account else None,
             visits=visits, visit_count=len(visits),
             seen_count=sum(1 for v in visits if v["status"] == "done"),
             last_visit=visits[0]["visit_date"] if visits else None)
    return p


def my_tokens(conn, patient_id, base_url=None):
    """A logged-in patient's tokens, newest first (today's live ones have a position)."""
    tokens = _with_notes(conn, [_token_dict(conn, t, base_url)
                                for t in repo.tokens_for_patient(conn, patient_id)])
    for t in tokens:   # patients see finished notes only, never the message to reception
        n = t["note"]
        t["note"] = None if n is None or n["pending_reception"] else {
            k: n[k] for k in ("diagnosis", "prescription", "advice", "doctor_name", "updated_at")}
    return tokens


def patient_take_token(conn, patient_id, data, base_url=None):
    """A logged-in patient joins a queue with their saved details. Like walk-in
    check-in: no emergency, one active token per day. A specialist doctor can be
    picked (doctor_id); General is one shared queue, so no doctor is picked there."""
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")
    today = _today()
    for t in repo.tokens_for_patient(conn, patient_id, limit=10):
        if t["visit_date"] == today and t["status"] in ("waiting", "called"):
            raise QueueError(409, f"You already have token {t['token_no']} today")
    p = patient_profile(conn, patient_id)
    return create_token(conn, {"name": p["name"], "phone": p["phone"], "age": p["age"],
                               "gender": p["gender"], "priority": "normal",
                               "department_id": data.get("department_id"),
                               "doctor_id": _patient_doctor_choice(
                                   conn, data.get("department_id"), data.get("doctor_id")),
                               "patient_id": patient_id}, base_url)


# ---- 4.2 the doctor presses Call Next ------------------------------------------

def call_next(conn, doctor_id, base_url=None):
    """Finish the current patient (if any) and call the next one in priority order."""
    today, ts = _today(), _timestamp()
    with transaction(conn):
        doctor = _get_doctor_or_404(conn, doctor_id)
        if doctor["status"] == "off":
            raise QueueError(409, "Doctor is off duty; set status to available first")
        if doctor["status"] == "break":
            repo.update_doctor_status(conn, doctor_id, "available")

        finished = repo.current_called_token(conn, doctor_id, today)
        if finished is not None:
            repo.set_token_status(conn, finished["id"], "done", completed_at=ts)
            finished = repo.get_token(conn, finished["id"])

        waiting = _waiting_for(conn, doctor, today, limit=1)
        now_serving = None
        if waiting:
            repo.assign_doctor(conn, waiting[0]["id"], doctor_id)   # matters for shared queues
            repo.set_token_status(conn, waiting[0]["id"], "called", called_at=ts)
            now_serving = repo.get_token(conn, waiting[0]["id"])

        return {
            "finished": _token_dict(conn, finished, base_url),
            "now_serving": _token_dict(conn, now_serving, base_url),
            "waiting_count": len(_waiting_for(conn, doctor, today)),
        }


# ---- 4.4 status moves: done / skip / recall ------------------------------------

def move_token(conn, token_id, action, base_url=None):
    if action not in ALLOWED_MOVES:
        raise QueueError(400, f"Unknown action '{action}'")
    from_status, to_status = ALLOWED_MOVES[action]
    with transaction(conn):
        token = repo.get_token(conn, token_id)
        if token is None:
            raise QueueError(404, "Token not found")
        if token["status"] != from_status:
            raise QueueError(409, f"Can't {action} a token that is {token['status']}")
        repo.set_token_status(conn, token_id, to_status,
                              completed_at=_timestamp() if action == "done" else None)
        return _token_dict(conn, repo.get_token(conn, token_id), base_url)


def done(conn, token_id, base_url=None):
    return move_token(conn, token_id, "done", base_url)


def remove(conn, token_id, base_url=None):
    """Take a waiting patient off the list (e.g. they left). They go to the
    skipped list without being called, so Recall puts them back."""
    return move_token(conn, token_id, "remove", base_url)


def skip(conn, token_id, base_url=None):
    return move_token(conn, token_id, "skip", base_url)


def recall(conn, token_id, base_url=None):
    """Back to waiting. The token keeps its id, so it returns to its original place."""
    return move_token(conn, token_id, "recall", base_url)


# ---- 4.3 patient phone page ------------------------------------------------------

def get_token_by_code(conn, public_code, base_url=None):
    """Public view for the QR link: no internal id, phone or age."""
    token = repo.get_token_by_code(conn, public_code)
    if token is None:
        raise QueueError(404, "Token not found")
    d = _token_dict(conn, token, base_url)
    for private in ("id", "department_id", "doctor_id", "patient_id", "patient_phone",
                    "patient_age", "patient_gender"):
        d.pop(private)
    if d["shared_queue"] and token["status"] in ("waiting", "skipped"):
        d["doctor_status"] = None
        serving = repo.called_tokens_in_department(conn, token["department_id"],
                                                  token["visit_date"])
        d["now_serving"] = [t["token_no"] for t in serving]
    else:
        d["doctor_status"] = token["doctor_status"]
        serving = repo.current_called_token(conn, token["doctor_id"], token["visit_date"])
        d["now_serving"] = serving["token_no"] if serving else None
    return d


# ---- read-only views ---------------------------------------------------------------

def doctor_queue(conn, doctor_id, base_url=None):
    """Doctor panel: now serving, waiting list in order, skipped list."""
    doctor = _get_doctor_or_404(conn, doctor_id)
    today = _today()
    counts = repo.doctor_queue_counts(conn, today)
    waiting = []
    shared = is_shared(_department_of(conn, doctor)["code"])
    for i, t in enumerate(_waiting_for(conn, doctor, today)):
        d = _token_dict(conn, t, base_url, with_position=False)
        d["people_ahead"] = i
        waiting.append(d)
    return {
        "doctor": _doctor_dict(doctor, counts, _shared_waiting(conn, doctor, today)),
        "shared_queue": shared,
        "now_serving": (_with_notes(conn, [now])[0] if (now := _token_dict(
            conn, repo.current_called_token(conn, doctor_id, today), base_url,
            with_position=False)) else None),
        "waiting": waiting,
        "skipped": [_token_dict(conn, t, base_url, with_position=False)
                    for t in _skipped_for(conn, doctor, today)],
        "done_count": counts.get(doctor_id, {}).get("done", 0),
        # finished today, with their medical-note state, for the "Seen Today" tab
        "seen": _with_notes(conn, [_token_dict(conn, t, base_url, with_position=False)
                                   for t in repo.seen_by_doctor(conn, doctor_id, today)]),
    }


def list_departments(conn, include_empty=False):
    """Doctor types with their doctors and today's queue sizes. A type with no
    doctor is left out, so a specialty only shows up once a doctor of that type
    signs up (General is always there to start with)."""
    today = _today()
    counts = repo.doctor_queue_counts(conn, today)
    out = []
    for dep in repo.list_departments(conn):
        shared = is_shared(dep["code"])
        if not include_empty and dep["code"] != GENERAL_CODE and not repo.list_doctors(conn, dep["id"]):
            continue
        shared_waiting = (len(repo.waiting_tokens_in_department(conn, dep["id"], today))
                          if shared else None)
        doctors = [_doctor_dict(d, counts, shared_waiting)
                   for d in repo.list_doctors(conn, dep["id"])]
        out.append({
            "id": dep["id"], "name": dep["name"], "code": dep["code"],
            "shared_queue": shared,
            "waiting_count": (shared_waiting if shared
                              else sum(d["waiting_count"] for d in doctors)),
            "available_doctors": sum(1 for d in doctors if d["status"] == "available"),
            "doctors": doctors,
        })
    return out


def clinic_info(conn):
    """The clinic: its name and its doctor types (general = shared queue,
    specialists = own queue), each with doctors and queue sizes."""
    return {"name": config.CLINIC_NAME, "departments": list_departments(conn)}


# ---- doctor registration ----------------------------------------------------------

GENERAL_NAME, GENERAL_CODE = "General", "GEN"


def _department_for_type(conn, doctor_type):
    """'general' -> the shared General type; anything else is a specialty that
    gets its own department (created on first use) and so its own queue."""
    if doctor_type.strip().lower() in ("general", "general physician", "gp"):
        dep = repo.get_department_by_code(conn, GENERAL_CODE)
        if dep is None:
            return repo.get_department(conn, repo.insert_department(conn, GENERAL_NAME, GENERAL_CODE))
        return dep
    name = " ".join(doctor_type.split()).title()
    dep = repo.find_department_by_name(conn, name)
    if dep is not None:
        return dep
    base = "".join(ch for ch in name.upper() if ch.isalpha())[:4] or "SPEC"
    if base == GENERAL_CODE or base in config.SHARED_QUEUE_CODES:
        base = base[:3] + "X"
    code, n = base, 2
    while repo.department_code_taken(conn, code):
        code, n = f"{base}{n}", n + 1
    return repo.get_department(conn, repo.insert_department(conn, name, code))


def register_doctor(conn, data):
    """Add a doctor and their login. type is 'general' (shares one queue with the
    other general doctors) or a specialty such as 'Paediatrics' (own queue).
    Body: name, room, type, username, password, avg_consult_min?"""
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")
    name, room, doctor_type = (data.get(k) for k in ("name", "room", "type"))
    for field, value in (("name", name), ("room", room), ("type", doctor_type)):
        if not isinstance(value, str) or not value.strip():
            raise QueueError(400, f"{field} is required")
        if len(value.strip()) > 60:
            raise QueueError(400, f"{field} is too long (max 60 characters)")
    avg = data.get("avg_consult_min", 10)
    if isinstance(avg, bool) or not isinstance(avg, (int, float)) or not 1 <= avg <= 120:
        raise QueueError(400, "avg_consult_min must be a number from 1 to 120")
    import auth   # local import: auth.py pulls in Flask, queue_logic otherwise doesn't
    try:
        username, password = auth.validate_credentials(data.get("username"), data.get("password"))
    except auth.AuthError as e:
        raise QueueError(e.status_code, e.message)
    with transaction(conn):
        dep = _department_for_type(conn, doctor_type)
        doctor_id = repo.insert_doctor(conn, name.strip(), dep["id"], room.strip(),
                                       avg_consult_min=avg)
        try:
            auth.create_user(conn, username, password, "doctor", name.strip(), doctor_id)
        except auth.AuthError as e:
            raise QueueError(e.status_code, e.message)
        d = _doctor_dict(repo.get_doctor(conn, doctor_id),
                         shared_waiting=_shared_waiting(conn, repo.get_doctor(conn, doctor_id), _today()))
        d.update(username=username,
                 type="general" if is_shared(dep["code"]) else dep["name"],
                 department_name=dep["name"], department_code=dep["code"],
                 shared_queue=is_shared(dep["code"]))
        return d


def doctor_details(conn, doctor_id):
    """Reception's edit form: the doctor plus their type and login email."""
    doctor = _get_doctor_or_404(conn, doctor_id)
    dep = repo.get_department(conn, doctor["department_id"])
    user = repo.get_user_by_doctor(conn, doctor_id)
    d = _doctor_dict(doctor)
    d.update(type="general" if is_shared(dep["code"]) else dep["name"],
             department_name=dep["name"], shared_queue=is_shared(dep["code"]),
             username=user["username"] if user else None)
    return d


def update_doctor(conn, doctor_id, data):
    """Reception edits a doctor: name, room, type, avg_consult_min, login email
    (username) and, optionally, a new password. Fields left out stay as they are."""
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")
    import auth
    from werkzeug.security import generate_password_hash
    with transaction(conn):
        doctor = _get_doctor_or_404(conn, doctor_id)
        current = doctor_details(conn, doctor_id)
        name = data.get("name", doctor["name"])
        room = data.get("room", doctor["room"])
        for field, value in (("name", name), ("room", room)):
            if not isinstance(value, str) or not value.strip():
                raise QueueError(400, f"{field} is required")
            if len(value.strip()) > 60:
                raise QueueError(400, f"{field} is too long (max 60 characters)")
        avg = data.get("avg_consult_min", doctor["avg_consult_min"])
        if isinstance(avg, bool) or not isinstance(avg, (int, float)) or not 1 <= avg <= 120:
            raise QueueError(400, "avg_consult_min must be a number from 1 to 120")
        dep_id = doctor["department_id"]
        new_type = data.get("type")
        if new_type is not None:
            if not isinstance(new_type, str) or not new_type.strip() or len(new_type.strip()) > 60:
                raise QueueError(400, "type is required (general or a specialty)")
            dep = _department_for_type(conn, new_type)
            if dep["id"] != dep_id:
                # A specialist's waiting patients belong to their queue; anyone in the
                # room belongs to this doctor. Finish those before changing the type.
                busy = ("waiting", "called") if not current["shared_queue"] else ("called",)
                if repo.count_open_tokens_of_doctor(conn, doctor_id, _today(), busy):
                    raise QueueError(409, "This doctor still has patients today. Change the "
                                          "type after their queue is finished.")
                dep_id = dep["id"]
        repo.update_doctor(conn, doctor_id, name.strip(), dep_id, room.strip(), avg)
        user = repo.get_user_by_doctor(conn, doctor_id)
        if user is not None:
            username = user["username"]
            if data.get("username") not in (None, "", user["username"]):
                try:
                    username = auth.validate_email(data["username"])
                except auth.AuthError as e:
                    raise QueueError(e.status_code, e.message)
                other = repo.get_user_by_username(conn, username)
                if other is not None and other["id"] != user["id"]:
                    raise QueueError(409, "An account with that email already exists")
            repo.update_user_login(conn, user["id"], username, name.strip())
            if data.get("password"):
                try:
                    _, password = auth.validate_credentials(username, data["password"])
                except auth.AuthError as e:
                    raise QueueError(e.status_code, e.message)
                repo.update_password(conn, user["id"], generate_password_hash(password))
        return doctor_details(conn, doctor_id)


def set_doctor_status(conn, doctor_id, status):
    if status not in config.DOCTOR_STATUSES:
        raise QueueError(400, "status must be one of: " + ", ".join(config.DOCTOR_STATUSES))
    with transaction(conn):
        _get_doctor_or_404(conn, doctor_id)
        repo.update_doctor_status(conn, doctor_id, status)
        doctor = repo.get_doctor(conn, doctor_id)
        counts = repo.doctor_queue_counts(conn, _today())
        return _doctor_dict(doctor, counts, _shared_waiting(conn, doctor, _today()))


def display_board(conn):
    """TV screen: per department and doctor, now serving + next 3, plus recent calls."""
    today = _today()
    departments = []
    def detail(tokens):
        # same list with priorities, so the display can highlight emergencies
        return [{"token_no": t["token_no"], "priority": config.PRIORITY_NAMES[t["priority"]]}
                for t in tokens]

    for dep in repo.list_departments(conn):
        shared = is_shared(dep["code"])
        doctors = []
        for doc in repo.list_doctors(conn, dep["id"]):
            serving = repo.current_called_token(conn, doc["id"], today)
            # Shared queue: "next" is shown once for the department, not per doctor.
            nxt = [] if shared else repo.waiting_tokens(conn, doc["id"], today,
                                                         limit=config.DISPLAY_NEXT_COUNT)
            doctors.append({
                "id": doc["id"], "name": doc["name"], "room": doc["room"],
                "status": doc["status"],
                "now_serving": serving["token_no"] if serving else None,
                "now_serving_priority": (config.PRIORITY_NAMES[serving["priority"]]
                                         if serving else None),
                "next": [t["token_no"] for t in nxt],
                "next_detail": detail(nxt),
            })
        dep_next = (repo.waiting_tokens_in_department(conn, dep["id"], today,
                                                      limit=config.DISPLAY_NEXT_COUNT)
                    if shared else [])
        departments.append({"id": dep["id"], "name": dep["name"], "code": dep["code"],
                            "shared_queue": shared,
                            "next": [t["token_no"] for t in dep_next],
                            "next_detail": detail(dep_next),
                            "doctors": doctors})
    recent = [{
        "id": t["id"], "token_no": t["token_no"], "room": t["room"],
        "doctor_name": t["doctor_name"], "department_name": t["department_name"],
        "priority": config.PRIORITY_NAMES[t["priority"]], "called_at": t["called_at"],
    } for t in repo.recent_calls(conn, today, config.RECENT_CALLS_COUNT)]
    return {"departments": departments, "recent_calls": recent}


def _parse_day(day):
    if day in (None, "", "today"):
        return _today()
    try:
        return datetime.strptime(day, "%Y-%m-%d").date().isoformat()
    except (TypeError, ValueError):
        raise QueueError(400, "date must look like 2026-12-20")


def stats_today(conn, day=None):
    """Totals, average wait/consult, and per-doctor counts for a day (default today)."""
    today = _parse_day(day)
    totals = repo.status_totals(conn, today)
    avg = repo.average_minutes(conn, today)

    def r(x):
        return None if x is None else round(x, 1)

    return {
        "date": today,
        "registered": sum(totals.values()),
        "waiting": totals.get("waiting", 0),
        "in_consultation": totals.get("called", 0),
        "seen": totals.get("done", 0),
        "skipped": totals.get("skipped", 0),
        "avg_wait_min": r(avg["avg_wait_min"]),
        "avg_consult_min": r(avg["avg_consult_min"]),
        "doctors": [{"id": d["id"], "name": d["name"], "room": d["room"],
                     "done": d["done"] or 0, "avg_consult_min": r(d["avg_consult_min"])}
                    for d in repo.doctor_day_stats(conn, today)],
    }


def tokens_today(conn, base_url=None, day=None):
    """Reception table: every token of the day (called, waiting, skipped, done)."""
    return [_token_dict(conn, t, base_url)
            for t in repo.tokens_for_day(conn, _parse_day(day))]


def search_patients(conn, text=""):
    return [{"id": p["id"], "patient_code": f"PT-{p['id']:04d}", "name": p["name"],
             "phone": p["phone"], "age": p["age"], "gender": p["gender"],
             "last_visit": p["last_visit"], "visits": p["visits"],
             "account_email": p["account_email"], "created_at": p["created_at"]}
            for p in repo.search_patients(conn, _search_text(text))]


def _search_text(text):
    """'PT-0042' or 'pt42' searches by id 42; anything else by name/phone."""
    text = (text or "").strip()
    m = re.fullmatch(r"(?i)pt-?0*(\d+)", text)
    return m.group(1) if m else text


# ---- medical notes ---------------------------------------------------------------------
# One note per visit. The doctor writes it after the exam, or hands it to
# reception (e.g. a paper prescription) who types it in. Staff see it on the
# patient's page; the patient sees finished notes under My Visits.

NOTE_FIELDS = ("diagnosis", "prescription", "advice")
NOTE_MAX = 2000


def _note_dict(row, doctor_name=None):
    if row is None:
        return None
    return {"token_id": row["token_id"], "diagnosis": row["diagnosis"],
            "prescription": row["prescription"], "advice": row["advice"],
            "pending_reception": bool(row["pending_reception"]),
            "handoff_note": row["handoff_note"],
            "written_by": row["written_by_name"], "written_by_role": row["written_by_role"],
            "doctor_name": doctor_name, "updated_at": row["updated_at"]}


def _with_notes(conn, tokens):
    notes = repo.notes_for_tokens(conn, [t["id"] for t in tokens])
    for t in tokens:
        t["note"] = _note_dict(notes.get(t["id"]), t.get("doctor_name"))
    return tokens


def _note_token(conn, token_id, user):
    """The token a note is for, checked against who is asking."""
    token = repo.get_token(conn, token_id)
    if token is None:
        raise QueueError(404, "Token not found")
    if token["status"] not in ("called", "done"):
        raise QueueError(409, "Notes can be added once the patient has seen the doctor")
    if user["role"] == "doctor" and token["doctor_id"] != user["doctor_id"]:
        raise QueueError(403, "You can only write notes for your own patients")
    return token


def get_note(conn, token_id):
    token = repo.get_token(conn, token_id)
    if token is None:
        raise QueueError(404, "Token not found")
    return _note_dict(repo.get_note_for_token(conn, token_id), token["doctor_name"])


def save_note(conn, token_id, data, user):
    """Doctor (own patient) or reception writes the note. Saving clears the
    'for reception' flag."""
    if not isinstance(data, dict):
        raise QueueError(400, "Request body must be a JSON object")
    values = {}
    for f in NOTE_FIELDS:
        v = data.get(f)
        if v is not None and not isinstance(v, str):
            raise QueueError(400, f"{f} must be text")
        v = (v or "").strip()
        if len(v) > NOTE_MAX:
            raise QueueError(400, f"{f} is too long (max {NOTE_MAX} characters)")
        values[f] = v or None
    if not any(values.values()):
        raise QueueError(400, "Write a diagnosis, prescription or advice")
    with transaction(conn):
        token = _note_token(conn, token_id, user)
        repo.save_note(conn, token_id, token["patient_id"], token["doctor_id"],
                       pending_reception=0, handoff_note=None, written_by=user["id"],
                       now=_timestamp(), **values)
    return get_note(conn, token_id)


def hand_note_to_reception(conn, token_id, data, user):
    """Doctor asks reception to type the notes in (e.g. from a paper slip)."""
    message = (data or {}).get("message") if isinstance(data, dict) else None
    if message is not None and not isinstance(message, str):
        raise QueueError(400, "message must be text")
    message = (message or "").strip()[:500] or None
    with transaction(conn):
        token = _note_token(conn, token_id, user)
        old = repo.get_note_for_token(conn, token_id)
        repo.save_note(conn, token_id, token["patient_id"], token["doctor_id"],
                       diagnosis=old["diagnosis"] if old else None,
                       prescription=old["prescription"] if old else None,
                       advice=old["advice"] if old else None,
                       pending_reception=1, handoff_note=message, written_by=user["id"],
                       now=_timestamp())
    return get_note(conn, token_id)


def pending_notes(conn, base_url=None):
    """Visits whose notes the doctor handed to reception, oldest first."""
    return _with_notes(conn, [_token_dict(conn, t, base_url, with_position=False)
                              for t in repo.pending_notes(conn)])
