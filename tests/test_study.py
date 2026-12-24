"""Regression checks for the printable report. No model or network access."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from bench import paid, study


def trace_job(root, arm, job, passed, USD=0.01):
    folder = root / arm / job["id"]
    folder.mkdir()
    usage = {"input_tokens": 120, "cache_tokens": 50, "output_tokens": 12,
             "reasoning_tokens": 0, "cost_usd": USD, "provider": "fixture"}
    events = [{"kind": "assistant", "usage": usage, "tool_calls": []}]
    if arm in ("fold", "abe"):
        events += [{"kind": "fold", "usage": usage}, {"kind": "fold", "usage": None},
                   {"kind": "fold_result", "original_chars": 420, "compact_chars": 140,
                    "fallback": True, "passthrough": False}]
    events[0]["elapsed_s"] = 1
    if passed is not None:
        events.append({"kind": "grade", "passed": passed, "missing_sources": [], "exit_code": int(not passed),
                       "counts": {"tests": 1, "errors": 0, "failures": int(not passed), "skipped": 0},
                       "log": "test_trial (Example.test_trial) ... " + ("ok" if passed else "FAIL")})
    row = {**job, "status": "error" if passed is None else "timeout", "passed": passed,
           "agent_s": 332, "attempt": 1, "turns": 1, "tool_calls": 0,
           "first_input_tokens": 120, "cost_usd": None if len(events) > 1 else USD}
    (folder / "result.json").write_text(json.dumps(row))
    (folder / "trace-1.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


class StudyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.matrix = paid.plans()
        for arm, plan in self.matrix.items():
            dest = self.root / arm
            dest.mkdir()
            (dest / "plan.json").write_text(json.dumps(plan))

    def test_matched_rows_only_and_separate_infrastructure_errors(self):
        for arm, grades in {"baseline": [True, False, None], "fold": [False, True, True],
                            "combined": [True, False, False], "abe": [True, True, True]}.items():
            for job, grade in zip(self.matrix[arm]["jobs"], grades):
                trace_job(self.root, arm, job, grade)
        rows = study.records(self.root, partial=True)
        self.assertEqual(len(rows), 200)
        summary = {r["variant"]: r for r in study.summarize(rows) if r["model"] == "all"}
        self.assertEqual(summary["baseline"]["errors"], 1)
        self.assertEqual(summary["baseline"]["timeouts"], 2)
        self.assertEqual(summary["baseline"]["timeout_passes"], 1)
        self.assertAlmostEqual(summary["fold"]["reported_cost_usd"], 0.06)
        self.assertEqual(summary["fold"]["mean_reported_input_tokens"], 240)
        self.assertEqual(summary["fold"]["mean_reported_cache_tokens"], 100)
        self.assertEqual(summary["fold"]["fold_fallbacks"], 3)
        self.assertEqual(summary["fold"]["unmetered_events"], 3)
        pairs = {(r["variant"], r["reference"]): r for r in study.paired(rows) if r["model"] == "all"}
        pair = pairs["fold", "baseline"]
        self.assertEqual((pair["matched"], pair["wins"], pair["losses"]), (2, 1, 1))
        self.assertEqual(pair["change_pct_reported_input_tokens"], 100)
        self.assertEqual(pairs["abe", "combined"]["net"], 2)
        self.assertEqual(pairs["abe", "baseline"]["net"], 1)
        with self.assertRaisesRegex(ValueError, "pending"):
            study.records(self.root)

    def test_counters_and_totals_disagree(self):
        job = self.matrix["baseline"]["jobs"][0]
        trace_job(self.root, "baseline", job, True)
        path = self.root / "baseline" / job["id"] / "result.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), cost_usd=1.5)))
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            study.records(self.root, partial=True)

    def test_unmatched_manifest(self):
        path = self.root / "abe" / "plan.json"
        plan = json.loads(path.read_text())
        plan["jobs"].pop()
        path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "Unmatched plan"):
            study.records(self.root, partial=True)

    def test_charts_and_csv_cover_full_matrix(self):
        for arm, plan in self.matrix.items():
            for idx, job in enumerate(plan["jobs"]):
                trace_job(self.root, arm, job, idx % 3 == 0)
        out = self.root / "out"
        study.main(["--results", str(self.root), "--out", str(out)])
        for name, count in (("summary", 30), ("trials", 200), ("paired", 39), ("discovery", 40),
                            ("diagnostics", 200)):
            with (out / f"{name}.csv").open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), count)
        for name in ("outcomes", "usage"):
            svg = ElementTree.parse(out / f"{name}.svg")
            labels = list(svg.getroot().itertext())
            for key, _ in study.ARMS.values():
                self.assertIn(key, labels)
        for model in study.MODELS:
            svg = ElementTree.parse(out / f"{model}.svg")
            self.assertEqual(len(svg.findall(".//{*}g/{*}title")), 400)
        # 40 synthetic E trials carry double the otherwise constant three token counts.
        for name, count in (("metrics", 200), ("scales", 8), ("outliers", 120)):
            with (self.root / "reports" / f"{name}.csv").open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), count)

    def test_discovery_token_accounting_is_an_identity(self):
        rows = study.records(self.root, partial=True)
        for row in rows:
            row.update(passed=True, first_input_tokens=8000, input_tokens=100000, turns=10)
            if row["variant"] in ("discovery", "combined"):
                row.update(first_input_tokens=4000, input_tokens=125000, turns=14)
        effects = list(study.discovery_effect(rows))
        self.assertEqual(len(effects), 40)
        for row in effects:
            self.assertEqual(row["prompt_size_effect"], -40000)
            self.assertEqual(row["turn_count_effect"], 16000)
            self.assertEqual(row["later_growth_effect"], 49000)
            self.assertEqual(row["delta_input"], 25000)

    def test_fold_savings_and_passthrough(self):
        facts = study._facts([{"kind": "fold_result", "original_chars": 90, "compact_chars": 90,
                               "fallback": False, "passthrough": True},
                              {"kind": "fold_result", "original_chars": 1000, "compact_chars": 400,
                               "fallback": False, "passthrough": False}])
        self.assertEqual(facts["fold_tools"], 2)
        self.assertEqual(facts["fold_passthrough"], 1)
        self.assertEqual(facts["fold_selected"], 1)
        self.assertEqual(facts["original_chars"] - facts["compact_chars"], 600)
