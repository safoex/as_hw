"""Synthetic batch comparisons. No sandbox, credentials or network needed."""
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from bench import compare


def turn(cost, calls=0):
    return {"kind": "assistant", "usage": {"cost_usd": cost, "input_tokens": 40,
            "cache_tokens": 0, "output_tokens": 6},
            "tool_calls": [{"function": {"name": "get_tool_info"}}] * calls}


def trace(dest, number, *events):
    path = dest / f"trace-{number}.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    return path


def record(dest, passed, **data):
    result = {"attempt": 1, "passed": passed, "status": "error" if passed is None else "finished",
              "agent_s": 1.5, "input_tokens": 100, "cache_tokens": 20, "output_tokens": 10,
              "first_input_tokens": 50, "cost_usd": 0.02, "tool_counts": {}, **data}
    (dest / "result.json").write_text(json.dumps(result))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def batch(self, name, models):
        jobs, folders = [], []
        for i, model in enumerate(models):
            # Batch-specific IDs force the comparison to use actual trial identity.
            job = {"id": f"{name}-{i}", "model": model, "model_id": "vendor/" + model,
                   "suite": "online", "task": "emoji", "repeat": i + 1}
            jobs.append(job)
            dest = self.root / name / job["id"]
            dest.mkdir(parents=True)
            folders.append(dest)
        (self.root / name / "plan.json").write_text(json.dumps({"jobs": jobs}))
        return folders

    def summary(self, name, model="all"):
        return next(r for r in compare.collect(self.root) if r["variant"] == name and r["model"] == model)

    def test_scored_overlap_and_unknown_cache(self):
        baseline = self.batch("baseline", ["a", "a", "a", "b", "b"])
        discovery = self.batch("discovery", ["a", "a", "a", "b", "b"])
        record(baseline[0], True, input_tokens=200)
        record(baseline[1], False)
        record(baseline[2], True, input_tokens=900, cache_tokens=None)
        record(baseline[3], None)
        record(discovery[0], False, cache_tokens=0)
        record(discovery[1], True, cache_tokens=None)
        record(discovery[2], None)
        record(discovery[3], True, input_tokens=700)
        base = self.summary("baseline")
        self.assertEqual((base["planned"], base["recorded"], base["scored"]), (5, 4, 3))
        self.assertEqual((base["errors"], base["failed"], base["passed"]), (1, 1, 2))
        self.assertEqual(base["mean_input_tokens"], 400)
        self.assertIsNone(base["mean_cache_tokens"])
        row = self.summary("discovery")
        self.assertEqual((row["matched_jobs"], row["wins"], row["losses"]), (2, 1, 1))
        self.assertEqual((row["baseline_passed"], row["matched_passed"]), (1, 1))
        self.assertEqual(row["mean_input_tokens"], 300)
        self.assertEqual((row["baseline_mean_input_tokens"], row["matched_mean_input_tokens"]), (150, 100))
        self.assertEqual(row["baseline_mean_cache_tokens"], 20)
        self.assertIsNone(row["matched_mean_cache_tokens"])
        self.assertEqual(row["cache_known_jobs"], 2)
        self.assertEqual(self.summary("discovery", "b")["matched_jobs"], 0)

    def test_multiple_attempts_and_usage_fallback(self):
        dest, = self.batch("combined", ["a"])
        trace(dest, 1, turn(0.1, calls=8), {"kind": "compaction"}, {"kind": "error"})
        trace(dest, 2, turn(0.2, calls=1), {"kind": "compaction"}, turn(0.3, calls=2),
              {"kind": "compaction"}, {"kind": "grade", "passed": True})
        (dest / "result.json").write_text(json.dumps({"attempt": 2, "passed": True, "agent_s": 3.25}))
        row = self.summary("combined")
        self.assertEqual((row["attempts"], row["open_attempts"], row["scored"]), (2, 0, 1))
        self.assertEqual((row["compactions"], row["discovery_calls"]), (2, 3))
        self.assertEqual((row["mean_first_input_tokens"], row["mean_input_tokens"]), (40, 80))
        self.assertEqual((row["mean_output_tokens"], row["mean_cache_tokens"]), (12, 0))
        self.assertEqual((row["mean_agent_s"], row["scored_cost_usd"]), (3.25, 0.5))
        self.assertAlmostEqual(row["known_attempt_cost_usd"], 0.6)
        self.assertEqual(row["incomplete_attempt_costs"], 0)

    def test_active_retry_and_truncated_trace(self):
        dest, = self.batch("compaction", ["a"])
        record(dest, None, attempt=9, cost_usd=0.1)
        for i in range(1, 10):
            trace(dest, i, turn(0.1))
        latest = trace(dest, 10, turn(0.2), turn(None))
        with latest.open("a") as out:
            out.write('{"kind":"assis')
        row = self.summary("compaction")
        self.assertEqual((row["attempts"], row["open_attempts"]), (10, 1))
        self.assertEqual((row["recorded"], row["errors"], row["scored"]), (0, 0, 0))
        self.assertEqual(row["incomplete_attempt_costs"], 1)
        self.assertAlmostEqual(row["known_attempt_cost_usd"], 1.1)

    def test_cli_writes_both_exports_without_baseline(self):
        job, = self.batch("discovery", ["a"])
        trace(job, 1, turn(0.02))
        record(job, False, tool_counts={"get_tool_info": 2, "bash": 4})
        with redirect_stdout(io.StringIO()) as output:
            compare.main(["--results", str(self.root)])
        self.assertIn("1/1 recorded", output.getvalue())
        report = (self.root / "comparison.md").read_text()
        self.assertIn("No scored pairs yet", report)
        with (self.root / "comparison.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["planned"], "")
        self.assertEqual(rows[1]["discovery_calls"], "2")
        self.assertEqual(rows[1]["known_attempt_cost_usd"], "0.02")
        self.assertEqual(rows[1]["matched_jobs"], "0")

    def test_markdown_pair_deltas_and_no_cross_model_matches(self):
        a, b = self.batch("baseline", ["a", "b"])
        c, d = self.batch("combined", ["a", "other"])
        for job in (a, b):
            record(job, False, input_tokens=1100)
        for job in (c, d):
            record(job, True, input_tokens=100)
        row = self.summary("combined")
        self.assertEqual((row["matched_jobs"], row["wins"], row["losses"]), (1, 1, 0))
        report = compare.markdown(compare.collect(self.root))
        self.assertIn("0 → 1", report)
        self.assertIn("-1,000", report)

    def test_only_add_policy_batches_with_plans(self):
        baseline, = self.batch("baseline", ["a"])
        record(baseline, False)
        self.assertEqual(compare.BATCHES, ("baseline", "discovery", "compaction", "combined"))
        self.assertEqual(tuple(r["variant"] for r in compare.collect(self.root) if r["model"] == "all"),
                         compare.BATCHES)
        self.assertNotIn("Tool policy totals", compare.markdown(compare.collect(self.root)))
        for name in ("policy", "abc", "classified", "abd"):
            job, = self.batch(name, ["a"])
            record(job, True, retries=1, checks=2)
            row = self.summary(name)
            self.assertEqual((row["matched_jobs"], row["wins"], row["retries"], row["checks"]), (1, 1, 1, 2))
        rows = compare.collect(self.root)
        self.assertEqual(len([r for r in rows if r["model"] == "all"]), 8)
        self.assertIn("Tool policy totals", compare.markdown(rows))

    def test_classifier_trace_usage_is_a_subset_and_not_an_agent_turn(self):
        job, = self.batch("abd", ["a"])
        classifier = {"kind": "classifier", "usage": {"cost_usd": 0.02, "input_tokens": 50,
                                                      "cache_tokens": 45, "output_tokens": 2}}
        trace(job, 1, turn(0.1), classifier, {"kind": "error"})
        trace(job, 2, turn(0.1), classifier, {"kind": "check"}, {"kind": "retry"},
              {"kind": "check"}, classifier, turn(0.2, calls=1), {"kind": "compaction"})
        (job / "result.json").write_text(json.dumps({"attempt": 2, "passed": True, "agent_s": 2,
                                                     "turns": 2, "classifier_calls": 2}))
        row = self.summary("abd")
        self.assertEqual(row["known_attempt_cost_usd"], 0.46)
        self.assertEqual(row["scored_cost_usd"], 0.34)
        self.assertEqual(row["mean_first_input_tokens"], 40)
        self.assertEqual((row["mean_input_tokens"], row["mean_cache_tokens"], row["mean_output_tokens"]),
                         (180, 90, 16))
        self.assertEqual((row["classifier_calls"], row["classifier_input_tokens"], row["classifier_cache_tokens"],
                          row["classifier_output_tokens"], row["classifier_cost_usd"]), (2, 100, 90, 4, 0.04))
        self.assertEqual((row["retries"], row["checks"], row["compactions"], row["discovery_calls"]), (1, 2, 1, 1))

    def test_saved_usage_includes_classifier_and_matched_deltas_once(self):
        baseline, = self.batch("baseline", ["a"])
        record(baseline, True, input_tokens=40)
        job, failed = self.batch("classified", ["a", "a"])
        trace(job, 1, turn(0.02), dict(turn(0.03), kind="classifier"))
        record(job, True, turns=1, classifier_calls=1, classifier_cost_usd=0.03,
               input_tokens=80, cost_usd=0.05, checks=1, retries=0)
        record(failed, None, classifier_calls=10, classifier_cost_usd=0.02, cost_usd=0.07)
        row = self.summary("classified")
        self.assertEqual((row["known_attempt_cost_usd"], row["scored_cost_usd"]), (0.12, 0.05))
        self.assertEqual((row["classifier_calls"], row["classifier_cost_usd"]), (1, 0.03))
        self.assertEqual((row["baseline_mean_input_tokens"], row["matched_mean_input_tokens"]), (40, 80))
        self.assertEqual((row["baseline_mean_cost_usd"], row["matched_mean_cost_usd"]), (0.02, 0.05))

    def test_classifier_unknown_usage_does_not_count_as_free(self):
        job, active = self.batch("classified", ["a", "a"])
        trace(job, 1, turn(0.02), {"kind": "classifier", "usage": None})
        trace(active, 1, turn(0.03), dict(turn(0.04), kind="classifier"))
        (job / "result.json").write_text(json.dumps({"attempt": 1, "passed": True, "agent_s": 2, "turns": 1}))
        row = self.summary("classified")
        self.assertEqual((row["classifier_calls"], row["open_attempts"]), (1, 1))
        self.assertEqual(row["known_attempt_cost_usd"], 0.09)
        self.assertEqual(row["incomplete_attempt_costs"], 1)
        self.assertIsNone(row["mean_input_tokens"])
        self.assertIsNone(row["classifier_input_tokens"])
        self.assertIsNone(row["classifier_cost_usd"])

    def test_fold_requests_and_results_are_counted_separately(self):
        baseline, = self.batch("baseline", ["a"])
        record(baseline, True, input_tokens=40)
        job, = self.batch("fold", ["a"])
        fold = {"kind": "fold", "usage": {"cost_usd": 0.02, "input_tokens": 25,
                                         "cache_tokens": 10, "output_tokens": 5}}
        trace(job, 1, turn(0.1), fold, {"kind": "error"})
        trace(job, 2, turn(0.1), fold, fold,
              {"kind": "fold_result", "original_chars": 4000, "compact_chars": 550, "fallback": False},
              {"kind": "fold_result", "original_chars": 125, "compact_chars": 125, "fallback": True},
              turn(0.2))
        (job / "result.json").write_text(json.dumps({"attempt": 2, "passed": True, "agent_s": 2,
                                                     "turns": 2, "fold_calls": 2}))
        row = self.summary("fold")
        self.assertEqual(row["known_attempt_cost_usd"], 0.46)
        self.assertEqual(row["scored_cost_usd"], 0.34)
        self.assertEqual((row["matched_jobs"], row["matched_mean_input_tokens"]), (1, 130))
        self.assertEqual((row["mean_first_input_tokens"], row["mean_cache_tokens"], row["mean_output_tokens"]),
                         (40, 20, 22))
        self.assertEqual((row["fold_calls"], row["fold_input_tokens"], row["fold_cache_tokens"],
                          row["fold_output_tokens"], row["fold_cost_usd"]), (2, 50, 20, 10, 0.04))
        self.assertEqual((row["fold_tools"], row["fold_fallbacks"], row["original_chars"],
                          row["compact_chars"]), (2, 1, 4125, 675))
        self.assertEqual(row["classifier_calls"], 0)

    def test_saved_fold_totals_and_unmetered_in_flight_requests(self):
        job, active = self.batch("abe", ["a", "a"])
        trace(job, 1, turn(0.1), dict(turn(0.02), kind="fold"))
        record(job, True, turns=1, fold_calls=1, fold_tools=1, fold_fallbacks=0, original_chars=100,
               compact_chars=40, fold_input_tokens=40, fold_cache_tokens=0, fold_output_tokens=6,
               fold_cost_usd=0.02, cost_usd=0.12, input_tokens=80)
        trace(active, 1, turn(0.03), dict(turn(0.04), kind="fold"), {"kind": "fold", "usage": None})
        row = self.summary("abe")
        self.assertEqual((row["scored_cost_usd"], row["known_attempt_cost_usd"]), (0.12, 0.19))
        self.assertEqual((row["fold_calls"], row["fold_cost_usd"], row["mean_input_tokens"]), (1, 0.02, 80))
        self.assertEqual((row["incomplete_attempt_costs"], row["open_attempts"]), (1, 1))
        self.assertEqual((row["fold_tools"], row["original_chars"], row["compact_chars"]), (1, 100, 40))

    def test_ui_uses_actual_matrix_dimensions(self):
        for variant in (*compare.BATCHES, *compare.POLICY_BATCHES, *compare.FOLD_BATCHES):
            self.batch(variant, ["a"])
        rows = compare.collect(self.root)
        self.assertEqual(len([r for r in rows if r["model"] == "all"]), 10)
        with redirect_stdout(io.StringIO()):
            compare.export(self.root, rows, 0)
        html = (self.root / "comparison.html").read_text()
        data, _ = json.JSONDecoder().raw_decode(html.split("const data = ", 1)[1])
        self.assertEqual(data["scope"], "OpenRouter · 1 task · 1 repeat")
        report = (self.root / "comparison.md").read_text()
        self.assertIn("1 task · 1 repeat", report)
        self.assertIn("Tool output folding", report)
        with (self.root / "comparison.csv").open() as stream:
            self.assertIn("fold_cost_usd", csv.DictReader(stream).fieldnames)
        legacy = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = legacy
        self.batch("baseline", ["a"] * 3)
        self.assertIn("1 task · 3 repeats", compare.markdown(compare.collect(legacy)))

    def test_cached_traces_refresh_when_appended(self):
        finished, active = self.batch("fold", ["a", "a"])
        trace(finished, 1, turn(0.01))
        record(finished, True, cost_usd=0.01)
        path = trace(active, 1, turn(0.02))
        compare._trace.cache_clear()
        self.assertEqual(self.summary("fold")["known_attempt_cost_usd"], 0.03)
        self.assertEqual(self.summary("fold")["known_attempt_cost_usd"], 0.03)
        self.assertEqual(compare._trace.cache_info().hits, 2)
        with path.open("a") as out:
            out.write(json.dumps(dict(turn(0.03), kind="fold")) + "\n")
        self.assertEqual(self.summary("fold")["known_attempt_cost_usd"], 0.06)
        self.assertEqual(compare._trace.cache_info().misses, 3)
