"""Tests for queries.py. Run:  python -m unittest tests/test_queries.py -v"""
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
        self.c.execute("INSERT INTO doctor (id, name, room) VALUES (1,'Dr A','Room 1')")
        self.n = 0

    def tearDown(self):
        os.environ.pop("HOSPITAL_TODAY", None)

    def add(self, name, priority=2, age=30, day=TODAY, created="2026-12-20T09:00:00"):
        self.n += 1
        self.c.execute("INSERT INTO patients (name, age, created_at) VALUES (?,?,?)",
                       (name, age, created))
        pid = self.c.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.c.execute(
            "INSERT INTO tokens (token_no, seq, public_code, patient_id, priority, visit_date, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (f"T-{self.n:03d}", self.n, f"c{day}{self.n}", pid, priority, day, created))
        return self.c.execute("SELECT last_insert_rowid()").fetchone()[0]

    def move(self, tid, status, **cols):
        sets = ", ".join(["status=?"] + [f"{k}=?" for k in cols])
        self.c.execute(f"UPDATE tokens SET {sets} WHERE id=?", [status, *cols.values(), tid])

    def test_empty_queue(self):
        q = queries.doctor_queue(self.c)
        self.assertIsNone(q["now_serving"])
        self.assertEqual((q["waiting"], q["skipped"]), ([], []))
        b = queries.display_board(self.c)
        self.assertEqual((b["now_serving"], b["next"], b["recent_calls"]), (None, [], []))
        s = queries.stats_today(self.c)
        self.assertEqual((s["total"], s["avg_wait_min"], s["avg_consult_min"]), (0, None, None))

    def test_waiting_order_emergency_first(self):
        self.add("Normal1")
        self.add("Normal2")
        self.add("Senior", priority=1)
        self.add("Emergency", priority=0)
        names = [t["patient_name"] for t in queries.doctor_queue(self.c)["waiting"]]
        self.assertEqual(names, ["Emergency", "Senior", "Normal1", "Normal2"])

    def test_display_next_three_and_now_serving(self):
        ids = [self.add(f"P{i}") for i in range(5)]
        self.move(ids[0], "called", called_at="2026-12-20T09:05:00")
        b = queries.display_board(self.c)
        self.assertEqual(b["now_serving"], "T-001")
        self.assertEqual(b["next"], ["T-002", "T-003", "T-004"])
        self.assertEqual(b["recent_calls"][0]["token_no"], "T-001")
        self.assertEqual(b["recent_calls"][0]["room"], "Room 1")

    def test_skipped_listed_and_recall_returns_to_original_place(self):
        a, b_, c = self.add("A"), self.add("B"), self.add("C")
        self.move(a, "called", called_at="2026-12-20T09:05:00")
        self.move(a, "skipped")
        q = queries.doctor_queue(self.c)
        self.assertEqual([t["token_no"] for t in q["skipped"]], ["T-001"])
        self.move(a, "waiting")
        order = [t["token_no"] for t in queries.doctor_queue(self.c)["waiting"]]
        self.assertEqual(order, ["T-001", "T-002", "T-003"])

    def test_yesterday_ignored(self):
        self.add("Old", day="2026-12-19")
        self.add("New")
        q = queries.doctor_queue(self.c)
        self.assertEqual([t["patient_name"] for t in q["waiting"]], ["New"])
        self.assertEqual(queries.stats_today(self.c)["total"], 1)

    def test_stats(self):
        a = self.add("A", created="2026-12-20T09:00:00")
        b = self.add("B", created="2026-12-20T09:00:00")
        self.add("C")
        self.move(a, "called", called_at="2026-12-20T09:10:00")
        self.move(a, "done", completed_at="2026-12-20T09:20:00")   # waited 10, consult 10
        self.move(b, "called", called_at="2026-12-20T09:30:00")    # waited 30
        s = queries.stats_today(self.c)
        self.assertEqual((s["total"], s["waiting"], s["in_consultation"], s["seen"]), (3, 1, 1, 1))
        self.assertEqual(s["avg_wait_min"], 20.0)
        self.assertEqual(s["avg_consult_min"], 10.0)

    def test_recent_calls_newest_first_and_limited(self):
        ids = [self.add(f"P{i}") for i in range(7)]
        for i, t in enumerate(ids):
            self.move(t, "called", called_at=f"2026-12-20T09:{10+i:02d}:00")
        r = queries.display_board(self.c)["recent_calls"]
        self.assertEqual(len(r), 5)
        self.assertEqual(r[0]["token_no"], "T-007")


if __name__ == "__main__":
    unittest.main()
