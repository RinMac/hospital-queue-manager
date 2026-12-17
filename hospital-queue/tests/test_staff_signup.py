"""Staff sign-up, role check at login, specialties appearing in the patient
list, the assigned doctor's name on tokens, and the database safety nets
merged from the database teammate's DB.zip."""
import sqlite3

import pytest

import config
import db
import seed
from app import create_app


@pytest.fixture
def path(tmp_path, clock):
    p = str(tmp_path / "clinic.db")
    c = db.connect(p)
    seed.seed_clinic(c, setup="general")
    c.close()
    return p


def new_client(path):
    return create_app({"DB_PATH": path, "PUBLIC_BASE_URL": "http://192.168.1.5:5000",
                       "TESTING": True}).test_client()


def staff_body(**kw):
    body = {"role": "doctor", "name": "Dr. Anjali Rao", "email": "rao@careflow.clinic",
            "password": "secret12", "staff_code": config.STAFF_SIGNUP_CODE,
            "room": "Room 3", "type": "Paediatrics"}
    body.update(kw)
    return body


def dept_names(client):
    return [d["name"] for d in client.get("/api/departments").get_json()]


def add_doctor(path, **kw):
    from conftest import login
    body = {"name": "Dr. Anjali Rao", "room": "Room 3", "type": "Paediatrics",
            "username": "rao@careflow.clinic", "password": "secret12"}
    body.update(kw)
    return login(new_client(path)).post("/api/doctors", json=body)


def test_patient_list_shows_only_general_until_a_specialist_is_added(path):
    c = new_client(path)
    assert dept_names(c) == ["General"]
    r = add_doctor(path)
    assert r.status_code == 201, r.get_json()
    assert dept_names(new_client(path)) == ["General", "Paediatrics"]
    # the doctor signs in with the ID and password reception gave them
    doc = new_client(path)
    r = doc.post("/api/login", json={"username": "rao@careflow.clinic", "password": "secret12",
                                     "role": "doctor"})
    assert r.status_code == 200 and r.get_json()["redirect"].startswith("/doctor/")
    doctor_id = r.get_json()["user"]["doctor_id"]
    assert doc.get(f"/api/doctors/{doctor_id}/queue").status_code == 200


def test_doctors_cannot_sign_up_themselves(path):
    r = new_client(path).post("/api/signup/staff", json=staff_body())
    assert r.status_code == 403 and "reception" in r.get_json()["error"]
    assert dept_names(new_client(path)) == ["General"]


def test_general_doctor_joins_shared_queue(path):
    c = new_client(path)
    r = add_doctor(path, type="general", username="khan@careflow.clinic")
    assert r.status_code == 201
    assert dept_names(c) == ["General"]
    gen = c.get("/api/departments").get_json()[0]
    assert len(gen["doctors"]) == 3 and gen["shared_queue"]


def test_receptionist_signup(path):
    c = new_client(path)
    r = c.post("/api/signup/staff", json={"role": "receptionist", "name": "Kavya Menon",
                                          "email": "kavya@careflow.clinic", "password": "secret12",
                                          "staff_code": config.STAFF_SIGNUP_CODE.lower()})
    assert r.status_code == 201 and r.get_json()["redirect"] == "/reception"
    assert c.get("/reception").status_code == 200


def test_staff_signup_needs_the_staff_code(path):
    c = new_client(path)
    body = staff_body(role="receptionist", email="kavya@careflow.clinic")
    assert c.post("/api/signup/staff", json=dict(body, staff_code="guess")).status_code == 403
    assert c.post("/api/signup/staff", json=dict(body, staff_code="")).status_code == 403
    assert c.post("/api/signup/staff", json=dict(body, role="patient")).status_code == 400
    # nothing was created
    assert c.post("/api/login", json={"username": "kavya@careflow.clinic",
                                      "password": "secret12"}).status_code == 401


def test_staff_signup_duplicate_email(path):
    r = add_doctor(path, username=seed.RECEPTION_LOGIN[0])
    assert r.status_code == 409
    assert dept_names(new_client(path)) == ["General"]   # rolled back, no empty specialty


def test_login_role_must_match_the_account(path):
    patient_email, patient_pw = seed.PATIENT_LOGIN
    for role in ("receptionist", "doctor"):
        r = new_client(path).post("/api/login", json={"username": patient_email,
                                                      "password": patient_pw, "role": role})
        assert r.status_code == 403
        assert "not registered as" in r.get_json()["error"]
    # a doctor can't sign in on the Receptionist button either
    r = new_client(path).post("/api/login", json={"username": "sharma@careflow.clinic",
                                                  "password": seed.DOCTOR_PASSWORD,
                                                  "role": "receptionist"})
    assert r.status_code == 403
    # the right buttons work
    for email, pw, role, home in ((patient_email, patient_pw, "patient", "/patient"),
                                  (seed.RECEPTION_LOGIN[0], seed.RECEPTION_LOGIN[1], "receptionist", "/reception"),
                                  ("sharma@careflow.clinic", seed.DOCTOR_PASSWORD, "doctor", "/doctor/1")):
        r = new_client(path).post("/api/login", json={"username": email, "password": pw, "role": role})
        assert r.status_code == 200 and r.get_json()["redirect"] == home
    # a wrong password is still just "wrong password", whatever the role
    r = new_client(path).post("/api/login", json={"username": patient_email, "password": "nope123",
                                                  "role": "doctor"})
    assert r.status_code == 401


def test_patient_token_shows_doctor_names(path, clock):
    from conftest import login
    rec = login(new_client(path))
    tok = rec.post("/api/tokens", json={"name": "Asha", "phone": "9876500000"}).get_json()
    view = new_client(path).get(f"/api/tokens/{tok['public_code']}").get_json()
    assert view["doctor_name"] is None
    assert sorted(view["possible_doctors"]) == ["Dr. Iyer", "Dr. Sharma"]
    # a doctor who is off today isn't listed
    rec.patch("/api/doctors/2", json={"status": "off"})
    view = new_client(path).get(f"/api/tokens/{tok['public_code']}").get_json()
    assert view["possible_doctors"] == ["Dr. Sharma"]
    # once called, the assigned doctor's name and room are shown
    doc = login(new_client(path), "sharma")
    assert doc.post("/api/doctors/1/next").status_code == 200
    view = new_client(path).get(f"/api/tokens/{tok['public_code']}").get_json()
    assert view["doctor_name"] == "Dr. Sharma" and view["room"] == "Room 1"


# ---- database safety nets (from DB.zip) ---------------------------------------------

def test_database_refuses_illegal_status_change(path):
    from conftest import login
    rec = login(new_client(path))
    tok = rec.post("/api/tokens", json={"name": "Asha"}).get_json()
    c = db.connect(path)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE tokens SET status = 'done' WHERE id = ?", (tok["id"],))   # waiting -> done
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE tokens SET token_no = 'GEN-999' WHERE id = ?", (tok["id"],))
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO patients (name, age, created_at) VALUES ('X', 200, 'now')")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO patients (name, created_at) VALUES ('  ', 'now')")
    c.close()


def test_qr_without_segno_says_what_to_install(path, monkeypatch):
    import sys
    from conftest import login
    rec = login(new_client(path))
    tok = rec.post("/api/tokens", json={"name": "Asha"}).get_json()
    ok = new_client(path).get(f"/qr/{tok['public_code']}.svg")
    assert ok.status_code == 200 and ok.mimetype == "image/svg+xml"
    monkeypatch.setitem(sys.modules, "segno", None)      # as if pip install was skipped
    r = new_client(path).get(f"/qr/{tok['public_code']}.svg")
    assert r.status_code == 503 and b"pip install -r requirements.txt" in r.data



# ---- reception tools ------------------------------------------------------------------

def test_reception_removes_and_recalls_a_waiting_patient(path):
    from conftest import login
    rec = login(new_client(path))
    tok = rec.post("/api/tokens", json={"name": "Asha"}).get_json()
    r = rec.post(f"/api/tokens/{tok['id']}/remove")
    assert r.status_code == 200 and r.get_json()["status"] == "skipped"
    assert r.get_json()["called_at"] is None                       # shown as "Removed"
    assert rec.post(f"/api/tokens/{tok['id']}/remove").status_code == 409
    assert rec.post(f"/api/tokens/{tok['id']}/recall").get_json()["status"] == "waiting"
    # doctors can't remove people from the list
    doc = login(new_client(path), "sharma")
    assert doc.post(f"/api/tokens/{tok['id']}/remove").status_code == 403


def test_patient_details_for_reception(path):
    from conftest import login
    rec = login(new_client(path))
    pid = rec.get("/api/patients?q=patient@careflow.clinic").get_json()[0]["id"]
    d = rec.get(f"/api/patients/{pid}").get_json()
    assert d["account_email"] == "patient@careflow.clinic" and d["visit_count"] == 0
    rec.post("/api/tokens", json={"name": d["name"], "phone": d["phone"], "patient_id": pid})
    d = rec.get(f"/api/patients/{pid}").get_json()
    assert d["visit_count"] == 1 and d["visits"][0]["status"] == "waiting"
    assert rec.get(f"/reception/patients/{pid}").status_code == 200
    assert rec.get("/api/patients/9999").status_code == 404
    # newest first: a fresh sign-up shows at the top of the directory
    anon = new_client(path)
    anon.post("/api/signup", json={"email": "ravi@example.com", "password": "secret12",
                                   "name": "Ravi K", "phone": "9876511111"})
    assert rec.get("/api/patients").get_json()[0]["name"] == "Ravi K"
    patient = login(new_client(path), *seed.PATIENT_LOGIN)
    assert patient.get(f"/api/patients/{pid}").status_code == 403


def test_signing_up_again_signs_you_in(path):
    body = {"email": "Ravi@Example.com", "password": "secret12", "name": "Ravi K",
            "phone": "9876511111"}
    assert new_client(path).post("/api/signup", json=body).status_code == 201
    again = new_client(path).post("/api/signup", json=dict(body, email="ravi@example.com"))
    assert again.status_code == 200 and again.get_json()["existing"] is True
    assert again.get_json()["redirect"] == "/patient"
    wrong = new_client(path).post("/api/signup", json=dict(body, password="other123"))
    assert wrong.status_code == 409 and "Sign in" in wrong.get_json()["error"]
