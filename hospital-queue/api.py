"""/api/... routes: a thin layer over queue_logic (blueprint section 5).

Every route returns JSON. Errors are always {"error": "message"} with
400 (bad input), 401 (log in first), 403 (not your role), 404 (not found)
or 409 (not allowed right now).

Open to everyone: departments, patient self check-in, a token by its secret
code, and the waiting-room display. Everything else needs a staff login.
"""
from flask import Blueprint, current_app, jsonify, request

import queue_logic as q
from auth import current_user, login_required, staff_required
from db import get_db

bp = Blueprint("api", __name__, url_prefix="/api")


def _base_url():
    return current_app.config["PUBLIC_BASE_URL"]


def _json_body():
    data = request.get_json(silent=True)
    if data is None:
        raise q.QueueError(400, "Request body must be JSON")
    return data


# ---- public ----------------------------------------------------------------------

@bp.get("/departments")
def departments():
    return jsonify(q.list_departments(get_db()))


@bp.get("/clinic")
def clinic():
    return jsonify(q.clinic_info(get_db()))


@bp.post("/checkin")
def self_checkin():
    """Patient portal walk-in token (no doctor choice, no emergency)."""
    return jsonify(q.self_checkin(get_db(), _json_body(), _base_url())), 201


@bp.get("/tokens/<public_code>")
def token_by_code(public_code):
    return jsonify(q.get_token_by_code(get_db(), public_code, _base_url()))


@bp.get("/display")
def display():
    return jsonify(q.display_board(get_db()))


# ---- reception -----------------------------------------------------------------------

@bp.post("/tokens")
@staff_required("reception")
def create_token():
    token = q.create_token(get_db(), _json_body(), _base_url())
    return jsonify(token), 201


@bp.get("/tokens")
@staff_required()
def tokens_today():
    return jsonify(q.tokens_today(get_db(), _base_url(), request.args.get("date")))


@bp.get("/patients")
@staff_required("reception")
def patients():
    return jsonify(q.search_patients(get_db(), request.args.get("q", "")))


@bp.get("/patients/<int:patient_id>")
@staff_required("reception")
def patient_details(patient_id):
    return jsonify(q.patient_details(get_db(), patient_id, _base_url()))


@bp.post("/doctors")
@staff_required("reception")
def doctor_register():
    """Body: name, room, type ('general' or a specialty), username, password,
    avg_consult_min?"""
    return jsonify(q.register_doctor(get_db(), _json_body())), 201


@bp.get("/stats")
@staff_required()
def stats():
    return jsonify(q.stats_today(get_db(), request.args.get("date")))


# ---- token moves (reception or any doctor) -------------------------------------------

@bp.post("/tokens/<int:token_id>/done")
@staff_required()
def token_done(token_id):
    return jsonify(q.done(get_db(), token_id, _base_url()))


@bp.post("/tokens/<int:token_id>/skip")
@staff_required()
def token_skip(token_id):
    return jsonify(q.skip(get_db(), token_id, _base_url()))


@bp.post("/tokens/<int:token_id>/remove")
@staff_required("reception")
def token_remove(token_id):
    return jsonify(q.remove(get_db(), token_id, _base_url()))


@bp.post("/tokens/<int:token_id>/recall")
@staff_required()
def token_recall(token_id):
    return jsonify(q.recall(get_db(), token_id, _base_url()))


# ---- doctor's own queue (a doctor may only touch their own id) ----------------------

@bp.post("/doctors/<int:doctor_id>/next")
@staff_required(own_doctor_arg="doctor_id")
def doctor_next(doctor_id):
    return jsonify(q.call_next(get_db(), doctor_id, _base_url()))


@bp.get("/doctors/<int:doctor_id>/queue")
@staff_required(own_doctor_arg="doctor_id")
def doctor_queue(doctor_id):
    return jsonify(q.doctor_queue(get_db(), doctor_id, _base_url()))


@bp.get("/doctors/<int:doctor_id>")
@staff_required("reception")
def doctor_details(doctor_id):
    return jsonify(q.doctor_details(get_db(), doctor_id))


@bp.patch("/doctors/<int:doctor_id>")
@staff_required("reception")
def doctor_update(doctor_id):
    """Reception only. {status} sets Available / On Break / Off Duty; any of
    name, room, type, avg_consult_min, username, password edits the doctor."""
    body = _json_body()
    if not isinstance(body, dict):
        raise q.QueueError(400, "Request body must be a JSON object")
    conn = get_db()
    edits = {k: v for k, v in body.items() if k != "status"}
    result = q.update_doctor(conn, doctor_id, edits) if edits else None
    if "status" in body:
        result = q.set_doctor_status(conn, doctor_id, body["status"])
    if result is None:
        raise q.QueueError(400, "Nothing to change")
    return jsonify(result)


# ---- logged-in patient ("my" routes) ------------------------------------------------

def _patient_id():
    return current_user()["patient_id"]


@bp.get("/my/profile")
@login_required("patient")
def my_profile():
    return jsonify(q.patient_profile(get_db(), _patient_id()))


@bp.patch("/my/profile")
@login_required("patient")
def my_profile_update():
    return jsonify(q.update_patient_profile(get_db(), _patient_id(), _json_body()))


@bp.get("/my/tokens")
@login_required("patient")
def my_tokens():
    return jsonify(q.my_tokens(get_db(), _patient_id(), _base_url()))


@bp.post("/my/tokens")
@login_required("patient")
def my_token_create():
    """Body: department_id (which doctor type to see)."""
    return jsonify(q.patient_take_token(get_db(), _patient_id(), _json_body(), _base_url())), 201


# ---- medical notes ---------------------------------------------------------------------

@bp.get("/tokens/<int:token_id>/notes")
@staff_required()
def note_get(token_id):
    return jsonify(q.get_note(get_db(), token_id))


@bp.put("/tokens/<int:token_id>/notes")
@staff_required()
def note_save(token_id):
    """Doctor (own patient) or reception: {diagnosis, prescription, advice}."""
    return jsonify(q.save_note(get_db(), token_id, _json_body(), current_user()))


@bp.post("/tokens/<int:token_id>/notes/handoff")
@staff_required("doctor")
def note_handoff(token_id):
    """Doctor: reception will type the notes in. Body: {message?}."""
    return jsonify(q.hand_note_to_reception(get_db(), token_id,
                                            request.get_json(silent=True) or {}, current_user()))


@bp.get("/notes/pending")
@staff_required("reception")
def notes_pending():
    return jsonify(q.pending_notes(get_db(), _base_url()))
