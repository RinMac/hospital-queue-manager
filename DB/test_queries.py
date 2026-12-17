"""Tests for queries.py. Run:  py -m unittest discover -s DB"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db       # noqa: E402
import queries  # noqa: E402

TODAY = "2026-12-20"


class QueryTests(unittest.TestCase):
    def setUp(self):
        os.environ["HOSPITAL_TODAY"] = TODAY
        self.c = db.connect(":memory:")
        db.init_db(self.c)
        self.c.execute("INSERT INTO doctors (name, room, token_prefix) VALUES ('Dr A','Room 1','A')")
        self.c.execute("INSERT INTO doctors (name, room, token_prefix) VALUES ('Dr B','Room 2','B')")
        self.seq = {}

    def tearDown(self):
        os.environ.pop("HOSPITAL_TODAY", None)

    def add(self, name, doctor=1, priority=2, age=30, day=TODAY, created="2026-12-20T09:00:00"):
        key = (doctor, day)
        self.seq[key] = self.seq.get(key, 0) + 1
        n = self.seq[key]
        prefix = "AB"[doctor - 1]
        self.c.execute("INSERT INTO patients (name, age, created_at) VALUES (?,?,?)",
                       (name, age, created))
        pid = self.c.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.c.execute(
            "INSERT INTO tokens (token_no, seq, public_code, patient_id, doctor_id, priority, "
            "visit_date, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (f"{prefix}-{n:03d}", n, f"c{prefix}{day}{n}", pid, doctor, priority, day, created))
        return self.c.execute("SELECT last_insert_rowid()").fetchone()[0]

    def move(self, tid, status, **cols):
        sets = ", ".join(["status=?"] + [f"{k}=?" for k in cols])
        self.c.execute(f"UPDATE tokens SET {sets} WHERE id=?", [status, *cols.values(), tid])

    def test_empty_queue(self):
        q = queries.doctor_queue(self.c, 1)
        self.assertIsNone(q["now_serving"])
        self.assertEqual((q["waiting"], q["skipped"]), ([], []))
        b = queries.display_board(self.c)
        self.assertEqual(len(b["doctors"]), 2)
        self.assertEqual(b["recent_calls"], [])
        s = queries.stats_today(self.c)
        self.assertEqual((s["total"], s["avg_wait_min"], s["avg_consult_min"]), (0, None, None))

    def test_unknown_doctor_returns_none(self):
        self.assertIsNone(queries.doctor_queue(self.c, 99))

    def test_each_doctor_sees_only_own_patients(self):
        self.add("ForA1", doctor=1)
        self.add("ForB1", doctor=2)
        self.add("ForA2", doctor=1)
        a = [t["patient_name"] for t in queries.doctor_queue(self.c, 1)["waiting"]]
        b = [t["patient_name"] for t in queries.doctor_queue(self.c, 2)["waiting"]]
        self.assertEqual(a, ["ForA1", "ForA2"])
        self.assertEqual(b, ["ForB1"])

    def test_waiting_order_emergency_first(self):
        self.add("Normal1")
        self.add("Normal2")
        self.add("Senior", priority=1)
        self.add("Emergency", priority=0)
        names = [t["patient_name"] for t in queries.doctor_queue(self.c, 1)["waiting"]]
        self.assertEqual(names, ["Emergency", "Senior", "Normal1", "Normal2"])

    def test_display_per_doctor_now_serving_and_next_three(self):
        ids = [self.add(f"P{i}", doctor=1) for i in range(5)]
        self.add("Bob", doctor=2)
        self.move(ids[0], "called", called_at="2026-12-20T09:05:00")
        b = queries.display_board(self.c)
        da, dbb = b["doctors"]
        self.assertEqual((da["now_serving"], da["next"]), ("A-001", ["A-002", "A-003", "A-004"]))
        self.assertEqual((dbb["now_serving"], dbb["next"]), (None, ["B-001"]))
        self.assertEqual(b["recent_calls"][0]["token_no"], "A-001")
        self.assertEqual(b["recent_calls"][0]["room"], "Room 1")

    def test_skipped_listed_and_recall_returns_to_original_place(self):
        a, _, _ = self.add("A"), self.add("B"), self.add("C")
        self.move(a, "called", called_at="2026-12-20T09:05:00")
        self.move(a, "skipped")
        q = queries.doctor_queue(self.c, 1)
        self.assertEqual([t["token_no"] for t in q["skipped"]], ["A-001"])
        self.move(a, "waiting")
        order = [t["token_no"] for t in queries.doctor_queue(self.c, 1)["waiting"]]
        self.assertEqual(order, ["A-001", "A-002", "A-003"])

    def test_yesterday_ignored(self):
        self.add("Old", day="2026-12-19")
        self.add("New")
        q = queries.doctor_queue(self.c, 1)
        self.assertEqual([t["patient_name"] for t in q["waiting"]], ["New"])
        self.assertEqual(queries.stats_today(self.c)["total"], 1)

    def test_stats_clinic_and_per_doctor(self):
        a = self.add("A", doctor=1)
        b = self.add("B", doctor=1)
        self.add("C", doctor=2)
        self.move(a, "called", called_at="2026-12-20T09:10:00")
        self.move(a, "done", completed_at="2026-12-20T09:20:00")   # waited 10, consult 10
        self.move(b, "called", called_at="2026-12-20T09:30:00")    # waited 30
        s = queries.stats_today(self.c)
        self.assertEqual((s["total"], s["waiting"], s["in_consultation"], s["seen"]), (3, 1, 1, 1))
        self.assertEqual(s["avg_wait_min"], 20.0)
        self.assertEqual(s["avg_consult_min"], 10.0)
        self.assertEqual([d["total"] for d in s["by_doctor"]], [2, 1])
        s2 = queries.stats_today(self.c, 2)
        self.assertEqual((s2["total"], s2["seen"], s2["avg_wait_min"]), (1, 0, None))

    def test_recent_calls_newest_first_and_limited_across_doctors(self):
        ids = [self.add(f"P{i}", doctor=1 + i % 2) for i in range(7)]
        for i, t in enumerate(ids):
            self.move(t, "called", called_at=f"2026-12-20T09:{10+i:02d}:00")
        r = queries.display_board(self.c)["recent_calls"]
        self.assertEqual(len(r), 5)
        self.assertEqual(r[0]["token_no"], "A-004")   # 7th patient (i=6) -> doctor 1, 4th for A
        self.assertEqual(r[1]["room"], "Room 2")


if __name__ == "__main__":
    unittest.main()
