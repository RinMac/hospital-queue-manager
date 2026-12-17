"""Login, permissions, public pages and the extra routes the CareFlow screens use."""
from app import create_app
from conftest import login


def fresh_client(db_path):
    return create_app({"DB_PATH": db_path, "PUBLIC_BASE_URL": "http://192.168.1.5:5000",
                       "TESTING": True}).test_client()


def gen_id(client):
    return next(d["id"] for d in client.get("/api/departments").get_json() if d["code"] == "GEN")


# ---- login & permissions ------------------------------------------------------------

def test_staff_routes_need_login(client, db_path):
    anon = fresh_client(db_path)
    assert anon.post("/api/tokens", json={"name": "X"}).status_code == 401
    assert anon.get("/api/tokens").status_code == 401
    assert anon.post("/api/doctors/1/next").status_code == 401
    assert anon.get("/api/stats").status_code == 401
    r = anon.get("/reception")
    assert r.status_code == 302 and "/login?next=" in r.headers["Location"]


def test_public_routes_work_without_login(client, db_path):
    t = client.post("/api/tokens", json={"name": "P", "department_id": gen_id(client)}).get_json()
    anon = fresh_client(db_path)
    for path in ("/api/display", "/api/departments", "/api/clinic", f"/api/tokens/{t['public_code']}",
                 f"/t/{t['public_code']}", "/checkin", "/login", "/display"):
        assert anon.get(path).status_code == 200, path
    qr = anon.get(f"/qr/{t['public_code']}.svg")
    assert qr.status_code == 200 and qr.mimetype == "image/svg+xml" and b"<svg" in qr.data
    assert anon.get("/qr/nope.svg").status_code == 404


def test_wrong_password(db_path, conn):
    anon = fresh_client(db_path)
    r = anon.post("/api/login", json={"username": "reception", "password": "nope"})
    assert r.status_code == 401 and r.get_json()["error"] == "Wrong email or password"


def test_login_redirect_stays_on_site(db_path, conn):
    import seed
    anon = fresh_client(db_path)
    body = {"username": seed.RECEPTION_LOGIN[0], "password": seed.RECEPTION_LOGIN[1]}
    assert anon.post("/api/login", json={**body, "next": "//evil.example"}).get_json()["redirect"] == "/reception"
    assert anon.post("/api/login", json={**body, "next": "/reception/reports"}).get_json()["redirect"] == "/reception/reports"


def test_logout(client):
    client.post("/api/logout")
    assert client.get("/api/me").status_code == 401


def test_doctor_permissions(client, db_path):
    docs = {d["name"]: d["id"] for dep in client.get("/api/departments").get_json() for d in dep["doctors"]}
    doc = login(fresh_client(db_path), "kapoor")             # Orthopaedics, own queue
    me = doc.get("/api/me").get_json()
    assert me["role"] == "doctor" and me["doctor_id"] == docs["Dr. Kapoor"]
    assert doc.post(f"/api/doctors/{docs['Dr. Kapoor']}/next").status_code == 200
    assert doc.post(f"/api/doctors/{docs['Dr. Nair']}/next").status_code == 403
    assert doc.get(f"/doctor/{docs['Dr. Nair']}").status_code == 403
    assert doc.post("/api/tokens", json={"name": "X"}).status_code == 403    # reception only
    assert doc.get("/reception").status_code == 403
    r = doc.get("/doctor")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/doctor/{docs['Dr. Kapoor']}")


def test_reception_pages_render(client):
    for path in ("/reception", "/reception/register", "/reception/patients",
                 "/reception/doctors", "/reception/reports", "/doctor/1"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert b"app.css" in r.data


def test_new_doctor_can_log_in(client, db_path):
    r = client.post("/api/doctors", json={"name": "Dr. New", "room": "Room 9", "type": "Dermatology",
                                          "username": "NewDoc@Clinic.test", "password": "secret99"})
    assert r.status_code == 201
    doc = login(fresh_client(db_path), "newdoc@clinic.test", "secret99")
    assert doc.get("/api/me").get_json()["doctor_id"] == r.get_json()["id"]
    # username must be unique
    again = client.post("/api/doctors", json={"name": "Dr. Two", "room": "R", "type": "general",
                                              "username": "newdoc@clinic.test", "password": "secret99"})
    assert again.status_code == 409


# ---- patient self check-in -----------------------------------------------------------

def test_checkin_cannot_claim_emergency_or_pick_doctor(client, db_path):
    anon = fresh_client(db_path)
    r = anon.post("/api/checkin", json={"name": "Self", "phone": "9876543210", "age": 30,
                                        "department_id": gen_id(client), "priority": "emergency",
                                        "doctor_id": 1})
    assert r.status_code == 201
    t = r.get_json()
    assert t["priority"] == "normal" and t["doctor_name"] is None
    # seniors still upgraded
    s = anon.post("/api/checkin", json={"name": "Old", "phone": "9876543211", "age": 70,
                                        "department_id": gen_id(client)}).get_json()
    assert s["priority"] == "senior"
    assert anon.post("/api/checkin", json={"name": "NoPhone", "department_id": gen_id(client)}).status_code == 400


# ---- gender, returning patients, search, stats by date ---------------------------------

def test_gender_saved_and_validated(client):
    g = gen_id(client)
    t = client.post("/api/tokens", json={"name": "G", "gender": "female", "department_id": g}).get_json()
    assert t["patient_gender"] == "Female"
    assert client.post("/api/tokens", json={"name": "G", "gender": "x", "department_id": g}).status_code == 400


def test_public_view_hides_staff_fields(client):
    t = client.post("/api/tokens", json={"name": "P", "phone": "9876543210", "age": 40,
                                         "gender": "Male", "department_id": gen_id(client)}).get_json()
    pub = client.get(f"/api/tokens/{t['public_code']}").get_json()
    for hidden in ("patient_phone", "patient_age", "patient_gender", "patient_id"):
        assert hidden not in pub


def test_returning_patient_reuses_record(client):
    g = gen_id(client)
    first = client.post("/api/tokens", json={"name": "Ravi", "phone": "9876500001", "department_id": g}).get_json()
    found = client.get("/api/patients?q=98765").get_json()
    assert found[0]["id"] == first["patient_id"] and found[0]["patient_code"].startswith("PT-")
    assert client.get(f"/api/patients?q=PT-{first['patient_id']:04d}").get_json()[0]["name"] == "Ravi"
    again = client.post("/api/tokens", json={"name": "Ravi K", "phone": "9876500001",
                                             "patient_id": first["patient_id"], "department_id": g}).get_json()
    assert again["patient_id"] == first["patient_id"]
    p = client.get("/api/patients?q=Ravi").get_json()[0]
    assert p["name"] == "Ravi K" and p["visits"] == 2
    assert client.post("/api/tokens", json={"name": "X", "patient_id": 999, "department_id": g}).status_code == 400


def test_stats_by_date_and_per_doctor(client, clock):
    from datetime import timedelta
    client.post("/api/tokens", json={"name": "P", "department_id": gen_id(client)})
    today = client.get("/api/stats").get_json()
    assert today["registered"] == 1 and len(today["doctors"]) == 6
    yesterday = (clock.current - timedelta(days=1)).date().isoformat()
    assert client.get(f"/api/stats?date={yesterday}").get_json()["registered"] == 0
    assert client.get("/api/stats?date=garbage").status_code == 400


def test_tokens_list_for_reception(client):
    g = gen_id(client)
    for n in "AB":
        client.post("/api/tokens", json={"name": n, "department_id": g})
    rows = client.get("/api/tokens").get_json()
    assert [r["patient_name"] for r in rows] == ["A", "B"]


# ---- front door, email login, patient accounts ---------------------------------------

def test_root_opens_login(db_path, conn):
    r = fresh_client(db_path).get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_email_login_routes_by_role(db_path, conn):
    import seed
    cases = [(seed.RECEPTION_LOGIN, "/reception"),
             ((f"kapoor@{seed.EMAIL_DOMAIN}", seed.DOCTOR_PASSWORD), "/doctor/"),
             (seed.PATIENT_LOGIN, "/patient")]
    for (email, pw), where in cases:
        r = fresh_client(db_path).post("/api/login", json={"username": email.upper(), "password": pw})
        assert r.status_code == 200, email
        assert r.get_json()["redirect"].startswith(where)


def test_patient_signup_and_tabs(client, db_path):
    anon = fresh_client(db_path)
    body = {"email": "Asha@Example.com", "password": "secret12", "name": "Asha Rao",
            "phone": "+91 98765 00000".replace("+91 ", "").replace(" ", ""), "age": 66, "gender": "Female"}
    r = anon.post("/api/signup", json=body)
    assert r.status_code == 201 and r.get_json()["redirect"] == "/patient"
    assert anon.post("/api/signup", json=body).status_code == 200          # same email again: signs in
    assert anon.post("/api/signup", json=dict(body, password="other123")).status_code == 409
    for path in ("/patient", "/patient/visits", "/patient/profile"):
        assert anon.get(path).status_code == 200
    me = anon.get("/api/my/profile").get_json()
    assert me["name"] == "Asha Rao" and me["gender"] == "Female"

    t = anon.post("/api/my/tokens", json={"department_id": gen_id(client)})
    assert t.status_code == 201
    tok = t.get_json()
    assert tok["priority"] == "senior" and tok["patient_name"] == "Asha Rao"
    # one active token per day
    assert anon.post("/api/my/tokens", json={"department_id": gen_id(client)}).status_code == 409
    mine = anon.get("/api/my/tokens").get_json()
    assert [x["id"] for x in mine] == [tok["id"]]
    # reception sees the same patient record
    assert client.get("/api/patients?q=Asha").get_json()[0]["id"] == me["id"]
    # patients are never staff
    for path in ("/api/tokens", "/api/stats", "/api/patients"):
        assert anon.get(path).status_code == 403
    assert anon.post("/api/doctors/1/next").status_code == 403
    assert anon.get("/reception").status_code == 403
    # profile update
    upd = anon.patch("/api/my/profile", json={"name": "Asha R", "phone": "9876500000", "age": 67})
    assert upd.get_json()["name"] == "Asha R"


def test_signup_validation(db_path, conn):
    anon = fresh_client(db_path)
    ok = {"email": "a@b.co", "password": "secret12", "name": "A", "phone": "9876543210"}
    assert anon.post("/api/signup", json={**ok, "email": "not-an-email"}).status_code == 400
    assert anon.post("/api/signup", json={**ok, "password": "123"}).status_code == 400
    assert anon.post("/api/signup", json={**ok, "phone": ""}).status_code == 400
    assert anon.post("/api/signup", json={**ok, "name": ""}).status_code == 400


def test_old_users_table_is_upgraded(tmp_path):
    import sqlite3, db as _db
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
          password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('reception','doctor')),
          doctor_id INTEGER, display_name TEXT NOT NULL, created_at TEXT NOT NULL);
        INSERT INTO users (username, password_hash, role, display_name, created_at)
          VALUES ('reception', 'x', 'reception', 'Front Desk', '2026-12-17T00:00:00');
    """)
    c.commit(); c.close()
    conn = _db.connect(path); _db.init_schema(conn)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    assert "patient_id" in cols
    assert conn.execute("SELECT username FROM users").fetchone()["username"] == "reception"
    conn.execute("INSERT INTO users (username, password_hash, role, display_name, created_at) "
                 "VALUES ('p@x.co', 'x', 'patient', 'P', 'now')")
    conn.close()


# ---- installable app (PWA) ----------------------------------------------------------

def test_pwa_files_are_public(db_path):
    anon = fresh_client(db_path)
    m = anon.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.mimetype == "application/manifest+json"
    data = m.get_json(force=True)
    assert data["display"] == "standalone" and data["start_url"].startswith("/")
    for icon in data["icons"]:
        assert anon.get(icon["src"]).status_code == 200, icon["src"]
    sw = anon.get("/sw.js")
    assert sw.status_code == 200 and sw.headers["Service-Worker-Allowed"] == "/"
    assert "no-cache" in sw.headers["Cache-Control"]
    assert anon.get("/offline").status_code == 200
    page = anon.get("/login").get_data(as_text=True)
    assert 'rel="manifest"' in page and "apple-touch-icon" in page
