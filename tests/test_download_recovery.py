"""Exercise the real fetch CLI and inspector with mocked, pinned downloads."""
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch

from bench import runner
from bench.sandbox import Sandbox


class DownloadTests(unittest.TestCase):
    name = "emoji-test.txt"
    data = b"1F600 ; fully-qualified # sample\n"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sb = Sandbox(temp.name, runner.tasks()["emoji"])
        self.path = self.sb.work / self.name
        self.url = self.sb.sources[self.name]["url"]
        self.sb.sources[self.name]["sha256"] = hashlib.sha256(self.data).hexdigest()
        (self.sb.tools / "sources.json").write_text(json.dumps(self.sb.sources))
        stub = patch("bench.sandbox.download", return_value=self.data)
        self.download = stub.start()
        self.addCleanup(stub.stop)

    def inspect(self):
        return self.sb.inspect_task("online", "emoji_examples", {"query": "sample", "limit": 1}, 10)

    def test_bad_redirect_recovered_by_inspector(self):
        code, _, err = self.sb.execute(f"fetch {self.url}?unpinned > {self.name}", 10)
        self.assertNotEqual(code, 0)
        self.assertIn(f"fetch {self.name} > {self.name}", err)
        self.assertEqual(self.path.read_bytes(), b"")
        self.download.assert_not_called()
        self.assertEqual(self.inspect()["matches"], 1)
        self.assertEqual(self.path.read_bytes(), self.data)
        self.assertEqual(self.sb.fetched, {self.name})
        self.download.assert_called_once_with(self.sb.sources[self.name])

    def test_repair_same_size_corruption_and_reuse_valid_local_file(self):
        self.path.write_bytes(b"x" * len(self.data))
        self.assertEqual(self.inspect()["matches"], 1)
        self.assertEqual(self.path.read_bytes(), self.data)
        inode = self.path.stat().st_ino
        self.assertEqual(self.inspect()["matches"], 1)
        self.assertEqual(self.path.stat().st_ino, inode)
        self.download.assert_called_once()
        self.assertEqual(list(self.sb.work.glob(".source.*")), [])

    def test_cli_accepts_exact_name_and_exact_manifest_url_only(self):
        for arg in (self.url, self.name):
            self.assertEqual(self.sb.execute(f"fetch {arg}", 10), (0, self.data.decode(), ""))
        self.assertFalse(self.path.exists())
        self.download.assert_called_once()
        code, out, _ = self.sb.execute("fetch --list", 10)
        self.assertEqual((code, out.strip()), (0, f"{self.name} {self.url}"))
        for arg in ("https://example.invalid/emoji-test.txt", self.url + ".bak", "../emoji-test.txt"):
            code, out, err = self.sb.execute(f"fetch {arg}", 10)
            self.assertNotEqual(code, 0)
            self.assertEqual(out, "")
            self.assertIn("fetch --list", err)

    def test_inspector_never_follows_links_or_replaces_directory(self):
        target = self.sb.work / "other"
        target.write_bytes(b"keep")
        for create in (lambda: self.path.symlink_to(target), lambda: self.path.hardlink_to(target)):
            create()
            with self.assertRaisesRegex(ValueError, "linked or nonregular"):
                self.inspect()
            self.assertEqual(target.read_bytes(), b"keep")
            self.path.unlink()
        self.path.mkdir()
        with self.assertRaisesRegex(ValueError, "linked or nonregular"):
            self.inspect()
        self.assertTrue(self.path.is_dir())

    def test_wrong_cached_bytes_leave_original_in_place(self):
        self.path.write_bytes(b"keep")
        self.download.return_value = b"unexpected"
        with self.assertRaisesRegex(ValueError, "Unexpected digest"):
            self.inspect()
        self.assertEqual(self.path.read_bytes(), b"keep")
        self.assertFalse(list(self.sb.work.glob(".source.*")))
