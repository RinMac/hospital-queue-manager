"""Schema-level tests: the database itself must refuse bad data.
Run:  py -m unittest discover -s DB
"""
import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db  # noqa: E402

NOW = "2026-12-20T09:00:00"
TODAY = "2026-12-20"


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:")
        db.init_db(self.c)
        self.c.execute("INSERT INTO doctors (name, room, token_prefix) VALUES ('Dr A','R1','A')")
        self.c.execute("INSERT INTO doctors (name, room, token_prefix) VALUES ('Dr B','R2','B')")
        self.c.execute("INSERT INTO patients (name, created_at) VALUES ('P',?)", (NOW,))

    def token(self, seq=1, code=None, doctor=1, **kw):
        prefix = "ABC"[doctor - 1]
        cols = dict(token_no=f"{prefix}-{seq:03d}", seq=seq, public_code=code or f"code{doctor}{seq}",
                    patient_id=1, doctor_id=doctor, visit_date=TODAY, created_at=NOW)
        cols.update(kw)
        keys = ",".join(cols)
        self.c.execute(f"INSERT INTO tokens ({keys}) VALUES ({','.join('?'*len(cols))})",
                       list(cols.values()))
        return self.c.execute("SELECT last_insert_rowid()").fetchone()[0]

    def test_idempotent_init(self):
        db.init_db(self.c)

    def test_duplicate_prefix_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute("INSERT INTO doctors (name, room, token_prefix) VALUES ('Dr C','R3','A')")

    def test_duplicate_seq_same_doctor_same_day_rejected(self):
        self.token(1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.token(1, code="other")

    def test_same_seq_other_doctor_or_day_ok(self):
        self.token(1)
        self.token(1, doctor=2)                                   # B-001 and A-001 both exist
        self.token(1, code="nextday", visit_date="2026-12-21")    # numbering restarts daily

    def test_duplicate_public_code_rejected(self):
        self.token(1, code="same")
        with self.assertRaises(sqlite3.IntegrityError):
            self.token(2, code="same")

    def test_bad_priority_status_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.token(1, priority=5)
        with self.assertRaises(sqlite3.IntegrityError):
            self.token(2, status="Done")

    def test_priority_sorts_numerically(self):
        a = self.token(1, priority=2)
        b = self.token(2, priority=0)
        c = self.token(3, priority=1)
        order = [r[0] for r in self.c.execute(
            "SELECT id FROM tokens WHERE status='waiting' ORDER BY priority, id")]
        self.assertEqual(order, [b, c, a])

    def test_foreign_keys_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.token(1, patient_id=99)
        with self.assertRaises(sqlite3.IntegrityError):
            self.token(1, code="x", doctor=3)

    def test_bad_patient_data_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute("INSERT INTO patients (name, created_at) VALUES ('  ',?)", (NOW,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute("INSERT INTO patients (name, age, created_at) VALUES ('X',200,?)", (NOW,))

    def test_legal_status_moves(self):
        t = self.token(1)
        for s in ("called", "done"):
            self.c.execute("UPDATE tokens SET status=? WHERE id=?", (s, t))
        t2 = self.token(2)
        for s in ("called", "skipped", "waiting", "called", "done"):
            self.c.execute("UPDATE tokens SET status=? WHERE id=?", (s, t2))

    def test_illegal_status_moves(self):
        t = self.token(1)
        for bad in ("done", "skipped"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.c.execute("UPDATE tokens SET status=? WHERE id=?", (bad, t))
        self.c.execute("UPDATE tokens SET status='called' WHERE id=?", (t,))
        self.c.execute("UPDATE tokens SET status='done' WHERE id=?", (t,))
        with self.assertRaises(sqlite3.IntegrityError):   # done is final
            self.c.execute("UPDATE tokens SET status='waiting' WHERE id=?", (t,))

    def test_token_identity_immutable(self):
        t = self.token(1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute("UPDATE tokens SET public_code='hacked' WHERE id=?", (t,))
        with self.assertRaises(sqlite3.IntegrityError):   # can't move to the other doctor
            self.c.execute("UPDATE tokens SET doctor_id=2 WHERE id=?", (t,))

    def test_transaction_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with db.transaction(self.c):
                self.token(1)
                raise RuntimeError("boom")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tokens").fetchone()[0], 0)

    def test_time_helpers(self):
        self.assertRegex(db.now(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertRegex(db.today(), r"^\d{4}-\d\d-\d\d$")
        os.environ["HOSPITAL_TODAY"] = "2026-12-21"
        try:
            self.assertEqual(db.today(), "2026-12-21")
        finally:
            del os.environ["HOSPITAL_TODAY"]


if __name__ == "__main__":
    unittest.main()
