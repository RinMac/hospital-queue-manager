"""Clinic: general doctors share one queue; a specialist has their own."""

import db
import queue_logic as q
import seed

def reg(client, name="P", **extra):
    return client.post("/api/tokens", json={"name": name, **extra})

def deps(client):
    return {d["code"]: d for d in client.get("/api/clinic").get_json()["departments"]}

def nxt(client, doctor_id):
    return client.post(f"/api/doctors/{doctor_id}/next").get_json()

# ---- 2 general doctors, one shared queue ---------------------------------------------

def test_clinic_info(clinic_client):
    c = clinic_client.get("/api/clinic").get_json()
    assert c["name"] == "City Clinic"
    gen = c["departments"][0]
    assert gen["code"] == "GEN" and gen["shared_queue"] is True
    assert [d["room"] for d in gen["doctors"]] == ["Room 1", "Room 2"]

def test_register_without_department_when_only_general(clinic_client):
    t = reg(clinic_client).get_json()
    assert t["token_no"] == "GEN-001"
    assert t["shared_queue"] is True
    assert t["doctor_name"] is None and t["room"] is None   # decided when called

def test_whichever_doctor_is_free_takes_the_next_patient(clinic_client):
    a, b = deps(clinic_client)["GEN"]["doctors"]
    t1, t2, t3 = (reg(clinic_client, name=n).get_json() for n in "XYZ")
    # Dr. B presses first: gets token 1 even though nobody "assigned" it to them
    r = nxt(clinic_client, b["id"])
    assert r["now_serving"]["id"] == t1["id"] and r["now_serving"]["room"] == "Room 2"
    assert nxt(clinic_client, a["id"])["now_serving"]["id"] == t2["id"]
    # B finishes and takes token 3
    r = nxt(clinic_client, b["id"])
    assert r["finished"]["id"] == t1["id"] and r["now_serving"]["id"] == t3["id"]

def test_both_doctors_see_the_same_waiting_list(clinic_client):
    a, b = deps(clinic_client)["GEN"]["doctors"]
    for n in "XYZ":
        reg(clinic_client, name=n)
    qa = clinic_client.get(f"/api/doctors/{a['id']}/queue").get_json()
    qb = clinic_client.get(f"/api/doctors/{b['id']}/queue").get_json()
    assert qa["shared_queue"] is True
    assert [t["id"] for t in qa["waiting"]] == [t["id"] for t in qb["waiting"]]
    assert qa["doctor"]["waiting_count"] == 3

def test_emergency_first_in_shared_queue(clinic_client):
    a, _ = deps(clinic_client)["GEN"]["doctors"]
    reg(clinic_client); reg(clinic_client)
    e = reg(clinic_client, priority="emergency").get_json()
    assert nxt(clinic_client, a["id"])["now_serving"]["id"] == e["id"]

def test_skip_and_recall_in_shared_queue(clinic_client):
    a, b = deps(clinic_client)["GEN"]["doctors"]
    t1, t2, t3 = (reg(clinic_client, name=n).get_json() for n in "XYZ")
    nxt(clinic_client, a["id"])                                    # A calls t1
    clinic_client.post(f"/api/tokens/{t1['id']}/skip")             # t1 not present
    assert [t["id"] for t in clinic_client.get(f"/api/doctors/{b['id']}/queue")
            .get_json()["skipped"]] == [t1["id"]]                  # B sees it too
    clinic_client.post(f"/api/tokens/{t1['id']}/recall")
    # t1 is back at the front; the other doctor can take them
    assert nxt(clinic_client, b["id"])["now_serving"]["id"] == t1["id"]

def test_shared_queue_rejects_specific_doctor(clinic_client):
    a, _ = deps(clinic_client)["GEN"]["doctors"]
    assert reg(clinic_client, doctor_id=a["id"]).status_code == 400

def test_shared_eta_splits_over_two_doctors(clinic_client):
    a, b = deps(clinic_client)["GEN"]["doctors"]          # 10 min each
    for _ in range(4):
        reg(clinic_client)
    me = reg(clinic_client).get_json()
    assert me["people_ahead"] == 4 and me["eta_min"] == 20   # 4 ahead / 2 doctors * 10
    nxt(clinic_client, a["id"]); nxt(clinic_client, b["id"])  # both busy, 2 ahead
    s = clinic_client.get(f"/api/tokens/{me['public_code']}").get_json()
    assert s["people_ahead"] == 2 and s["eta_min"] == 15     # (2 + 1) / 2 * 10
    assert sorted(s["now_serving"]) == ["GEN-001", "GEN-002"]

def test_one_doctor_on_break_other_keeps_calling(clinic_client):
    a, b = deps(clinic_client)["GEN"]["doctors"]
    clinic_client.patch(f"/api/doctors/{a['id']}", json={"status": "break"})
    t = reg(clinic_client).get_json()
    assert nxt(clinic_client, b["id"])["now_serving"]["id"] == t["id"]

def test_both_on_break_reception_can_still_register(clinic_client):
    for d in deps(clinic_client)["GEN"]["doctors"]:
        clinic_client.patch(f"/api/doctors/{d['id']}", json={"status": "break"})
    assert reg(clinic_client).status_code == 201

def test_both_off_blocks_registration(clinic_client):
    for d in deps(clinic_client)["GEN"]["doctors"]:
        clinic_client.patch(f"/api/doctors/{d['id']}", json={"status": "off"})
    r = reg(clinic_client)
    assert r.status_code == 409 and r.get_json()["error"] == "No doctor available"

def test_display_shows_shared_next_once(clinic_client):
    a, _ = deps(clinic_client)["GEN"]["doctors"]
    for _ in range(4):
        reg(clinic_client)
    nxt(clinic_client, a["id"])
    gen = clinic_client.get("/api/display").get_json()["departments"][0]
    assert gen["shared_queue"] is True
    assert gen["next"] == ["GEN-002", "GEN-003", "GEN-004"]
    assert gen["doctors"][0]["now_serving"] == "GEN-001"
    assert all(d["next"] == [] for d in gen["doctors"])

# ---- 1 general doctor + 1 specialist ------------------------------------------------------

def test_mixed_needs_department(mixed_client):
    assert reg(mixed_client).status_code == 400
    d = deps(mixed_client)
    assert d["GEN"]["shared_queue"] is True and d["PAED"]["shared_queue"] is False

def test_specialist_has_own_queue(mixed_client):
    d = deps(mixed_client)
    gen_doc, paed_doc = d["GEN"]["doctors"][0], d["PAED"]["doctors"][0]
    g = reg(mixed_client, department_id=d["GEN"]["id"]).get_json()
    p = reg(mixed_client, department_id=d["PAED"]["id"], age=5).get_json()
    assert p["token_no"] == "PAED-001" and p["room"] == "Room 2"   # known up front
    assert g["token_no"] == "GEN-001"
    assert nxt(mixed_client, paed_doc["id"])["now_serving"]["id"] == p["id"]
    assert nxt(mixed_client, gen_doc["id"])["now_serving"]["id"] == g["id"]
    assert nxt(mixed_client, paed_doc["id"])["now_serving"] is None   # never takes GEN

def test_seed_clinic_with_patients(tmp_path, clock):
    for setup, busy in (("general", 2), ("mixed", 2)):
        c = db.connect(str(tmp_path / f"{setup}.db"))
        seed.seed_clinic(c, with_patients=True, setup=setup)
        s = q.stats_today(c)
        assert s["registered"] == len(seed.CLINIC_PATIENTS)
        assert s["in_consultation"] == busy
        c.close()

def test_clinic_endpoint_in_hospital_mode(client):
    assert len(client.get("/api/clinic").get_json()["departments"]) == 4
    assert client.post("/api/tokens", json={"name": "X"}).status_code == 400


# ---- doctor registration ---------------------------------------------------------------

def test_register_doctors_builds_queues(tmp_path, clock):
    import db as _db
    from app import create_app
    path = str(tmp_path / "empty.db")
    from conftest import login
    c = _db.connect(path); _db.init_schema(c); seed.create_logins(c); c.close()
    client = login(create_app({"DB_PATH": path, "PUBLIC_BASE_URL": "http://x",
                               "TESTING": True}).test_client())

    assert reg(client).status_code == 409                          # no doctors yet
    a = client.post("/api/doctors", json={"name": "Dr. A", "room": "Room 1", "type": "general", "username": "doc1", "password": "secret1x"})
    b = client.post("/api/doctors", json={"name": "Dr. B", "room": "Room 2", "type": "General", "username": "doc2", "password": "secret2x"})
    assert a.status_code == 201 and a.get_json()["shared_queue"] is True
    assert b.get_json()["department_code"] == "GEN"
    # two general doctors: one shared queue, divided between them as they call
    t1, t2 = reg(client).get_json(), reg(client).get_json()
    assert nxt(client, b.get_json()["id"])["now_serving"]["id"] == t1["id"]
    assert nxt(client, a.get_json()["id"])["now_serving"]["id"] == t2["id"]

    s = client.post("/api/doctors", json={"name": "Dr. S", "room": "Room 3",
                                          "type": "cardiology", "avg_consult_min": 15, "username": "doc3", "password": "secret3x"}).get_json()
    assert s["shared_queue"] is False and s["type"] == "Cardiology" and s["department_code"] == "CARD"
    s2 = client.post("/api/doctors", json={"name": "Dr. T", "room": "Room 4",
                                           "type": "Cardiology", "username": "doc4", "password": "secret4x"}).get_json()
    assert s2["department_code"] == "CARD"                          # same specialty reused
    d = deps(client)
    assert set(d) == {"GEN", "CARD"} and d["CARD"]["shared_queue"] is False
    # each cardiologist has their own queue
    c1 = reg(client, department_id=d["CARD"]["id"]).get_json()
    c2 = reg(client, department_id=d["CARD"]["id"]).get_json()
    assert {c1["doctor_id"], c2["doctor_id"]} == {s["id"], s2["id"]}


def test_register_doctor_validation(clinic_client):
    assert clinic_client.post("/api/doctors", json={"name": "X", "room": "R"}).status_code == 400
    assert clinic_client.post("/api/doctors", json={"name": "", "room": "R", "type": "general", "username": "doc5", "password": "secret5x"}).status_code == 400
    assert clinic_client.post("/api/doctors", json={"name": "X", "room": "R", "type": "general",
                                                    "avg_consult_min": 0}).status_code == 400
