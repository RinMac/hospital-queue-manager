"""HTML pages (CareFlow design), served by the same Flask app so no CORS is needed.

Every page is a template that loads its data from the /api routes with fetch(),
so the screens and the API always show the same thing.

Staff pages need a login (reception or doctor). Public pages: the patient
portal (/checkin), the QR token page (/t/<code>), the TV display (/display)
and the QR image itself.
"""
import io

from flask import (Blueprint, abort, current_app, redirect, render_template, send_file,
                   send_from_directory, url_for)

import queue_logic as q
from auth import current_user, home_for, login_required, staff_required, user_dict
from db import get_db

bp = Blueprint("pages", __name__)


@bp.app_context_processor
def inject_user():
    user = current_user()
    return {"user": user_dict(user) if user else None}


@bp.get("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="img/favicon.svg"))


# ---- installable app (PWA) ---------------------------------------------------------
# The manifest and service worker live at the site root so the app's scope is
# the whole site. The Android app (mobile/) loads these same pages.

@bp.get("/manifest.webmanifest")
def manifest():
    resp = send_from_directory(current_app.static_folder, "manifest.webmanifest",
                               mimetype="application/manifest+json", max_age=3600)
    return resp


@bp.get("/sw.js")
def service_worker():
    resp = send_from_directory(current_app.static_folder + "/js", "sw.js",
                               mimetype="text/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@bp.get("/offline")
def offline():
    return render_template("offline.html")


@bp.get("/")
def home():
    """The front door: the login page, which sends each role to its own tabs."""
    user = current_user()
    return redirect(home_for(user) if user else url_for("auth.login_page"))


# ---- reception -------------------------------------------------------------------

@bp.get("/reception")
@staff_required("reception")
def reception():
    return render_template("reception/dashboard.html")


@bp.get("/reception/register")
@staff_required("reception")
def reception_register():
    return render_template("reception/register.html")


@bp.get("/reception/patients")
@staff_required("reception")
def reception_patients():
    return render_template("reception/patients.html")


@bp.get("/reception/patients/<int:patient_id>")
@staff_required("reception")
def reception_patient(patient_id):
    try:
        q.patient_profile(get_db(), patient_id)
    except q.QueueError:
        abort(404)
    return render_template("reception/patient.html", patient_id=patient_id)


@bp.get("/reception/doctors")
@staff_required("reception")
def reception_doctors():
    return render_template("reception/doctors.html")


@bp.get("/reception/reports")
@staff_required("reception")
def reception_reports():
    return render_template("reception/reports.html")


# ---- doctor ------------------------------------------------------------------------

@bp.get("/doctor")
@staff_required("doctor")
def doctor_home():
    return redirect(url_for("pages.doctor", doctor_id=current_user()["doctor_id"]))


@bp.get("/doctor/<int:doctor_id>")
@staff_required(own_doctor_arg="doctor_id")
def doctor(doctor_id):
    try:
        q.doctor_queue(get_db(), doctor_id)
    except q.QueueError:
        abort(404)
    return render_template("doctor.html", doctor_id=doctor_id)


# ---- patient (logged in) ------------------------------------------------------------

@bp.get("/patient")
@login_required("patient")
def patient_home():
    return render_template("patient/home.html")


@bp.get("/patient/visits")
@login_required("patient")
def patient_visits():
    return render_template("patient/visits.html")


@bp.get("/patient/profile")
@login_required("patient")
def patient_profile():
    return render_template("patient/profile.html")


# ---- public ------------------------------------------------------------------------

@bp.get("/display")
def display():
    return render_template("display.html")


@bp.get("/checkin")
def checkin():
    return render_template("checkin.html")


@bp.get("/t/<public_code>")
def token_page(public_code):
    try:
        q.get_token_by_code(get_db(), public_code)
    except q.QueueError:
        abort(404)
    return render_template("token.html", public_code=public_code)


@bp.get("/qr/<public_code>.svg")
def qr_code(public_code):
    """QR image of the patient's tracking link (made locally, no internet needed)."""
    try:
        import segno
    except ImportError:   # requirements not installed: say so instead of a 500
        return ("QR codes need the 'segno' package: run  pip install -r requirements.txt",
                503, {"Content-Type": "text/plain; charset=utf-8"})
    try:
        token = q.get_token_by_code(get_db(), public_code)
    except q.QueueError:
        abort(404)
    buf = io.BytesIO()
    segno.make(token["track_url"], error="m").save(buf, kind="svg", scale=4, border=1,
                                                   dark="#123F46", xmldecl=False)
    buf.seek(0)
    return send_file(buf, mimetype="image/svg+xml", max_age=3600)
