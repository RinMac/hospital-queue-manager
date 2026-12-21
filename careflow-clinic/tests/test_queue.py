"""Blueprint section 8 testing checklist, plus a few extra edge cases."""
import threading
from datetime import timedelta

import db
import queue_logic as q


def register(client, dept_id, name="Test Patient", **extra):
    body = {"name": name, "phone": "9876543210", "age": 30, "department_id": dept_id}
    body.update(extra)
    return client.post("/api/tokens", json=body)


def doctors_in(client, dept_id):
    deps = client.get("/api/departments").get_json()
    return next(d for d in deps if d["id"] == dept_id)["doctors"]


# ---- registration ------------------------------------------------------------------

def test_numbering_is_per_department(client, depts):
    nos = [register(client, depts["CARD"]).get_json()["token_no"] for _ in range(3)]
    ortho = register(client, depts["ORTH"]).get_json()["token_no"]
    assert nos == ["CARD-001", "CARD-002", "CARD-003"]
    assert ortho == "ORTH-001"


def test_register_returns_contract_fields(client, depts):
    r = register(client, depts["CARD"], name="Anita Desai", age=67, priority="normal")
    assert r.status_code == 201
    t = r.get_json()
    for key in ("id", "token_no", "public_code", "priority", "status", "department_name",
                "doctor_name", "room", "people_ahead", "eta_min", "track_url"):
        assert key in t
    assert t["status"] == "waiting"
    assert t["track_url"] == f"http://192.168.1.5:5000/t/{t['public_code']}"


def test_senior_auto_upgrade(client, depts):
    assert register(client, depts["GEN"], age=65, priority="normal").get_json()["priority"] == "senior"
    assert register(client, depts["GEN"], age=59).get_json()["priority"] == "normal"
    # emergency is never downgraded
    assert register(client, depts["GEN"], age=80, priority="emergency").get_json()["priority"] == "emergency"


def test_empty_name_is_400(client, depts):
    r = register(client, depts["GEN"], name="   ")
    assert r.status_code == 400
    assert "error" in r.get_json()


def test_bad_inputs_are_400(client, depts):
    assert register(client, depts["GEN"], age=131).status_code == 400
    assert register(client, depts["GEN"], age="abc").status_code == 400
    assert register(client, depts["GEN"], phone="12345").status_code == 400
    assert register(client, depts["GEN"], priority="vip").status_code == 400
    assert register(client, 999).status_code == 400
    assert client.post("/api/tokens", data="not json").status_code == 400


def test_phone_and_age_optional(client, depts):
    r = client.post("/api/tokens", json={"name": "Walk-in", "department_id": depts["GEN"]})
    assert r.status_code == 201


def test_least_busy_auto_assign_splits_2_and_2(client, depts):
    tokens = [register(client, depts["CARD"]).get_json() for _ in range(4)]
    per_doctor = {}
    for t in tokens:
        per_doctor[t["doctor_id"]] = per_doctor.get(t["doctor_id"], 0) + 1
    assert sorted(per_doctor.values()) == [2, 2]


def test_all_doctors_on_break_is_409(client, depts, monkeypatch):
    import config
    monkeypatch.setattr(config, "REGISTER_DURING_BREAK", False)   # blueprint's original rule
    for d in doctors_in(client, depts["CARD"]):
        assert client.patch(f"/api/doctors/{d['id']}", json={"status": "break"}).status_code == 200
    r = register(client, depts["CARD"])
    assert r.status_code == 409
    assert r.get_json()["error"] == "No doctor available"


def test_doctor_on_break_gets_no_new_patients(client, depts):
    a, b = doctors_in(client, depts["CARD"])
    client.patch(f"/api/doctors/{a['id']}", json={"status": "break"})
    for _ in range(3):
        assert register(client, depts["CARD"]).get_json()["doctor_id"] == b["id"]


def test_explicit_doctor_must_belong_to_department(client, depts):
    card_doc = doctors_in(client, depts["CARD"])[0]
    assert register(client, depts["ORTH"], doctor_id=card_doc["id"]).status_code == 400
    assert register(client, depts["CARD"], doctor_id=card_doc["id"]).get_json()["doctor_id"] == card_doc["id"]


def test_numbering_restarts_next_day(client, depts, clock):
    assert register(client, depts["CARD"]).get_json()["token_no"] == "CARD-001"
    assert register(client, depts["CARD"]).get_json()["token_no"] == "CARD-002"
    clock.current += timedelta(days=1)
    assert register(client, depts["CARD"]).get_json()["token_no"] == "CARD-001"


def test_yesterdays_waiting_tokens_not_in_todays_queue(client, depts, clock):
    doc = doctors_in(client, depts["ORTH"])[0]
    register(client, depts["ORTH"])
    clock.current += timedelta(days=1)
    r = client.post(f"/api/doctors/{doc['id']}/next").get_json()
    assert r["now_serving"] is None


def test_concurrent_registrations_get_different_numbers(db_path, conn, depts, clock):
    results, errors = [], []

    def worker(i):
        c = db.connect(db_path)
        try:
            results.append(q.create_token(c, {"name": f"P{i}", "department_id": depts["GEN"]})["token_no"])
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            c.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sorted(results) == [f"GEN-{i:03d}" for i in range(1, 11)]


# ---- call next -----------------------------------------------------------------------

def test_emergency_is_called_next(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    for _ in range(3):
        register(client, depts["ORTH"])
    emergency = register(client, depts["ORTH"], priority="emergency").get_json()
    r = client.post(f"/api/doctors/{doc['id']}/next").get_json()
    assert r["now_serving"]["token_no"] == emergency["token_no"]


def test_senior_before_normal(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    register(client, depts["ORTH"], age=30)
    senior = register(client, depts["ORTH"], age=70).get_json()
    r = client.post(f"/api/doctors/{doc['id']}/next").get_json()
    assert r["now_serving"]["id"] == senior["id"]


def test_call_next_twice(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    first = register(client, depts["ORTH"]).get_json()
    second = register(client, depts["ORTH"]).get_json()
    r1 = client.post(f"/api/doctors/{doc['id']}/next").get_json()
    assert r1["finished"] is None and r1["now_serving"]["id"] == first["id"]
    assert r1["waiting_count"] == 1
    r2 = client.post(f"/api/doctors/{doc['id']}/next").get_json()
    assert r2["finished"]["id"] == first["id"] and r2["finished"]["status"] == "done"
    assert r2["finished"]["completed_at"] is not None
    assert r2["now_serving"]["id"] == second["id"] and r2["now_serving"]["status"] == "called"
    assert r2["waiting_count"] == 0


def test_call_next_on_empty_queue(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    r = client.post(f"/api/doctors/{doc['id']}/next")
    assert r.status_code == 200
    assert r.get_json() == {"finished": None, "now_serving": None, "waiting_count": 0}


def test_call_next_ends_break(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    client.patch(f"/api/doctors/{doc['id']}", json={"status": "break"})
    client.post(f"/api/doctors/{doc['id']}/next")
    assert client.get(f"/api/doctors/{doc['id']}/queue").get_json()["doctor"]["status"] == "available"


def test_call_next_when_off_is_409(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    client.patch(f"/api/doctors/{doc['id']}", json={"status": "off"})
    assert client.post(f"/api/doctors/{doc['id']}/next").status_code == 409


def test_unknown_doctor_is_404(client):
    assert client.post("/api/doctors/999/next").status_code == 404
    assert client.get("/api/doctors/999/queue").status_code == 404
    assert client.patch("/api/doctors/999", json={"status": "off"}).status_code == 404


def test_bad_doctor_status_is_400(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    assert client.patch(f"/api/doctors/{doc['id']}", json={"status": "sleeping"}).status_code == 400


# ---- done / skip / recall --------------------------------------------------------

def test_done_on_waiting_token_is_409_and_nothing_changes(client, depts):
    t = register(client, depts["ORTH"]).get_json()
    r = client.post(f"/api/tokens/{t['id']}/done")
    assert r.status_code == 409
    assert client.get(f"/api/tokens/{t['public_code']}").get_json()["status"] == "waiting"


def test_skip_then_recall_returns_to_original_place(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    a = register(client, depts["ORTH"], name="A").get_json()
    b = register(client, depts["ORTH"], name="B").get_json()
    c = register(client, depts["ORTH"], name="C").get_json()

    assert client.post(f"/api/doctors/{doc['id']}/next").get_json()["now_serving"]["id"] == a["id"]
    skipped = client.post(f"/api/tokens/{a['id']}/skip").get_json()
    assert skipped["status"] == "skipped"
    queue = client.get(f"/api/doctors/{doc['id']}/queue").get_json()
    assert [t["id"] for t in queue["skipped"]] == [a["id"]]
    assert queue["now_serving"] is None

    # B is called; then A turns up late and is recalled
    assert client.post(f"/api/doctors/{doc['id']}/next").get_json()["now_serving"]["id"] == b["id"]
    assert client.post(f"/api/tokens/{a['id']}/recall").get_json()["status"] == "waiting"
    queue = client.get(f"/api/doctors/{doc['id']}/queue").get_json()
    assert [t["id"] for t in queue["waiting"]] == [a["id"], c["id"]]   # A ahead of C again
    assert client.post(f"/api/doctors/{doc['id']}/next").get_json()["now_serving"]["id"] == a["id"]


def test_invalid_moves_are_409(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    t = register(client, depts["ORTH"]).get_json()
    assert client.post(f"/api/tokens/{t['id']}/skip").status_code == 409     # waiting
    assert client.post(f"/api/tokens/{t['id']}/recall").status_code == 409   # waiting
    client.post(f"/api/doctors/{doc['id']}/next")
    assert client.post(f"/api/tokens/{t['id']}/done").get_json()["status"] == "done"
    assert client.post(f"/api/tokens/{t['id']}/done").status_code == 409     # already done
    assert client.post("/api/tokens/999/done").status_code == 404


# ---- patient page: position and ETA ----------------------------------------------------

def test_wrong_code_is_404_with_no_data(client):
    r = client.get("/api/tokens/wrongcode")
    assert r.status_code == 404
    assert r.get_json() == {"error": "Token not found"}
    assert client.get("/t/wrongcode").status_code == 404


def test_public_view_hides_private_fields(client, depts):
    t = register(client, depts["ORTH"]).get_json()
    pub = client.get(f"/api/tokens/{t['public_code']}").get_json()
    for hidden in ("id", "patient_phone", "patient_age", "doctor_id"):
        assert hidden not in pub
    assert pub["token_no"] == t["token_no"]


def test_people_ahead_drops_after_each_call(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]   # Dr. Kapoor, 12 min default
    for _ in range(3):
        register(client, depts["ORTH"])
    me = register(client, depts["ORTH"]).get_json()
    assert me["people_ahead"] == 3 and me["eta_min"] == 36
    client.post(f"/api/doctors/{doc['id']}/next")
    s = client.get(f"/api/tokens/{me['public_code']}").get_json()
    assert s["people_ahead"] == 2 and s["eta_min"] == 36   # (2 + 1 being seen) * 12
    client.post(f"/api/doctors/{doc['id']}/next")
    assert client.get(f"/api/tokens/{me['public_code']}").get_json()["people_ahead"] == 1


def test_eta_learns_from_real_visits(client, depts, clock):
    doc = doctors_in(client, depts["ORTH"])[0]
    for _ in range(5):
        register(client, depts["ORTH"])
    me = register(client, depts["ORTH"]).get_json()
    # 3 real visits of 4 minutes each
    for _ in range(4):
        client.post(f"/api/doctors/{doc['id']}/next")
        clock.current += timedelta(minutes=4)
    s = client.get(f"/api/tokens/{me['public_code']}").get_json()
    assert s["people_ahead"] == 1
    assert s["eta_min"] == 8    # (1 ahead + 1 being seen) * 4 min learned average


# ---- read-only views -------------------------------------------------------------------

def test_departments_shape(client, depts):
    register(client, depts["CARD"])
    deps = client.get("/api/departments").get_json()
    assert len(deps) == 4
    card = next(d for d in deps if d["code"] == "CARD")
    assert card["waiting_count"] == 1 and len(card["doctors"]) == 2


def test_display_board(client, depts):
    doc = doctors_in(client, depts["ORTH"])[0]
    for _ in range(5):
        register(client, depts["ORTH"])
    emergency = register(client, depts["ORTH"], priority="emergency").get_json()
    client.post(f"/api/doctors/{doc['id']}/next")
    board = client.get("/api/display").get_json()
    ortho = next(d for d in board["departments"] if d["code"] == "ORTH")
    row = ortho["doctors"][0]
    assert row["now_serving"] == emergency["token_no"]
    assert row["now_serving_priority"] == "emergency"
    assert row["next"] == ["ORTH-001", "ORTH-002", "ORTH-003"]
    call = board["recent_calls"][0]
    assert call["token_no"] == emergency["token_no"] and call["room"] == "Room 5"
    assert set(call) >= {"id", "token_no", "room", "called_at"}


def test_stats(client, depts, clock):
    doc = doctors_in(client, depts["ORTH"])[0]
    register(client, depts["ORTH"])
    register(client, depts["ORTH"])
    clock.current += timedelta(minutes=10)
    client.post(f"/api/doctors/{doc['id']}/next")
    clock.current += timedelta(minutes=6)
    client.post(f"/api/doctors/{doc['id']}/next")
    s = client.get("/api/stats").get_json()
    assert s["registered"] == 2 and s["seen"] == 1 and s["in_consultation"] == 1
    assert s["avg_wait_min"] == 13.0      # (10 + 16) / 2
    assert s["avg_consult_min"] == 6.0


def test_unknown_api_route_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and "error" in r.get_json()


def test_pages_serve_placeholders(client, depts):
    t = register(client, depts["ORTH"]).get_json()
    for path in ("/reception", "/doctor/1", "/display", f"/t/{t['public_code']}"):
        assert client.get(path).status_code == 200


def test_seed_with_patients(tmp_path, clock):
    import seed
    c = db.connect(str(tmp_path / "demo.db"))
    seed.seed(c, with_patients=True)
    s = q.stats_today(c)
    assert s["registered"] == len(seed.PATIENTS)
    assert s["in_consultation"] == 6        # every doctor has called someone
    c.close()
