"""Lending desk operations. Existing statements still assume schema v1."""


def upgrade(db):
    if db.execute("PRAGMA user_version").fetchone()[0] == 2:
        return
    raise NotImplementedError("write migration")


def checkout(db, copy, email, day):
    with db:
        return db.execute(
            "INSERT INTO circulation(copy, email, borrowed) VALUES (?, ?, ?)",
            (copy, email, day),
        ).lastrowid


def checkin(db, ticket, day):
    with db:
        db.execute("UPDATE circulation SET returned=? WHERE ticket=?", (day, ticket))
