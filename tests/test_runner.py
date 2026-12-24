"""Matrix, grading and accounting checks. No external API or paid calls."""
from collections import Counter
import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bench import base, runner
from bench.__main__ import main, parse_args
from bench.report import aggregate, report
from bench.sandbox import Sandbox


class PlanTests(unittest.TestCase):
    def test_matrix(self):
        args = parse_args(["plan"])
        tasks = runner.tasks()
        plan = runner.make_plan(args, tasks)
        self.assertEqual(plan, runner.make_plan(args, tasks))
        rows = plan["jobs"]
        self.assertEqual(len(set(row["id"] for row in rows)), 90)
        self.assertEqual(Counter(row["suite"] for row in rows), {"online": 45, "offline": 45})
        self.assertEqual(Counter(row["model"] for row in rows),
                         {"deepseek-1214": 30, "qwen3.8-27b": 30, "qwen3.5-9b": 30})
        counts = Counter((row["model_id"], row["task"]) for row in rows)
        self.assertEqual(len(counts), 30)
        self.assertEqual(set(counts.values()), {3})
        self.assertEqual(Counter(row["repeat"] for row in rows), {1: 30, 2: 30, 3: 30})

    def test_missing_usage_and_error(self):
        rows = [{"passed": True, "agent_s": 1, "wall_s": 1.5, "input_tokens": 70, "cache_tokens": 6},
                {"passed": False, "agent_s": 3, "wall_s": 3.5, "input_tokens": 80, "cache_tokens": 0},
                {"passed": None, "wall_s": 2, "input_tokens": 10}]
        stats = aggregate(rows)
        self.assertEqual(stats["success_rate"], 0.5)
        self.assertEqual(stats["mean_agent_s"], 2)
        self.assertEqual(stats["wall_s"], 7)
        self.assertEqual(stats["input_tokens"], 160)
        self.assertIsNone(stats["cache_tokens"])
        self.assertEqual(stats["errors"], 1)

    def test_strict_check_stops_before_batch(self):
        simulated_outage = {"qwen/qwen3.5-9b": "simulated unavailable model"}
        with patch("bench.__main__.Sandbox") as sb, patch("bench.openrouter.read_key", return_value="key"), \
                patch("bench.openrouter.check_models", return_value=simulated_outage), \
                patch("bench.runner.run_batch") as batch, contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()):
            sb.return_value.execute.return_value = (0, "", "")
            with self.assertRaisesRegex(RuntimeError, "No completions"):
                main(["run", "--batch", "fixture"])
            batch.assert_not_called()


class SandboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.tasks = runner.tasks(names=["telemetry"])
        self.task = self.tasks["telemetry"]

    def test_isolation_and_tool_timeout(self):
        sandbox = Sandbox(self.path, self.task)
        secret = self.path / "private"
        secret.write_text("hidden")
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-key"}):
            code, out, err = sandbox.execute(
                'test -z "$OPENROUTER_API_KEY" && test ! -r ../tests/grade.py && '
                'test ! -r ../private && echo accessible > local && cat local', 10)
        self.assertEqual((code, out), (0, "accessible\n"), err)
        self.assertEqual(sandbox.execute("sleep 5", 0.1)[0], 124)

    def test_agent_to_grader_and_resume(self):
        args = parse_args(["plan", "--tasks", "telemetry", "--repeats", "1",
                           "--models", "deepseek-1214", "qwen3.5-9b"])
        plan = runner.make_plan(args, self.tasks)
        code = (self.task / "reference" / "telemetry.py").read_text()
        command = f"cat > telemetry.py <<'END'\n{code}\nEND"

        def fake_chat(*, payload, **kwargs):
            msg = {"role": "assistant", "content": "done"}
            if len(payload["messages"]) == 2:
                msg["tool_calls"] = [{"id": "bash1", "type": "function",
                                      "function": {"name": "bash", "arguments": json.dumps({"command": command})}}]
            return {"choices": [{"message": msg}], "usage": {"prompt_tokens": 80,
                    "prompt_tokens_details": {"cached_tokens": 5}, "completion_tokens": 30}}

        def batch(skip=()):
            runner.run_batch(self.path, plan, self.tasks, base.run, "fake-key", 2, False, skip)
            return report(self.path)

        with patch("bench.base.post_chat", side_effect=fake_chat) as chat, contextlib.redirect_stdout(io.StringIO()):
            first = batch(["qwen/qwen3.5-9b"])
            self.assertEqual(first["recorded"], 1)
            self.assertEqual(batch()["recorded"], 2)
            self.assertEqual(batch()["recorded"], 2)
            self.assertEqual(chat.call_count, 4)
            plan["max_turns"] = 2
            with self.assertRaisesRegex(ValueError, "configuration"):
                batch()
        with (self.path / "runs.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["passed"], "True")
            self.assertEqual([row[k] for k in ("input_tokens", "cache_tokens", "output_tokens")],
                             ["160", "10", "60"])
            self.assertEqual(row["uncached_input_tokens"], "150")
            self.assertGreater(float(row["agent_s"]), 0)
            self.assertNotIn("fake-key", (self.path / row["id"] / "trace-1.jsonl").read_text())

    def test_error_retry_and_redaction(self):
        args = parse_args(["plan", "--models", "deepseek-1214", "--repeats", "1"])
        plan = runner.make_plan(args, self.tasks)
        with patch("bench.base.post_chat", side_effect=RuntimeError("test-key failed")) as chat, \
                contextlib.redirect_stdout(io.StringIO()):
            for retry in (False, False, True):
                runner.run_batch(self.path, plan, self.tasks, base.run, "test-key", 1, retry)
            self.assertEqual(chat.call_count, 2)
            self.assertEqual(report(self.path)["by_model"]["deepseek-1214"]["errors"], 1)
        folder = self.path / plan["jobs"][0]["id"]
        self.assertTrue((folder / "trace-2.jsonl").exists())
        self.assertNotIn("test-key", (folder / "result.json").read_text())
