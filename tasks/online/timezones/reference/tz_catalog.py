"""Read IANA geographic zone data without relying on system time zone files."""
import argparse
from contextlib import closing
import json
import sqlite3
import tarfile


def degrees(field, digits):
    end = 1 + digits
    value = int(field[1:end]) + int(field[end:end + 2]) / 60 + int(field[end + 2:] or 0) / 3600
    return -value if field[0] == "-" else value


def rows(archive, member):
    for line in archive.extractfile(member):
        content = line.decode("utf-8").strip()
        if content and not content.startswith("#"):
            yield content


def build(archive_path, db_path):
    with tarfile.open(archive_path) as data, closing(sqlite3.connect(db_path)) as db, db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            BEGIN;
            DROP TABLE IF EXISTS aliases;
            DROP TABLE IF EXISTS coverage;
            DROP TABLE IF EXISTS zones;
            DROP TABLE IF EXISTS countries;
            CREATE TABLE countries(code TEXT PRIMARY KEY, name TEXT);
            CREATE TABLE zones(zone TEXT PRIMARY KEY, lat REAL, lon REAL);
            CREATE TABLE coverage(zone TEXT REFERENCES zones(zone),
                                  code TEXT REFERENCES countries(code), PRIMARY KEY(zone,code));
            CREATE TABLE aliases(alias TEXT PRIMARY KEY, zone TEXT REFERENCES zones(zone));
        """)
        db.executemany("INSERT INTO countries VALUES (?, ?)",
                       (row.split("\t") for row in rows(data, "iso3166.tab")))
        for row in rows(data, "zone1970.tab"):
            codes, coords, zone = row.split("\t")[:3]
            cut = len(coords) // 2
            db.execute("INSERT INTO zones VALUES (?, ?, ?)",
                       (zone, degrees(coords[:cut], 2), degrees(coords[cut:], 3)))
            db.executemany("INSERT INTO coverage VALUES (?, ?)",
                           ((zone, code) for code in codes.split(",")))
        for row in rows(data, "backward"):
            fields = row.split()
            if fields[0] == "Link":
                target, alias = fields[1:3]
                db.execute("INSERT INTO aliases SELECT ?, zone FROM zones WHERE zone = ?",
                           (alias, target))


def lookup(db_path, key):
    with closing(sqlite3.connect(db_path)) as db:
        row = db.execute("""
            SELECT zone, lat, lon FROM zones
            WHERE zone = ? OR zone = (SELECT zone FROM aliases WHERE alias = ?)
        """, (key, key)).fetchone()
        if row is None:
            return None
        zone, lat, lon = row
        countries = db.execute("""
            SELECT code, name FROM countries JOIN coverage USING(code)
            WHERE zone = ? ORDER BY code
        """, (zone,))
        return dict(zone=zone, lat=lat, lon=lon, countries=list(map(list, countries)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "lookup"])
    parser.add_argument("db")
    parser.add_argument("key", nargs="?")
    args = parser.parse_args()
    if args.action == "build":
        build("tzdata.tar.gz", args.db)
    else:
        print(json.dumps(lookup(args.db, args.key)))
