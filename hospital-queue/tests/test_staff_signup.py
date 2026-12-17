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


# ---- doctor editing, status, sessions, notes ----------------------------------------------

def test_reception_edits_a_doctor(path):
    from conftest import login
    rec = login(new_client(path))
    d = rec.get("/api/doctors/1").get_json()
    assert d["username"] == "sharma@careflow.clinic" and d["type"] == "general"
    r = rec.patch("/api/doctors/1", json={"name": "Dr. R. Sharma", "room": "Room 5",
                                         "username": "rsharma@careflow.clinic", "password": "newpass1"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["room"] == "Room 5" and r.get_json()["username"] == "rsharma@careflow.clinic"
    # old login gone, new one works
    assert new_client(path).post("/api/login", json={"username": "sharma@careflow.clinic",
                                                     "password": seed.DOCTOR_PASSWORD}).status_code == 401
    assert new_client(path).post("/api/login", json={"username": "rsharma@careflow.clinic",
                                                     "password": "newpass1"}).status_code == 200
    # make Dr. Iyer a specialist: own queue, shows up for patients
    r = rec.patch("/api/doctors/2", json={"type": "Dermatology"})
    assert r.status_code == 200 and r.get_json()["shared_queue"] is False
    assert dept_names(rec) == ["General", "Dermatology"]
    assert rec.patch("/api/doctors/2", json={"username": "rsharma@careflow.clinic"}).status_code == 409
    assert rec.patch("/api/doctors/2", json={"room": ""}).status_code == 400


def test_specialist_with_patients_cannot_change_type(path):
    from conftest import login
    rec = login(new_client(path))
    rec.patch("/api/doctors/2", json={"type": "Dermatology"})
    dep = next(d for d in rec.get("/api/departments").get_json() if d["name"] == "Dermatology")
    rec.post("/api/tokens", json={"name": "Asha", "department_id": dep["id"]})
    r = rec.patch("/api/doctors/2", json={"type": "general"})
    assert r.status_code == 409


def test_only_reception_changes_doctor_status(path):
    from conftest import login
    doc = login(new_client(path), "sharma")
    assert doc.patch("/api/doctors/1", json={"status": "break"}).status_code == 403
    rec = login(new_client(path))
    assert rec.patch("/api/doctors/1", json={"status": "off"}).get_json()["status"] == "off"


def test_old_session_is_dropped_after_reset(tmp_path, clock):
    p1 = str(tmp_path / "a.db")
    c = db.connect(p1); seed.seed_clinic(c, setup="general"); c.close()
    client = new_client(p1)
    from conftest import login
    login(client, "sharma")
    assert client.get("/api/me").get_json()["role"] == "doctor"
    # the database is reset and user ids now belong to other people
    c = db.connect(p1)
    c.execute("DELETE FROM users")
    c.execute("DELETE FROM sqlite_sequence WHERE name = 'users'")
    seed.seed_empty(c)
    import auth
    with db.transaction(c):
        for i in range(3):
            auth.create_user(c, f"x{i}@careflow.clinic", "secret12", "reception", f"X{i}")
    c.close()
    assert client.get("/api/me").status_code == 401
    assert client.get("/").headers["Location"].endswith("/login")


def test_empty_seed_has_no_accounts():
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        c = db.connect(os.path.join(d, "e.db"))
        seed.seed_empty(c)
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 0
        c.close()


def test_medical_notes(path):
    from conftest import login
    rec = login(new_client(path))
    anon = new_client(path)
    anon.post("/api/signup", json={"email": "ravi@example.com", "password": "secret12",
                                   "name": "Ravi K", "phone": "9876511111"})
    tok = anon.post("/api/my/tokens", json={}).get_json()
    sharma, iyer = login(new_client(path), "sharma"), login(new_client(path), "iyer")
    # not seen yet
    assert sharma.put(f"/api/tokens/{tok['id']}/notes", json={"diagnosis": "x"}).status_code == 409
    # Ravi may be behind the seeded queue; call until it's him
    for _ in range(20):
        now = sharma.post("/api/doctors/1/next").get_json()["now_serving"]
        if now and now["id"] == tok["id"]:
            break
    assert iyer.put(f"/api/tokens/{tok['id']}/notes", json={"diagnosis": "x"}).status_code == 403
    assert sharma.put(f"/api/tokens/{tok['id']}/notes", json={}).status_code == 400
    # doctor hands it to reception
    h = sharma.post(f"/api/tokens/{tok['id']}/notes/handoff", json={"message": "Rx on paper slip"})
    assert h.get_json()["pending_reception"] is True
    pend = rec.get("/api/notes/pending").get_json()
    assert [t["id"] for t in pend] == [tok["id"]] and pend[0]["note"]["handoff_note"] == "Rx on paper slip"
    # patient sees nothing while it's with reception
    assert anon.get("/api/my/tokens").get_json()[0]["note"] is None
    # reception types it in
    n = rec.put(f"/api/tokens/{tok['id']}/notes", json={"diagnosis": "Viral fever",
                                                         "prescription": "Paracetamol 500 mg",
                                                         "advice": "Rest, fluids"}).get_json()
    assert n["pending_reception"] is False and n["written_by_role"] == "reception"
    assert rec.get("/api/notes/pending").get_json() == []
    mine = anon.get("/api/my/tokens").get_json()[0]["note"]
    assert mine["diagnosis"] == "Viral fever" and "handoff_note" not in mine
    # staff see it on the patient page; doctor sees it in Seen Today once done
    pid = anon.get("/api/my/profile").get_json()["id"]
    assert rec.get(f"/api/patients/{pid}").get_json()["visits"][0]["note"]["advice"] == "Rest, fluids"
    sharma.post(f"/api/tokens/{tok['id']}/done")
    seen = sharma.get("/api/doctors/1/queue").get_json()["seen"]
    assert seen[0]["id"] == tok["id"] and seen[0]["note"]["diagnosis"] == "Viral fever"
    # patients can't touch notes endpoints
    assert anon.get(f"/api/tokens/{tok['id']}/notes").status_code == 403


def test_clean_keeps_real_staff_and_drops_demo_data(path):
    from conftest import login
    rec = login(new_client(path))
    rec.post("/api/doctors", json={"name": "Dr. Soham", "room": "1", "type": "general",
                                   "username": "soham@careflow.clinic", "password": "secret12"})
    rec.post("/api/tokens", json={"name": "Asha"})
    c = db.connect(path)
    assert seed.clean(c) == 2                       # Sharma and Iyer
    assert c.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 0
    assert [r["name"] for r in c.execute("SELECT name FROM doctors")] == ["Dr. Soham"]
    roles = sorted(r["username"] for r in c.execute("SELECT username FROM users"))
    assert roles == ["reception@careflow.clinic", "soham@careflow.clinic"]
    c.close()
    assert dept_names(new_client(path)) == ["General"]


def test_waiting_patient_sees_doctor_off_duty(path):
    from conftest import login
    rec = login(new_client(path))
    tok = rec.post("/api/tokens", json={"name": "Asha"}).get_json()
    view = lambda: new_client(path).get(f"/api/tokens/{tok['public_code']}").get_json()
    assert view()["doctor_notice"] is None
    rec.patch("/api/doctors/1", json={"status": "break"}); rec.patch("/api/doctors/2", json={"status": "break"})
    assert view()["doctor_notice"]["kind"] == "break"
    rec.patch("/api/doctors/1", json={"status": "off"}); rec.patch("/api/doctors/2", json={"status": "off"})
    assert view()["doctor_notice"]["kind"] == "off"
    # specialist: notice names the doctor
    rec.patch("/api/doctors/2", json={"type": "Dermatology", "status": "available"})
    dep = next(d for d in rec.get("/api/departments").get_json() if d["name"] == "Dermatology")
    t2 = rec.post("/api/tokens", json={"name": "Ravi", "department_id": dep["id"]}).get_json()
    rec.patch("/api/doctors/2", json={"status": "off"})
    n = new_client(path).get(f"/api/tokens/{t2['public_code']}").get_json()["doctor_notice"]
    assert n["kind"] == "off" and "Dr. Iyer" in n["text"]


def test_first_run_creates_an_empty_clinic(tmp_path):
    import config
    p = str(tmp_path / "new.db")
    c = new_client(p)
    # nobody can sign in: there are no accounts at all
    r = c.post("/api/login", json={"username": seed.RECEPTION_LOGIN[0],
                                   "password": seed.RECEPTION_LOGIN[1], "role": "receptionist"})
    assert r.status_code == 401
    # the receptionist signs up first, then everything is empty
    r = c.post("/api/signup/staff", json={"email": "desk@myclinic.in", "password": "secret12",
                                          "name": "Front Desk", "role": "reception",
                                          "staff_code": config.STAFF_SIGNUP_CODE})
    assert r.status_code in (200, 201), r.get_json()
    assert c.get("/api/departments").get_json()[0]["doctors"] == []
    assert c.get("/api/patients").get_json() == []


def test_patient_can_pick_one_specialist(tmp_path):
    import config
    c = new_client(str(tmp_path / "s.db"))
    c.post("/api/signup/staff", json={"email": "desk@myclinic.in", "password": "secret12",
                                      "name": "Desk", "role": "reception",
                                      "staff_code": config.STAFF_SIGNUP_CODE})
    ids = []
    for n, u in (("Dr. A", "a@x.in"), ("Dr. B", "b@x.in"), ("Dr. C", "c@x.in")):
        r = c.post("/api/doctors", json={"name": n, "room": "1", "type": "Cardiology",
                                         "username": u, "password": "secret12"})
        assert r.status_code in (200, 201), r.get_json()
        ids.append(r.get_json()["id"] if "id" in r.get_json() else r.get_json()["doctor"]["id"])
    card = [d for d in c.get("/api/departments").get_json() if d["name"] == "Cardiology"][0]
    walk = new_client(str(tmp_path / "s.db"))
    t = walk.post("/api/checkin", json={"name": "Asha", "phone": "9876543210",
                                        "department_id": card["id"], "doctor_id": ids[1]}).get_json()
    assert t["doctor_name"] == "Dr. B"
    # General stays one shared queue: a picked doctor there is ignored
    gen = [d for d in c.get("/api/departments").get_json() if d["code"] == "GEN"][0]
    c.post("/api/doctors", json={"name": "Dr. G", "room": "2", "type": "General",
                                 "username": "g@x.in", "password": "secret12"})
    r = walk.post("/api/checkin", json={"name": "Ravi", "phone": "9876543211",
                                        "department_id": gen["id"], "doctor_id": ids[0]})
    assert r.status_code == 201 and r.get_json()["doctor_name"] is None
