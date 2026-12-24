"""Exercise the ZIP writer entirely on synthetic plans and traces in a temporary directory."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from bench import archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "results"
        self.out = self.base / "report" / "traces.zip"
        self.job = self.root / "baseline" / "trial-0"

    def fixtures(self, width=1):
        for arm in archive.VARIANTS:
            folder = self.root / arm
            jobs = [{"id": f"trial-{i}", "agent": arm, "model": f"m{i % 2}"} for i in range(width)]
            folder.mkdir(parents=True)
            (folder / "plan.json").write_text(json.dumps({"jobs": jobs}))
            for job in jobs:
                dest = folder / job["id"]
                dest.mkdir()
                (dest / "trace-1.jsonl").write_text('{"kind":"prompt","text":"test"}\n')
                result = dict(job, status="finished", attempt=1, passed=False)
                (dest / "result.json").write_text(json.dumps(result))

    def test_complete_run_all_members_verified_and_only_planned_files(self):
        self.fixtures(20)
        (self.job / "trace-2.jsonl").write_text('{"kind":"error"}\n')
        path = self.job / "result.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), attempt=2, status="error", passed=None)))
        (self.job.parent / "runs.csv").write_text("id,status\n")
        (self.job.parent / "summary.json").write_text("{}")
        (self.root / "run.log").write_text("not a trial")
        (self.job / ".env").write_text("not a trial")
        (self.job / "trace-2.jsonl.bak").write_text("not a trial")
        (self.job.parent / "extra").mkdir()
        (self.job.parent / "extra" / "result.json").write_text("not a trial")
        with redirect_stdout(io.StringIO()):
            archive.main(["--results", str(self.root), "--out", str(self.out)])
        with ZipFile(self.out) as zf:
            self.assertIsNone(zf.testzip())
            manifest = json.loads(zf.read("manifest.json"))
            self.assertTrue(manifest["complete"])
            self.assertEqual((manifest["planned"], manifest["recorded"], manifest["traces"]), (200, 200, 201))
            self.assertEqual((manifest["scored"], manifest["errors"]), (199, 1))
            self.assertEqual(manifest["variants"]["baseline"]["traces"], 21)
            self.assertEqual(len(zf.namelist()), 10 + 200 + 201 + 2 + 1)  # plans, results, traces, reports, manifest
            self.assertEqual(set(zf.namelist()), {"manifest.json", *manifest["files"]})
            for name, metadata in manifest["files"].items():
                data = zf.read(name)
                self.assertEqual(data, (self.root / name).read_bytes())
                self.assertEqual(metadata, {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                self.assertNotEqual(data, b"not a trial")
        original = self.out.read_bytes()
        archive.create_archive(self.root, self.out)
        self.assertEqual(self.out.read_bytes(), original)

    def test_checkpoint_retains_record_and_prior_attempt_during_retry(self):
        self.fixtures()
        live = self.job / "trace-2.jsonl"
        live.write_bytes(b'{"kind":"prompt"}\n{"ki')
        (self.root / "abc" / "trial-0" / "result.json").unlink()
        with self.assertRaisesRegex(ValueError, "Unfinished"):
            archive.create_archive(self.root, self.out)
        self.assertFalse(self.out.exists())
        manifest = archive.create_archive(self.root, self.out, partial=True)
        self.assertFalse(manifest["complete"])
        self.assertEqual((manifest["recorded"], manifest["traces"]), (8, 11))
        with ZipFile(self.out) as zf:
            self.assertIn("baseline/trial-0/result.json", zf.namelist())
            self.assertIn("baseline/trial-0/trace-1.jsonl", zf.namelist())
            self.assertEqual(zf.read("baseline/trial-0/trace-2.jsonl"), b'{"kind":"prompt"}\n')
        self.assertEqual(live.read_bytes(), b'{"kind":"prompt"}\n{"ki')

    def test_portable_paths_change_only_in_archive(self):
        self.fixtures()
        trace = self.job / "trace-1.jsonl"
        data = b'{"output":"/Users/someone/code /private/var/folders/ab/folder1/T/run/work"}\n'
        trace.write_bytes(data)
        manifest = archive.create_archive(self.root, self.out, portable=True)
        self.assertTrue(manifest["normalized_paths"])
        with ZipFile(self.out) as zf:
            output = json.loads(zf.read("baseline/trial-0/trace-1.jsonl"))["output"]
            self.assertEqual(output, "/Users/agent/code /var/folders/user/temp/T/run/work")
        self.assertEqual(trace.read_bytes(), data)

    def test_missing_trace_or_mismatched_result_rejected(self):
        self.fixtures()
        trace = self.job / "trace-1.jsonl"
        trace.unlink()
        with self.assertRaisesRegex(ValueError, "Missing trace"):
            archive.create_archive(self.root, self.out, partial=True)
        trace.write_text("{}\n")
        result = self.job / "result.json"
        result.write_text(json.dumps(dict(json.loads(result.read_text()), id="other")))
        with self.assertRaisesRegex(ValueError, "does not match"):
            archive.create_archive(self.root, self.out)

    def test_secret_detection_fails_without_leaking_or_replacing_destination(self):
        self.fixtures()
        self.out.parent.mkdir()
        self.out.write_bytes(b"previous")
        for value in ("sk-or-v1-" + "0"*64, "OPENROUTER_API_KEY=" + "X"*20,
                      "Authorization: Bearer " + "X"*20, "-----BEGIN PRIVATE KEY-----"):
            with self.subTest(value=value[:5]):
                (self.job / "trace-1.jsonl").write_text(json.dumps({"output": value}) + "\n")
                with self.assertRaisesRegex(ValueError, "credential") as caught:
                    archive.create_archive(self.root, self.out)
                self.assertNotIn(value, str(caught.exception))
                self.assertEqual(self.out.read_bytes(), b"previous")
                self.assertEqual(list(self.out.parent.iterdir()), [self.out])

    def test_job_path_or_alias_cannot_escape(self):
        self.fixtures()
        plan = self.job.parent / "plan.json"
        for name in ("/tmp", "../other", ".", "..", "sub/file", "a\\b", "E:drive"):
            with self.subTest(name=name):
                plan.write_text(json.dumps({"jobs": [{"id": name}]}))
                with self.assertRaisesRegex(ValueError, "Unsafe"):
                    archive.create_archive(self.root, self.out, partial=True)

    def test_linked_inputs_and_overwriting_sources_rejected(self):
        self.fixtures()
        trace = self.job / "trace-1.jsonl"
        unrelated = self.base / "unrelated"
        unrelated.write_text("{}\n")
        trace.unlink()
        trace.symlink_to(unrelated)
        with self.assertRaises(ValueError):
            archive.create_archive(self.root, self.out)
        trace.unlink()
        trace.hardlink_to(unrelated)
        with self.assertRaises(ValueError):
            archive.create_archive(self.root, self.out)
        with self.assertRaises(ValueError):
            archive.create_archive(self.root, self.job / "out.zip")
        self.job.rename(self.base / "renamed")
        self.job.symlink_to(self.base / "renamed", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Linked job"):
            archive.create_archive(self.root, self.out)

    def test_verified_before_atomic_replace(self):
        self.fixtures()
        self.out.parent.mkdir()
        self.out.write_bytes(b"previous")
        original = archive._write

        def corrupt(zf, name, data):
            original(zf, name, b"changed" if name.endswith(".jsonl") else data)

        with patch("bench.archive._write", side_effect=corrupt), self.assertRaisesRegex(ValueError, "verification"):
            archive.create_archive(self.root, self.out)
        self.assertEqual(self.out.read_bytes(), b"previous")
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])
