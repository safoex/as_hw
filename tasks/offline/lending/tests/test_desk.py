import sqlite3
import unittest

import desk


ROWS = [
    (19, "red", "  Kai@example.net", "2024-01-02", "2024-01-02"),
    (2, "red", "sue@desk.io", "2024-01-03", None),
    (11, "blue", "KAI@EXAMPLE.NET ", "2024-03-01", None),
    (4, "red", " SUE@desk.io ", "2024-01-01", "2024-02-01"),
]


class LendingTests(unittest.TestCase):
    def legacy(self, rows=ROWS):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA user_version=1;
            CREATE TABLE circulation(ticket INTEGER PRIMARY KEY, copy TEXT NOT NULL,
                email TEXT NOT NULL, borrowed TEXT NOT NULL, returned TEXT);
        """)
        with db:
            db.executemany("INSERT INTO circulation VALUES(?, ?, ?, ?, ?)", rows)
        return db

    def snapshot(self, db):
        self.assertFalse(db.in_transaction)
        return (db.execute("PRAGMA user_version").fetchone()[0], list(db.iterdump()))

    def test_normalize_preserve_and_repeat(self):
        db = self.legacy()
        desk.upgrade(db)
        saved = self.snapshot(db)
        self.assertEqual(saved[0], 2)
        self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='circulation'").fetchall())
        self.assertEqual(db.execute("SELECT count(*) FROM members").fetchone(), (2,))
        data = db.execute("""SELECT ticket,copy,email,borrowed,returned FROM loans
                              JOIN members ON id=member_id ORDER BY ticket""").fetchall()
        self.assertEqual(data, sorted((t, c, e.strip().lower(), b, r) for t, c, e, b, r in ROWS))
        desk.upgrade(db)
        self.assertEqual(self.snapshot(db), saved)

    def test_bad_legacy_rows_roll_back_schema_and_data(self):
        for copy, email, returned in [("blue", "a@b", None), ("a", "   ", None),
                                     ("a", "b@c", "2024-05-01")]:
            with self.subTest(copy=copy, email=email):
                db = self.legacy(ROWS + [(25, copy, email, "2024-06-01", returned)])
                original = self.snapshot(db)
                with self.assertRaises(ValueError):
                    desk.upgrade(db)
                self.assertEqual(self.snapshot(db), original)

    def test_direct_sql_constraints(self):
        db = self.legacy()
        desk.upgrade(db)
        member = db.execute("SELECT id FROM members LIMIT 1").fetchone()[0]
        with db:
            db.execute("INSERT INTO loans(copy,member_id,borrowed,returned) VALUES(?,?,?,?)",
                       ("blue", member, "2023-02-01", "2023-02-02"))
        for sql, args in [
            ("INSERT INTO loans(copy,member_id,borrowed) VALUES('red',?,'2025-01-01')", (member,)),
            ("UPDATE loans SET returned='2024-02-29' WHERE ticket=11", ()),
            ("UPDATE loans SET member_id=(SELECT max(id)+1 FROM members) WHERE ticket=2", ()),
            ("UPDATE loans SET returned=NULL WHERE ticket=19", ()),
            ("INSERT INTO members(email) VALUES('kai@example.net')", ()),
        ]:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError), db:
                db.execute(sql, args)

    def test_checkout_and_reuse(self):
        db = self.legacy([])
        desk.upgrade(db)
        first = desk.checkout(db, "Ab'12", " O'Neal@Library.org ", "2025-09-10")
        self.assertIs(type(first), int)
        self.assertFalse(db.in_transaction)
        desk.checkin(db, first, "2025-09-10")
        self.assertFalse(db.in_transaction)
        second = desk.checkout(db, "Ab'12", "o'neal@library.org", "2025-09-11")
        self.assertNotEqual(first, second)
        self.assertEqual(db.execute("SELECT email FROM members").fetchall(), [("o'neal@library.org",)])
        self.assertEqual(dict(db.execute("SELECT ticket,returned FROM loans")),
                         {first: "2025-09-10", second: None})
        self.assertFalse(db.in_transaction)

    def test_failed_checkouts_are_atomic(self):
        db = self.legacy()
        desk.upgrade(db)
        original = self.snapshot(db)
        for copy, email in [("red", "fresh@desk.io"), ("unused", "   ")]:
            with self.assertRaises(ValueError):
                desk.checkout(db, copy, email, "2025-01-01")
            self.assertEqual(self.snapshot(db), original)

    def test_failed_returns_are_atomic(self):
        db = self.legacy()
        desk.upgrade(db)
        original = self.snapshot(db)
        for ticket, day in [(404, "2025-01-01"), (19, "2025-01-01"), (11, "2024-02-29")]:
            with self.assertRaises(ValueError):
                desk.checkin(db, ticket, day)
            self.assertEqual(self.snapshot(db), original)
