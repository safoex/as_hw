A lending desk is upgrading its SQLite database. Finish `desk.py` so old records
migrate atomically and new checkouts cannot double-book a copy. Use only Python
3.12 and its standard library, offline. Keep the existing function signatures.
`sample.sql` shows version 1. Callers pass an idle sqlite3 connection with foreign
keys enabled and default transaction settings. Use the supplied connection, leave
it open, and commit on success or roll back on failure. No transaction should
remain open when a call finishes.

Implement `upgrade(db)` for databases at PRAGMA user_version 1 or 2.

* On v1, replace `circulation` with `members(id INTEGER PRIMARY KEY, email TEXT
  UNIQUE NOT NULL)` and `loans(ticket INTEGER PRIMARY KEY, copy TEXT NOT NULL,
  member_id INTEGER NOT NULL REFERENCES members(id), borrowed TEXT NOT NULL,
  returned TEXT)`. Merge member emails after stripping outer ASCII spaces and
  lowercasing (emails are ASCII). Member IDs are arbitrary. Keep every ticket,
  copy and date intact. NULL returned means active. Dates are valid ISO dates
  YYYY-MM-DD. A loan can be returned on the day it was borrowed.
* Enforce in SQLite, even on direct writes, that at most one loan per copy is
  active and that returned is NULL or >= borrowed. Historical loans may overlap.
* Empty normalized emails, invalid date ordering or duplicate active copies
  must raise ValueError on migration and leave the entire v1 database unchanged,
  including its schema and version. On success remove the old table and set
  user_version to 2. A second upgrade is a no-op.

For v2 implement `checkout(db, copy, email, day)` and `checkin(db, ticket, day)`.
Checkout normalizes and upserts the member and inserts an active loan, returning
its new integer ticket. Reject empty emails or busy copies with ValueError,
without leaving a new member behind. Checkin sets returned for an active ticket.
Reject missing tickets, already-returned tickets and dates before borrowed with
ValueError. Inputs otherwise meet the types and date format above.

Exercise both the sample and rollback paths before finishing.
