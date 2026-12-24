"""Compare one reference with two repeats without model or network requests."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from bench import archive, lightning_study, paid


class LightningStudyTests(unittest.TestCase):
    def make_archive(self, path, original):
        root = path.parent / path.stem
        for arm, plan in paid.plans(lightning_rerun=True).items():
            folder = root / arm
            if original:
                plan["jobs"] = [job for job in plan["jobs"] if job["repeat"] == 1]
            folder.mkdir(parents=True)
            (folder / "plan.json").write_text(json.dumps(plan))
            for job in plan["jobs"]:
                dest = folder / job["id"]
                dest.mkdir()
                passed = not original and job["repeat"] == 2
                n = job["repeat"] * 100
                usage = dict(input_tokens=n, cache_tokens=10, output_tokens=20, cost_usd=0.001)
                r = dict(job, passed=passed, status="finished", attempt=1, started="fixture", turns=1,
                         agent_s=11, wall_s=12, uncached_input_tokens=n-10, **usage)
                (dest / "result.json").write_text(json.dumps(r))
                events = [dict(kind="assistant", turn=1, elapsed_s=11, usage=usage, tool_calls=[]),
                          dict(kind="grade", passed=passed, exit_code=int(not passed), missing_sources=[],
                               counts=dict(tests=1, failures=int(not passed), errors=0, skipped=0),
                               log="test_run (Case.test_run) ... " + ("ok" if passed else "FAIL"))]
                (dest / "trace-1.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        archive.create_archive(root, path, lightning_rerun=True)

    def test_explicit_matrix_and_denominators(self):
        with tempfile.TemporaryDirectory() as d:
            original = Path(d) / "original.zip"
            out = Path(d) / "report"
            self.make_archive(original, True)
            self.make_archive(out / "traces.zip", False)
            lightning_study.main(["--original", str(original), "--out", str(out), "--from-archive"])
            with (out / "trials.csv").open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), 60)
            with (out / "summary.csv").open() as f:
                summaries = {r["phase"]: r for r in csv.DictReader(f) if r["variant"] == "both"}
            old, new = summaries["original"], summaries["revised"]
            self.assertEqual((old["trials"], new["trials"]), ("20", "40"))
            self.assertEqual((old["passed"], new["passed"]), ("0", "20"))
            self.assertEqual(float(new["mean_input_tokens"]), 150)
            self.assertEqual((new["methods_ok"], new["methods_run"]), ("20", "40"))
            self.assertEqual(new["online_trials"], "20")
            self.assertIn("Revised 2", list(ElementTree.parse(out / "comparison.svg").getroot().itertext()))
            with self.assertRaisesRegex(ValueError, "Unexpected comparison matrix"):
                lightning_study.load_trials(original, "revised")
