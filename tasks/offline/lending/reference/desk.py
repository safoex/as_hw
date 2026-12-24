"""Lending desk operations on schema v2."""
import sqlite3


def upgrade(db):
    if db.execute("PRAGMA user_version").fetchone()[0] == 2:
        return
    try:
        with db:
            # sqlite3 does not automatically start a transaction for DDL.
            db.execute("BEGIN")
            db.execute("""CREATE TABLE members (
                id INTEGER PRIMARY KEY,
                email TEXT UNIQUE NOT NULL CHECK(email <> '')
            )""")
            db.execute("""CREATE TABLE loans (
                ticket INTEGER PRIMARY KEY,
                copy TEXT NOT NULL,
                member_id INTEGER NOT NULL REFERENCES members(id),
                borrowed TEXT NOT NULL,
                returned TEXT CHECK(returned IS NULL OR returned >= borrowed)
            )""")
            db.execute("CREATE UNIQUE INDEX one_active ON loans(copy) WHERE returned IS NULL")
            db.execute("INSERT INTO members(email) SELECT DISTINCT lower(trim(email)) FROM circulation")
            db.execute("""INSERT INTO loans
                SELECT c.ticket, c.copy, m.id, c.borrowed, c.returned
                FROM circulation c JOIN members m ON lower(trim(c.email)) = m.email""")
            db.execute("DROP TABLE circulation")
            db.execute("PRAGMA user_version = 2")
    except sqlite3.IntegrityError as exc:
        raise ValueError("invalid legacy loans") from exc


def checkout(db, copy, email, day):
    email = email.strip(" ").lower()
    if not email:
        raise ValueError("empty email")
    try:
        with db:
            db.execute("INSERT INTO members(email) VALUES (?) ON CONFLICT(email) DO NOTHING", (email,))
            return db.execute("""INSERT INTO loans(copy, member_id, borrowed)
                SELECT ?, id, ? FROM members WHERE email = ?""", (copy, day, email)).lastrowid
    except sqlite3.IntegrityError as exc:
        raise ValueError("copy is busy") from exc


def checkin(db, ticket, day):
    with db:
        cursor = db.execute("""UPDATE loans SET returned = ?
            WHERE ticket = ? AND returned IS NULL AND borrowed <= ?""", (day, ticket, day))
        if not cursor.rowcount:
            raise ValueError("invalid return")
