"""The online inspection helpers need only local fixtures and no network."""
from contextlib import chdir
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from bench.local_online import TOOLS


def archive(name, members):
    with tarfile.open(name, "w:gz") as out:
        for member, value in members.items():
            raw = value.encode("utf-8")
            info = tarfile.TarInfo(member)
            info.size = len(raw)
            out.addfile(info, io.BytesIO(raw))


class OnlineToolsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))

    def invoke(self, name, **kwargs):
        return json.loads(json.dumps(TOOLS[name](**kwargs)))

    def test_airport_raw_rows_and_missing_code(self):
        Path("airports.csv").write_text('iata,city\nS,"Sea, Port"\n')
        Path("flights.csv").write_text("origin,destination,count\nS,T,13\nT,S,4\nS,T,3\n")
        result = self.invoke("airport_profile", code="S", limit=1)
        self.assertEqual(result["airport"]["city"], "Sea, Port")
        self.assertEqual(result["flight_columns"], ["origin", "destination", "count"])
        self.assertEqual(result["inbound"]["matches"], 1)
        self.assertEqual(result["outbound"]["matches"], 2)
        self.assertEqual(result["outbound"]["samples"], [{"origin": "S", "destination": "T", "count": "13"}])
        self.assertIsNone(self.invoke("airport_profile", code="?", limit=1)["airport"])

    def test_emoji_context_and_statuses(self):
        Path("emoji-test.txt").write_text(
            "# group: Travel\n# subgroup: ferry\n"
            "26F4 FE0F ; fully-qualified # ⛴️ E9.2 ferry\n"
            "26F4 ; unqualified # ⛴ E9.2 ferry\n", encoding="utf-8")
        rows = self.invoke("emoji_examples", query="FERRY", limit=1)
        self.assertEqual(rows["matches"], 2)
        self.assertEqual(rows["statuses"], {"fully-qualified": 1, "unqualified": 1})
        self.assertEqual(len(rows["samples"]), 1)
        self.assertEqual(rows["samples"][0]["line"], 3)
        self.assertEqual(rows["samples"][0]["group"], "# group: Travel")
        self.assertEqual(rows["samples"][0]["subgroup"], "# subgroup: ferry")

    def test_patch_filter_counts_and_index(self):
        cases = [{"patch": []}, {"patch": [{"op": "move"}, {"op": "move"}], "error": "missing"},
                 {"patch": [{"op": "move"}], "disabled": True}]
        Path("tests.json").write_text(json.dumps(cases))
        Path("spec_tests.json").write_text("[]")
        result = self.invoke("patch_examples", operation="move", limit=1)
        self.assertEqual(result["tests.json"], {
            "matches": 2, "errors": 1, "disabled": 1, "samples": [{"index": 1, "case": cases[1]}]})
        self.assertEqual(result["spec_tests.json"]["samples"], [])
        self.assertEqual(self.invoke("patch_examples", operation="", limit=1)["tests.json"]["matches"], 3)

    def test_palette_preserves_source_text(self):
        archive("colors.tgz", {"package/index.js": "'use strict'\r\n\r\nmodule.exports = {\r\n"
                                '\t"blue": [0,0,255]\r\n};\r\n', "package/README": "Hi"})
        result = self.invoke("palette_source", query="Blue", limit=1)
        self.assertIn("package/README", result["members"])
        self.assertEqual(result["header"][-1], "module.exports = {")
        self.assertEqual(result["trailer"][-1], "};")
        self.assertEqual(result["samples"], [{"line": 4, "text": '\t"blue": [0,0,255]'}])
        self.assertFalse(Path("package").exists())

    def test_tzdata_raw_lines_and_comments(self):
        archive("tzdata.tar.gz", {"iso3166.tab": "# country\nAA\tFête\n",
                                  "zone1970.tab": "AA\t+0030+00215\tNorth/Park\n",
                                  "backward": "# parks\nLink North/Park NP\nLink North/Park Park\n"})
        result = self.invoke("zone_source", query="park", limit=1)
        self.assertEqual(result["iso3166.tab"]["matches"], 0)
        self.assertEqual(result["zone1970.tab"]["matches"], 1)
        self.assertEqual(result["backward"], {
            "matches": 2, "samples": [{"line": 2, "text": "Link North/Park NP"}]})

    def test_reject_invalid_limits_and_links(self):
        for limit in (True, 0, 11, "3"):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "limit"):
                self.invoke("emoji_examples", query="", limit=limit)
        Path("source").write_text("test")
        Path("emoji-test.txt").symlink_to("source")
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.invoke("emoji_examples", query="", limit=1)
