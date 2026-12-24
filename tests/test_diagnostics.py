"""Regression tests for the trace-based tool and grading audit."""
import json
import unittest

from bench.diagnostics import inspect_trial


def assistant(command, elapsed=1):
    fn = {"name": "bash", "arguments": json.dumps({"command": command})}
    return {"kind": "assistant", "tool_calls": [{"function": fn}], "elapsed_s": elapsed}


def audit(events, *, exit_code=1, passed=False):
    row = dict(experiment="0", variant="baseline", suite="online", task="emoji", model="lightning-30b",
               status="timeout", passed=passed, trace="trace-1.jsonl")
    grade = dict(kind="grade", passed=False, missing_sources=["emoji-test.txt"], exit_code=exit_code,
                 counts={"tests": 2, "errors": 0, "failures": 3, "skipped": 0} if exit_code == 1 else {},
                 log="test_a (X.test_a) ... ok\ntest_b (X.test_b) ... \n"
                     "  test_b (X.test_b) (a=1) ... FAIL\ntest_b (X.test_b) ... FAIL\n")
    return inspect_trial(row, events + [grade], "emoji_examples", 330)


class DiagnosticTests(unittest.TestCase):
    def test_deadline_and_both_retry_modes(self):
        cmd = "fetch https://example.org/data"
        dispatch = dict(kind="bash", command=cmd)
        result = dict(kind="result", output="Exit code: 1")
        info = audit([assistant(cmd), dispatch, result,
                      dict(kind="retry", name="bash"), dispatch, result,
                      assistant("ls"), dict(kind="bash", command="ls"), result,
                      dict(kind="retry", name="bash", readonly=True), result,
                      assistant("pwd", 335)])
        self.assertTrue(info["dispatch_matches"])
        self.assertTrue(info["fetch_url"])
        self.assertEqual((info["native_calls"], info["dispatched"], info["expired"]), (3, 2, 1))
        self.assertEqual((info["tool_results"], info["retries"]), (4, 2))
        self.assertEqual((info["methods_ok"], info["methods_run"]), (1, 2))

    def test_an_early_missing_command_or_different_arguments_dont_reconcile(self):
        self.assertFalse(audit([assistant("pwd")])["dispatch_matches"])
        changed = [assistant("pwd"), dict(kind="bash", command="ls"), dict(kind="result")]
        self.assertFalse(audit(changed)["dispatch_matches"])

    def test_skipped_loop_calls_are_neither_executions_nor_expired_calls(self):
        cmd = assistant("ls")
        cmd.update(turn=1)
        cmd["tool_calls"][0]["id"] = "call"
        events = [cmd, dict(kind="bash", command="ls"), dict(kind="result"),
                  dict(kind="loop", action="warn", turn=1, tool_call_ids=["call"]),
                  dict(cmd, turn=2), dict(kind="loop", action="block", turn=2, tool_call_ids=["call"]),
                  dict(cmd, turn=3), dict(kind="loop", action="stop", turn=3, tool_call_ids=["call"])]
        info = audit(events)
        self.assertTrue(info["dispatch_matches"])
        self.assertEqual((info["native_calls"], info["dispatched"], info["expired"]), (3, 1, 0))

    def test_bad_arguments_and_unknown_test_count(self):
        bad = assistant("ls")
        bad["tool_calls"][0]["function"]["arguments"] = "["
        info = audit([bad], exit_code=124)
        self.assertEqual(info["invalid_arguments"], 1)
        self.assertFalse(info["dispatch_matches"])
        self.assertIsNone(info["methods_run"])
        self.assertIsNone(info["methods_ok"])

    def test_inspector_can_run_without_satisfying_source_requirement(self):
        args = {"limit": 1, "query": "keycap"}
        call = {"function": {"name": "emoji_examples", "arguments": json.dumps(args)}}
        info = audit([dict(kind="assistant", elapsed_s=1, tool_calls=[call]),
                      dict(kind="tool", name="emoji_examples", args=args, ok=True)])
        self.assertTrue(info["used_inspector"])
        self.assertTrue(info["missing_source"])
        self.assertTrue(info["dispatch_matches"])

    def test_inconsistent_grade(self):
        with self.assertRaisesRegex(ValueError, "Inconsistent grade"):
            audit([], passed=True)
