PRAGMA foreign_keys = ON;
PRAGMA user_version = 1;
CREATE TABLE circulation (
    ticket INTEGER PRIMARY KEY,
    copy TEXT NOT NULL,
    email TEXT NOT NULL,
    borrowed TEXT NOT NULL,
    returned TEXT
);
INSERT INTO circulation VALUES
    (7, 'blue',  ' Mira@Desk.io ', '2026-03-01', '2026-03-02'),
    (8, 'green', 'mira@desk.io',   '2026-03-05', NULL),
    (9, 'blue',  'Fin@Desk.io',    '2026-03-06', NULL);
