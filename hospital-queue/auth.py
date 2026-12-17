"""Email login for reception, doctors and patients.

Receptionists sign up on /signup/staff with the clinic's staff code; doctors
get their login from reception (Add Doctor); patients sign up on /signup. The system knows each email's role, so at
login a patient email is refused on the Receptionist or Doctor button, and
staff tabs always check the role. Walk-in patients need no account (QR link),
and the waiting-room display is public.

Passwords are stored as salted hashes (werkzeug). The login lives in Flask's
signed session cookie.
"""
import functools
import re
from datetime import datetime

from flask import Blueprint, g, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import repo

ROLES = ("reception", "doctor", "patient")
STAFF = ("reception", "doctor")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9._@+-]{3,80}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ---- plain functions (used by seed.py, tests and queue_logic) --------------------

def validate_credentials(username, password):
    """username is normally an email address; stored lower-case."""
    if not isinstance(username, str) or not _USERNAME_RE.match(username.strip()):
        raise AuthError(400, "Enter a valid email address")
    if not isinstance(password, str) or len(password) < 6:
        raise AuthError(400, "Password must be at least 6 characters")
    return username.strip().lower(), password


def validate_email(email):
    if not isinstance(email, str) or not _EMAIL_RE.match(email.strip()) or len(email) > 80:
        raise AuthError(400, "Enter a valid email address")
    return email.strip().lower()


def create_user(conn, username, password, role, display_name, doctor_id=None, patient_id=None):
    """Add a login. Call inside a transaction when it must go with other writes."""
    username, password = validate_credentials(username, password)
    if role not in ROLES:
        raise AuthError(400, "role must be reception, doctor or patient")
    if repo.get_user_by_username(conn, username) is not None:
        raise AuthError(409, "An account with that email already exists")
    return repo.insert_user(conn, username, generate_password_hash(password), role,
                            display_name, datetime.now().isoformat(timespec="seconds"),
                            doctor_id=doctor_id, patient_id=patient_id)


def authenticate(conn, username, password):
    user = repo.get_user_by_username(conn, (username or "").strip())
    if user is None or not check_password_hash(user["password_hash"], password or ""):
        raise AuthError(401, "Wrong email or password")
    return user


ROLE_LABELS = {"reception": "a receptionist", "doctor": "a doctor", "patient": "a patient"}
_ROLE_ALIASES = {"receptionist": "reception", "reception": "reception",
                 "doctor": "doctor", "patient": "patient"}


def check_role(user, wanted):
    """The login page says which role the person signs in as. Refuse when the
    account (decided at sign-up) has another role, e.g. a patient email on the
    Doctor button. wanted may be empty: then the account's own role is used."""
    if not wanted:
        return
    role = _ROLE_ALIASES.get(str(wanted).strip().lower())
    if role is None:
        raise AuthError(400, "role must be receptionist, doctor or patient")
    if user["role"] != role:
        if role in STAFF:
            raise AuthError(403, f"This email is not registered as {ROLE_LABELS[role]}. "
                                 "Ask reception if you need a staff login.")
        raise AuthError(403, f"This is a staff account ({ROLE_LABELS[user['role']]}). "
                             f"Choose that role to sign in.")


def user_dict(user):
    return {"id": user["id"], "username": user["username"], "email": user["username"],
            "role": user["role"], "doctor_id": user["doctor_id"],
            "patient_id": user["patient_id"], "display_name": user["display_name"]}


# ---- Flask glue ------------------------------------------------------------------------

def current_user():
    if "user" not in g:
        from db import get_db
        uid = session.get("user_id")
        user = repo.get_user(get_db(), uid) if uid else None
        # After the database is reset, id 3 may be someone else (or nobody):
        # only trust the session if it still names the same account.
        if user is not None and session.get("username") != user["username"]:
            session.clear()
            user = None
        g.user = user
    return g.user


def _deny(status, message):
    if request.path.startswith("/api/"):
        raise AuthError(status, message)
    if status == 401:
        return redirect(url_for("auth.login_page", next=request.full_path.rstrip("?")))
    raise AuthError(status, message)


def staff_required(*roles, own_doctor_arg=None):
    """Require a login with one of `roles` (default: any staff, i.e. reception or
    doctor; patients are never staff). own_doctor_arg: a doctor may only act on
    the doctor id in that URL argument; reception may act on any doctor."""
    roles = roles or STAFF
    def deco(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                return _deny(401, "Please log in")
            if user["role"] not in roles:
                return _deny(403, "Not allowed for your role")
            if (own_doctor_arg and user["role"] == "doctor"
                    and kwargs.get(own_doctor_arg) != user["doctor_id"]):
                return _deny(403, "Doctors can only manage their own queue")
            return view(*args, **kwargs)
        return wrapper
    return deco


def login_required(*roles):
    """Any logged-in user with one of these roles (e.g. login_required("patient"))."""
    return staff_required(*roles)


def start_session(user):
    session.clear()
    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session.permanent = True


def home_for(user):
    if user["role"] == "patient":
        return url_for("pages.patient_home")
    if user["role"] == "doctor":
        return url_for("pages.doctor", doctor_id=user["doctor_id"])
    return url_for("pages.reception")


bp = Blueprint("auth", __name__)


@bp.get("/login")
def login_page():
    from flask import render_template
    user = current_user()
    if user is not None:
        return redirect(home_for(user))
    return render_template("login.html")


@bp.post("/api/login")
def api_login():
    from db import get_db
    body = request.get_json(silent=True) or {}
    user = authenticate(get_db(), body.get("username"), body.get("password"))
    check_role(user, body.get("role"))
    start_session(user)
    nxt = body.get("next") or ""
    # only allow local paths, never another site
    if not (nxt.startswith("/") and not nxt.startswith("//")):
        nxt = home_for(user)
    return jsonify(user=user_dict(user), redirect=nxt)


@bp.post("/api/logout")
def api_logout():
    session.clear()
    return jsonify(ok=True)


@bp.get("/logout")
def logout_page():
    session.clear()
    return redirect(url_for("auth.login_page"))


@bp.get("/api/me")
@login_required(*ROLES)
def api_me():
    return jsonify(user_dict(current_user()))


@bp.get("/signup")
def signup_page():
    from flask import render_template
    user = current_user()
    if user is not None:
        return redirect(home_for(user))
    return render_template("signup.html")


@bp.post("/api/signup")
def api_signup():
    """Patient account: creates the patient record and their login, then signs in."""
    from db import get_db, transaction
    import queue_logic as q
    conn = get_db()
    body = request.get_json(silent=True) or {}
    email = validate_email(body.get("email"))
    email, password = validate_credentials(email, body.get("password"))
    profile = q.validate_patient_profile(body)
    existing = repo.get_user_by_username(conn, email)
    if existing is not None:
        # Someone who already signed up and tries again: if it's their patient
        # account and the password matches, just sign them in.
        if existing["role"] == "patient" and check_password_hash(existing["password_hash"], password):
            start_session(existing)
            return jsonify(user=user_dict(existing), redirect=url_for("pages.patient_home"),
                           existing=True), 200
        raise AuthError(409, "This email already has an account. Sign in instead.")
    with transaction(conn):
        if repo.get_user_by_username(conn, email) is not None:
            raise AuthError(409, "This email already has an account. Sign in instead.")
        patient_id = q.create_patient(conn, profile)
        user_id = create_user(conn, email, password, "patient", profile["name"],
                              patient_id=patient_id)
    start_session(repo.get_user(conn, user_id))
    return jsonify(user=user_dict(repo.get_user(conn, user_id)),
                   redirect=url_for("pages.patient_home")), 201


@bp.get("/signup/staff")
def staff_signup_page():
    from flask import render_template
    user = current_user()
    if user is not None:
        return redirect(home_for(user))
    return render_template("staff_signup.html")


@bp.post("/api/signup/staff")
def api_staff_signup():
    """Receptionist account. Needs the clinic's staff code. Doctors don't sign
    up themselves: reception creates their login (POST /api/doctors) and gives
    them the email and password."""
    import hmac
    import config
    from db import get_db, transaction
    conn = get_db()
    body = request.get_json(silent=True) or {}
    role = _ROLE_ALIASES.get(str(body.get("role") or "reception").strip().lower())
    if role == "doctor":
        raise AuthError(403, "Doctor accounts are created by reception. Ask them for your login.")
    if role != "reception":
        raise AuthError(400, "Only receptionists sign up here")
    code = str(body.get("staff_code") or "").strip()
    if not hmac.compare_digest(code.upper(), config.STAFF_SIGNUP_CODE.upper()):
        raise AuthError(403, "Wrong staff code. Ask the clinic for it.")
    email = validate_email(body.get("email"))
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise AuthError(400, "name is required")
    if len(name.strip()) > 60:
        raise AuthError(400, "name is too long (max 60 characters)")
    email, password = validate_credentials(email, body.get("password"))
    with transaction(conn):
        user_id = create_user(conn, email, password, "reception", name.strip())
    user = repo.get_user(conn, user_id)
    start_session(user)
    return jsonify(user=user_dict(user), redirect=home_for(user)), 201
