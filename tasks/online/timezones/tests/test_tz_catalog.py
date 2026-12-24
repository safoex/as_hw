from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest

import tz_catalog


class ZoneTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name, "catalog.db"))

    def test_source(self):
        self.assertEqual(hashlib.sha256(Path("tzdata.tar.gz").read_bytes()).hexdigest(),
                         "0d0434459acbd2059a7a8da1f3304a84a86591f6ed69c6248fffa502b6edffe3")

    def test_schema(self):
        tz_catalog.build("tzdata.tar.gz", self.db)
        with closing(sqlite3.connect(self.db)) as db:
            for table, count, pk in [
                ("countries", 249, ["code"]), ("zones", 312, ["zone"]),
                ("coverage", 421, ["zone", "code"]), ("aliases", 229, ["alias"]),
            ]:
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], count)
                cols = db.execute(f"PRAGMA table_info({table})").fetchall()
                self.assertEqual([c[1] for c in sorted(cols, key=lambda x: x[5]) if c[5]], pk)
            self.assertEqual({(r[2], r[3]) for r in db.execute("PRAGMA foreign_key_list(coverage)")},
                             {("zones", "zone"), ("countries", "code")})
            self.assertEqual({(r[2], r[3]) for r in db.execute("PRAGMA foreign_key_list(aliases)")},
                             {("zones", "zone")})
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_alias_and_coordinates(self):
        tz_catalog.build("tzdata.tar.gz", self.db)
        nyc = tz_catalog.lookup(self.db, "US/Eastern")
        self.assertEqual(nyc, tz_catalog.lookup(self.db, "America/New_York"))
        self.assertEqual(nyc["zone"], "America/New_York")
        self.assertAlmostEqual(nyc["lat"], 40 + 42 / 60 + 51 / 3600, delta=1e-6)
        self.assertAlmostEqual(nyc["lon"], -74 - 23 / 3600, delta=1e-6)
        islands = tz_catalog.lookup(self.db, "Pacific/Chatham")
        self.assertAlmostEqual(islands["lat"], -43.95, delta=1e-6)
        self.assertAlmostEqual(islands["lon"], -176.55, delta=1e-6)
        self.assertIsNone(tz_catalog.lookup(self.db, "UTC"))
        self.assertIsNone(tz_catalog.lookup(self.db, "us/eastern"))

    def test_cli(self):
        base = [sys.executable, "tz_catalog.py"]
        subprocess.run(base + ["build", self.db], check=True, timeout=8)
        out = subprocess.check_output(base + ["lookup", self.db, "Asia/Dubai"], timeout=8)
        result = json.loads(out)
        self.assertEqual([c[0] for c in result["countries"]], ["AE", "OM", "RE", "SC", "TF"])
        self.assertEqual(result["countries"][0][1], "United Arab Emirates")

    def test_rebuild_from_smaller_release(self):
        tz_catalog.build("tzdata.tar.gz", self.db)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE unrelated AS SELECT 42 AS number")
            db.commit()
        path = self.db + ".tgz"
        with tarfile.open(path, "w:gz") as tgz:
            for name, text in {
                "iso3166.tab": "# country\nBB\tB Bay\nAA\tÁ Tower\n",
                "zone1970.tab": "BB,AA\t-0030+00215\tNorth/Park\n",
                "backward": "Link   North/Park\tNP # comment\nLink Etc/Other NO\n",
            }.items():
                member = tarfile.TarInfo(name)
                content = text.encode("utf-8")
                member.size = len(content)
                tgz.addfile(member, io.BytesIO(content))
        tz_catalog.build(path, self.db)
        Path(path).unlink()
        self.assertIsNone(tz_catalog.lookup(self.db, "US/Eastern"))
        self.assertIsNone(tz_catalog.lookup(self.db, "NO"))
        self.assertEqual(tz_catalog.lookup(self.db, "NP"), dict(
            zone="North/Park", lat=-0.5, lon=2.25, countries=[["AA", "Á Tower"], ["BB", "B Bay"]]))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT * FROM unrelated").fetchone(), (42,))
            self.assertEqual(db.execute("SELECT count(*) FROM countries").fetchone(), (2,))
