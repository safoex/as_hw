"""Exercise fold usage and result accounting without external calls or model traffic."""
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bench import report, runner


def metrics(n):
    return {"input_tokens": 10*n, "cache_tokens": 3*n, "output_tokens": 2*n,
            "reasoning_tokens": n, "cost_usd": n/1024}


class FoldAccountingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.task = runner.tasks()["telemetry"]
        self.job = {"agent": "fixture", "id": "test", "model": "model", "model_id": "provider/model",
                    "suite": "offline", "task": self.task.name, "repeat": 1}
        self.plan = {"toolset": "skills", "jobs": [self.job], "max_turns": 2, "timeout": 60}
        self.dest = self.root / self.job["id"]
        runner.write_json(self.root / "plan.json", self.plan)

    def trial(self, events):
        def stub(*, record, toolbox, **kwargs):
            record({"turn": 1, "usage": metrics(1), "tool_calls": [{"function": {"name": "bash"}}]})
            for event in events:
                toolbox.log(event)
            record({"turn": 2, "usage": metrics(2), "tool_calls": []})
            return "finished"

        with patch("bench.runner.Sandbox") as sandbox:
            sandbox.return_value.fetched = set()
            sandbox.return_value.grade.return_value = {"passed": True, "counts": {"tests": 1}}
            result = runner.trial(self.job, self.task, stub, "fake-key", self.plan, self.dest)
        self.assertEqual(result["status"], "finished", result.get("error"))
        self.assertEqual(json.loads((self.dest / "result.json").read_text()), result)
        return result

    def test_requests_and_operations_are_independent_and_reported_once(self):
        events = [{"kind": "classifier", "usage": metrics(4)},
                  {"kind": "fold", "usage": metrics(8)},
                  {"kind": "fold", "usage": metrics(16)},
                  {"kind": "fold_result", "original_chars": 6500, "compact_chars": 800, "fallback": False},
                  {"kind": "fold", "usage": metrics(32)},
                  {"kind": "fold_result", "original_chars": 2300, "compact_chars": 2300, "fallback": True}]
        row = self.trial(events)
        self.assertEqual(row["turns"], 2)
        self.assertEqual(row["tool_calls"], 1)
        self.assertEqual(row["first_input_tokens"], 10)
        fields = {"fold_calls": 3, "fold_tools": 2, "fold_fallbacks": 1,
                  "original_chars": 8800, "compact_chars": 3100, "classifier_calls": 1,
                  "uncached_input_tokens": 7*63, **metrics(63),
                  **{"classifier_" + k: v for k, v in metrics(4).items()},
                  **{"fold_" + k: v for k, v in metrics(56).items()}}
        trace = [json.loads(line) for line in (self.dest / "trace-1.jsonl").read_text().splitlines()]
        self.assertEqual([e["kind"] for e in trace[2:-2]], [e["kind"] for e in events])
        with redirect_stdout(io.StringIO()):
            summary = report.report(self.root)
        with (self.root / "runs.csv").open() as stream:
            csv_row = next(csv.DictReader(stream))
        for key, expected in fields.items():
            with self.subTest(key=key):
                self.assertEqual(row[key], expected)
                self.assertEqual(csv_row[key], str(expected))
                self.assertEqual(summary["by_model"]["model"][key], expected)
                self.assertEqual(summary["by_model_task"]["model/telemetry"][key], expected)

    def test_failed_side_call_keeps_unknown_usage_but_counts_fallback(self):
        row = self.trial([{"kind": "fold", "usage": metrics(1)},
                          {"kind": "fold", "usage": None},
                          {"kind": "fold_result", "original_chars": 120, "compact_chars": 100, "fallback": True}])
        self.assertEqual(row["fold_calls"], 2)
        self.assertEqual(row["fold_tools"], 1)
        self.assertEqual(row["fold_fallbacks"], 1)
        for key in runner.METRICS:
            self.assertIsNone(row["fold_" + key])
            self.assertIsNone(row[key])
        self.assertIsNone(row["uncached_input_tokens"])

    def test_no_side_calls_have_zero_usage(self):
        row = self.trial([])
        for key, value in metrics(3).items():
            self.assertEqual(row[key], value)
            self.assertEqual(row["fold_" + key], 0)
        for key in ("fold_calls", "fold_tools", "fold_fallbacks", "original_chars", "compact_chars"):
            self.assertEqual(row[key], 0)
