"""Policy-only controls use synthetic errors, plus a real isolated postcondition check."""
import hashlib
import tempfile
import time
import unittest
from unittest.mock import Mock

from bench import discovery, policy, runner, skills
from bench.sandbox import Sandbox


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.sandbox = Mock(sources={"tzdata.tar.gz": {"sha256": "a" * 64}})
        self.box = skills.Toolbox(self.sandbox, runner.tasks()["timezones"],
                                  time.monotonic() + 30, self.events.append)

    def test_entire_catalog_has_a_policy(self):
        for name, spec in self.box.specs.items():
            decision = policy.classify(name, spec["example"], self.box)
            expected = (1 if spec["kind"] in {"api", "search"} else
                        2 if spec["kind"] == "online" and spec["task"] == "timezones" else 3)
            self.assertEqual(decision.kind, expected, name)
        wrapped = discovery.Discovery(self.box)
        self.assertEqual(policy.classify("get_tool_info", {"name": "npm_release"}, wrapped).kind, 1)
        self.assertEqual(policy.classify("unknown", {}, wrapped).kind, 3)

    def test_bash_reads_and_explicit_single_effects_only(self):
        for kind, commands in {
            1: ["pwd", "ls -la", "cat tz_catalog.py", "head -20 f", "fetch --list"],
            2: ["cat > a <<'END'\nx\nEND", "cat <<'EOF' > a\nx\nEOF\n", "mkdir -p a/b", "rm -f tmp",
                "echo 'x' > a", "printf '%s\\n' 'hi' > hello", "fetch tzdata.tar.gz > tmp"],
            3: ["echo 'x' >> a", "rm -rf src", "python3 -m unittest", "cat $(echo foo > bar)",
                "cat file; rm x", "cat > a <<'END'\nx\nEND\nrm anything\nEND",
                "fetch unknown > tmp", "mkdir ../bad", "cat > a <<END\n$HOME\nEND",
                "echo 'x' > a && touch b", "echo 'a' > ../a", "cat <(touch bad)", "file -C"],
        }.items():
            for command in commands:
                with self.subTest(command=command):
                    self.assertEqual(policy.classify("bash", {"command": command}, self.box).kind, kind)

    def test_read_retry_only_exposes_success_or_compact_final_error(self):
        call = Mock(side_effect=["Error: private attempt", "success"])
        self.assertEqual(policy.apply(policy.Decision(1), "npm_release", {}, call, self.box), "success")
        self.assertEqual(call.call_count, 2)
        self.assertEqual([x["kind"] for x in self.events], ["policy", "retry"])
        call = Mock(return_value="Exit code: 2\n" + ("x\n" * 500) + "missing file")
        reply = policy.apply(policy.Decision(1), "bash", {"command": "ls"}, call, self.box,
                             first="Exit code: 1\nprivate attempt")
        self.assertLessEqual(len(reply), 320)
        self.assertNotIn("private", reply)
        self.assertNotIn("\n", reply)
        self.assertTrue(reply.endswith("missing file"))
        call.assert_called_once_with()

    def test_confirmed_effect_after_error_is_not_replayed(self):
        args = {"command": "echo 'data' > out"}
        call = Mock(return_value="Error: timed out")
        self.sandbox.execute.return_value = (0, "internal output", "")
        result = policy.apply(policy.classify("bash", args, self.box), "bash", args, call, self.box)
        self.assertIn("Verified", result)
        self.assertNotIn("internal", result)
        self.assertNotIn("timed out", result)
        call.assert_called_once_with()
        self.sandbox.execute.assert_called_once()
        self.assertIs(self.sandbox.execute.call_args.kwargs["readonly"], True)

    def test_recheck_only_after_verified_mismatch(self):
        args = {"command": "mkdir -p results"}
        decision = policy.classify("bash", args, self.box)
        self.sandbox.execute.side_effect = [(1, "hidden", ""), (0, "hidden", "")]
        call = Mock(side_effect=["Exit code: 0\nunverified", "Exit code: 0\ncomplete"])
        reply = policy.apply(decision, "bash", args, call, self.box)
        self.assertEqual(reply, "Exit code: 0\ncomplete")
        self.assertEqual(call.call_count, 2)
        self.assertEqual([e["kind"] for e in self.events], ["policy", "check", "retry", "check"])
        self.assertEqual([e["ok"] for e in self.events if e["kind"] == "check"], [False, True])

    def test_missing_inspector_input_retries_but_verified_download_does_not(self):
        args = {"query": "Sydney", "limit": 1}
        decision = policy.classify("zone_source", args, self.box)
        self.sandbox.execute.side_effect = [(1, "", ""), (0, "", ""), (0, "", "")]
        call = Mock(side_effect=["Error: download", '{"matches": 4}', "Error: parsing"])
        self.assertEqual(policy.apply(decision, "zone_source", args, call, self.box), '{"matches": 4}')
        self.assertEqual(policy.apply(decision, "zone_source", args, call, self.box), "Error: parsing")
        self.assertIn("a" * 64, self.sandbox.execute.call_args.args[0])
        self.assertEqual(call.call_count, 3)

    def test_failed_checker_and_unverifiable_mutation_are_never_replayed(self):
        for command in ("rm -f file", "echo x >> file"):
            with self.subTest(command=command):
                args = {"command": command}
                call = Mock(return_value="Exit code: 1\n" + "Error" * 500)
                self.sandbox.execute.return_value = (1, "hidden", "verifier failure")
                reply = policy.apply(policy.classify("bash", args, self.box), "bash", args, call, self.box)
                self.assertLessEqual(len(reply), 320)
                self.assertNotIn("hidden", reply)
                call.assert_called_once()
        self.sandbox.execute.assert_called_once()

    def test_model_classification_cannot_authorize_unrestricted_mutation_replay(self):
        call = Mock()
        original = "Exit code: 2\ncommand failed"
        for command in ("echo 'x' > a", "mkdir new", "rm -f a", "echo 11 >> a", "invalid\0command"):
            reply = policy.apply(policy.Decision(1), "bash", {"command": command}, call, self.box,
                                 first=original)
            self.assertEqual(reply, "Exit code: 2 command failed")
        self.sandbox.bash.assert_not_called()
        call.assert_not_called()

    def test_general_read_with_pipeline_can_only_replay_in_readonly_sandbox(self):
        command = "python3 -c 'print(123)' | grep 123"
        self.sandbox.bash.side_effect = ["Exit code: 0\n123", "Exit code: 1\ndenied"]
        call = Mock()
        for result in ("Exit code: 0\n123", "Error: first"):
            reply = policy.apply(policy.Decision(1), "bash", {"command": command}, call, self.box,
                                 first="Error: first")
            self.assertEqual(reply, result)
            self.sandbox.bash.assert_called_with(command, self.box.deadline, readonly=True)
        self.assertEqual(len([e for e in self.events if e["kind"] == "retry" and e["readonly"]]), 2)
        call.assert_not_called()

    def test_classifier_cannot_supply_an_executable_or_traversal(self):
        for check in ({"op": "bash", "command": "true"}, {"op": "absent", "path": "../test"},
                      {"op": "equals", "path": "/tmp", "text": ""}, {"op": "write", "path": "a/../file"},
                      {"op": "write", "path": "a", "command": "foo"}, {"op": "sources", "path": "a"}):
            with self.subTest(check=check), self.assertRaises(ValueError):
                policy.parse_decision({"kind": 2, "check": check})

    def test_arbitrary_program_can_be_checked_but_never_reexecuted(self):
        check = {"op": "equals", "path": "file", "text": "hello"}
        decision = policy.parse_decision({"kind": 2, "check": check})
        self.sandbox.execute.return_value = (1, "hidden", "")
        call = Mock()
        result = policy.apply(decision, "bash", {"command": "python modify.py"}, call, self.box,
                              first="Exit code: 0\nsuccess")
        self.assertIn("postcondition failed", result)
        self.assertNotIn("hidden", result)
        self.assertIn(hashlib.sha256(b"hello").hexdigest(), self.sandbox.execute.call_args.args[0])
        call.assert_not_called()

    def test_deadline_before_retry(self):
        self.box.deadline = 0
        call = Mock()
        with self.assertRaises(TimeoutError):
            policy.apply(policy.Decision(1), "bash", {"command": "cat file"}, call, self.box, first="Error")
        call.assert_not_called()

    def test_real_postcondition_checks_exact_file_and_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as work:
            self.box.sandbox = sb = Sandbox(work, runner.tasks()["rollout"])
            for command in ("cat > test.txt <<'END'\nhello\nEND", "printf '%s' 'data' > test.txt",
                            "mkdir -p folder", "rm -f test.txt"):
                args = {"command": command}
                result = policy.apply(policy.classify("bash", args, self.box), "bash", args,
                                      lambda: sb.bash(command, self.box.deadline), self.box)
                self.assertTrue(result.startswith("Exit code: 0"), result)
                self.assertTrue(self.events[-1]["ok"])
            self.assertFalse(any(e["kind"] == "retry" for e in self.events))
            sb.bash("ln -s . alias", self.box.deadline)
            args = {"command": "echo 'test' > alias/file"}
            call = Mock()
            reply = policy.apply(policy.classify("bash", args, self.box), "bash", args,
                                 call, self.box, first="Error: ambiguous")
            self.assertIn("could not verify", reply)
            call.assert_not_called()

    def test_real_complex_bash_read_retry_cannot_modify_workspace(self):
        with tempfile.TemporaryDirectory() as work:
            self.box.sandbox = sb = Sandbox(work, runner.tasks()["rollout"])
            call = Mock()
            commands = {
                "python -c 'print(123)' | grep 123": "Exit code: 0\n123\n",
                """python -c 'open("unexpected", "w").write("bad")'""": "Error: first",
            }
            for command, expected in commands.items():
                reply = policy.apply(policy.Decision(1), "bash", {"command": command}, call, self.box,
                                     first="Error: first")
                self.assertEqual(reply, expected)
            self.assertFalse((sb.work / "unexpected").exists())
            call.assert_not_called()
