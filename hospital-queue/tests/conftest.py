import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402
import queue_logic  # noqa: E402
import seed  # noqa: E402
from app import create_app  # noqa: E402


def login(client, username="reception", password=None):
    """Log the test client in (reception by default) and return it.
    A bare name like 'kapoor' means kapoor@careflow.clinic (a seeded doctor)."""
    if "@" not in username:
        username = f"{username}@{seed.EMAIL_DOMAIN}"
    if password is None:
        password = seed.RECEPTION_LOGIN[1] if username == seed.RECEPTION_LOGIN[0] else seed.DOCTOR_PASSWORD
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.get_json()
    return client


class Clock:
    """Controllable time, so tests can move to 'tomorrow' or let minutes pass."""
    def __init__(self):
        self.current = datetime(2026, 12, 20, 9, 0, 0)

    def __call__(self):
        return self.current


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(queue_logic, "now", c)
    return c


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def conn(db_path, clock):
    c = db.connect(db_path)
    seed.seed(c)
    yield c
    c.close()


@pytest.fixture
def depts(conn):
    rows = conn.execute("SELECT code, id FROM departments").fetchall()
    return {r["code"]: r["id"] for r in rows}


@pytest.fixture
def client(db_path, conn):
    app = create_app({"DB_PATH": db_path, "PUBLIC_BASE_URL": "http://192.168.1.5:5000",
                      "TESTING": True})
    return login(app.test_client())


def _clinic_app(tmp_path, setup):
    path = str(tmp_path / f"clinic-{setup}.db")
    c = db.connect(path)
    seed.seed_clinic(c, setup=setup)
    c.close()
    app = create_app({"DB_PATH": path, "PUBLIC_BASE_URL": "http://192.168.1.5:5000",
                      "TESTING": True})
    return login(app.test_client())


@pytest.fixture
def clinic_client(tmp_path, clock):
    """2 general doctors sharing one queue."""
    return _clinic_app(tmp_path, "general")


@pytest.fixture
def mixed_client(tmp_path, clock):
    """1 general doctor + 1 specialist (Paediatrics), separate queues."""
    return _clinic_app(tmp_path, "mixed")
