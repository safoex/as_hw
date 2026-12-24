import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import reactions


class ReactionsTest(unittest.TestCase):
    def test_download(self):
        raw = Path("emoji-test.txt").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "d876ee249aa28eaa76cfa6dfaa702847a8d13b062aa488d465d0395ee8137ed9")

    def test_catalog(self):
        entries = reactions.catalog("emoji-test.txt")
        self.assertEqual(len(entries), 3773)
        self.assertEqual(entries["👩🏽‍💻"], {
            "group": "People & Body", "subgroup": "person-role",
            "version": "E4.0", "name": "woman technologist: medium skin tone",
        })
        self.assertEqual(entries["🙂‍↔️"]["version"], "E15.1")
        self.assertEqual(entries["🇪🇸"]["name"], "flag: Spain")
        self.assertNotIn("❤", entries)
        self.assertNotIn("🏽", entries)

    def test_alternate_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "small.txt")
            src.write_text(
                "# group: Travel\n# subgroup: ferry\n"
                "26F4 FE0F ; fully-qualified # ⛴️ E9.2 ferry: departure\n"
                "26F4 ; unqualified # ⛴ E9.2 ferry\n", encoding="utf-8")
            self.assertEqual(reactions.catalog(str(src)), {
                "⛴️": dict(group="Travel", subgroup="ferry", version="E9.2", name="ferry: departure")
            })

    def test_longest_match(self):
        data = reactions.catalog("emoji-test.txt")
        self.assertEqual(reactions.scan("❤🇪🇸👩🏽‍💻 1️⃣🙂‍↔️", data), [
            [1, 3, "🇪🇸"], [3, 7, "👩🏽‍💻"], [8, 11, "1️⃣"], [11, 15, "🙂‍↔️"]
        ])
        self.assertEqual(reactions.scan("👨‍👩‍👧‍👦", data), [[0, 7, "👨‍👩‍👧‍👦"]])
        self.assertEqual(reactions.scan("plain", {}), [])

    def cli(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "data.jsonl")
            path.write_text("\n\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            return json.loads(subprocess.check_output(
                [sys.executable, "reactions.py", str(path)], timeout=8))

    def test_event_order_and_top(self):
        events = [{"id": 8, "text": "🔥x🦄🔥"}, {"id": 8, "text": ""},
                  {"id": "c", "text": "😀😀🦄❤️❤️❤️"}]
        self.assertEqual(self.cli(events), {"events": [
            {"id": 8, "matches": [[0, 1, "🔥"], [2, 3, "🦄"], [3, 4, "🔥"]]},
            {"id": 8, "matches": []},
            {"id": "c", "matches": [[0, 1, "😀"], [1, 2, "😀"], [2, 3, "🦄"],
                                     [3, 5, "❤️"], [5, 7, "❤️"], [7, 9, "❤️"]]},
        ], "top": [["❤️", 3], ["🔥", 2], ["🦄", 2]]})

    def test_empty_export(self):
        self.assertEqual(self.cli([]), {"events": [], "top": []})
