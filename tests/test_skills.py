"""Catalog and function routing through the same loop that runs paid trials."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from bench import base, runner, skills
from bench.__main__ import parse_args


def completion(*calls):
    tool_calls = [{"id": str(i), "type": "function",
                   "function": {"name": k, "arguments": json.dumps(v)}}
                  for i, (k, v) in enumerate(calls)]
    return {"choices": [{"message": {"role": "assistant", "content": "ok", "tool_calls": tool_calls}}],
            "usage": {"prompt_tokens": 6200, "completion_tokens": 20}}


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tasks = runner.tasks()
        self.events = []
        self.sandbox = Mock()

    def box(self, task="palette"):
        return skills.Toolbox(self.sandbox, self.tasks[task], time.monotonic() + 30, self.events.append)

    def test_complete_catalog(self):
        guide, specs = skills.load()
        self.assertGreater(len(guide), 12000)
        self.assertEqual(Counter(s["kind"] for s in specs.values()),
                         {"api": 20, "search": 1, "online": 5, "offline": 5})
        self.assertEqual(set(self.tasks), {s["task"] for s in specs.values() if "task" in s})
        for name, spec in specs.items():
            skills._validate(spec, spec["example"])
            args = skills.schema(name, spec)["function"]["parameters"]
            self.assertEqual(set(args["required"]), set(spec["example"]))
            if "task" in spec:
                task = self.tasks[spec["task"]]
                self.assertIn(name, runner.prompt_for(task, self.box(task.name)))
                self.assertNotIn(name, runner.prompt_for(task))

    def test_network_and_invocation_instructions_are_preserved(self):
        for task in self.tasks.values():
            prompt = runner.prompt_for(task, self.box(task.name))
            self.assertIn("Direct networking is disabled", prompt)
            self.assertIn("tool interface with JSON arguments", prompt)
            self.assertIn("not shell commands or Python imports", prompt)
            if task.parent.name == "online":
                self.assertIn("First call the native tool", prompt)
                self.assertIn("fetch --ensure NAME", prompt)
                self.assertIn("curl, wget and urllib", prompt)
            else:
                self.assertIn("No internet access", prompt)
                self.assertNotIn("fetch --ensure", prompt)

    def test_invalid_templates_fail_early(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "SKILLS.md"
            path.write_text(skills.CATALOG.read_text().replace("registry.npmjs.org", "{package}"))
            with self.assertRaisesRegex(ValueError, "Invalid URL template"):
                skills.load(path)

    def test_offline_cannot_reach_network_even_with_forged_calls(self):
        with patch("bench.skills.lookup") as http, patch("bench.exa.search") as exa:
            box = self.box("profiles")
            self.assertEqual(len(box.schemas), 5)
            for name in ("npm_release", "exa_search", "zone_source", "unknown_tool"):
                self.assertIn("disabled", box.call(name, {}))
            http.assert_not_called()
            exa.assert_not_called()
            self.sandbox.inspect_task.assert_not_called()

    @patch("bench.skills.HTTPSConnection")
    def test_fixed_authority_no_auth_and_escaped_query(self, conn):
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"name":"color-name","dist":{"tarball":"example"},"extra":"x"}'
        box = self.box()
        out = box.call("npm_release", {"package": "//host/abc?x=3", "version": "1.1.4"})
        self.assertEqual(json.loads(out), {"name": "color-name", "dist.tarball": "example"})
        self.assertEqual(conn.call_args.args[0], "registry.npmjs.org")
        request = conn.return_value.request.call_args
        self.assertEqual(request.args, ("GET", "/%2F%2Fhost%2Fabc%3Fx%3D3/1.1.4"))
        self.assertNotIn("Authorization", request.kwargs["headers"])
        self.assertTrue(self.events[-1]["ok"])

    @patch("bench.skills.HTTPSConnection")
    def test_invalid_requests_and_unavailable_service(self, conn):
        box = self.box()
        for args in ({"id": True}, {"id": 3, "url": "http://example.org"}, {"id": "1"}):
            self.assertTrue(box.call("sample_post", args).startswith("Error"))
        conn.assert_not_called()
        conn.return_value.getresponse.return_value.status = 429
        self.assertIn("429", box.call("sample_post", {"id": 1}))
        self.assertFalse(self.events[-1]["ok"])

    @patch("bench.base.post_chat")
    @patch("bench.skills.lookup", side_effect=OSError("service down"))
    def test_multi_call_with_fallback(self, lookup, chat):
        box = self.box()
        self.sandbox.inspect_task.return_value = {"matches": 2}
        chat.side_effect = [
            completion(("color_lookup", {"hex": "C6397D"}),
                       ("palette_source", {"query": "blue", "limit": 1}),
                       ("bash", {"command": "ls"})), completion(),
        ]
        shell = Mock(return_value="local files")
        status = base.run(prompt="check", model="fixture", api_key="fixture", base_url="mock",
                          run_bash=shell, record=lambda event: None,
                          max_turns=3, deadline=time.monotonic()+10, toolbox=box)
        self.assertEqual(status, "finished")
        payload = chat.call_args.kwargs["payload"]
        self.assertEqual(len(payload["tools"]), 32)
        self.assertEqual(payload["tools"][-1]["function"]["name"], "bash")
        system = payload["messages"][0]["content"]
        self.assertIn(skills.CATALOG.read_text(), system)
        self.assertNotIn("ONE tool", system)
        replies = payload["messages"][-3:]
        self.assertEqual([msg["tool_call_id"] for msg in replies], ["0", "1", "2"])
        self.assertIn("service down", replies[0]["content"])
        self.assertEqual(json.loads(replies[1]["content"]), {"matches": 2})
        shell.assert_called_once_with("ls")

    def test_skill_and_bash_plans_are_distinct(self):
        full, bare = [runner.make_plan(parse_args(flags), self.tasks) for flags in
                      (["plan"], ["plan", "--bash-only"])]
        self.assertEqual(full["jobs"], bare["jobs"])
        self.assertNotEqual(full["fingerprint"], bare["fingerprint"])
        self.assertEqual((full["toolset"], bare["toolset"]), ("skills", "bash"))

    def test_real_sandbox_probe_and_metrics(self):
        task = self.tasks["profiles"]
        plan = runner.make_plan(parse_args(["plan"]), {task.name: task})
        with tempfile.TemporaryDirectory() as root, patch("bench.base.post_chat") as chat:
            chat.side_effect = [completion(("probe_profiles", {"text": "", "name": "demo"}),
                                           ("exa_search", {"query": "offline"})), completion()]
            result = runner.trial(plan["jobs"][0], task, base.run, "dummy", plan, Path(root))
            self.assertEqual(result["status"], "finished", result.get("error"))
            self.assertFalse(result["passed"])
            self.assertEqual(result["tool_counts"], {"probe_profiles": 1, "exa_search": 1})
            self.assertEqual(result["tool_errors"], 1)
            self.assertEqual(result["first_input_tokens"], 6200)
            self.assertEqual(result["input_tokens"], 12400)
            self.assertEqual(result["commands"], 0)
            self.assertIn("missing", chat.call_args.kwargs["payload"]["messages"][-2]["content"])
