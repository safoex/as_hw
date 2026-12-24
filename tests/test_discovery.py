from unittest import TestCase
from unittest.mock import patch
import json
import time

from bench import discovery, runner, skills


class DiscoveryTests(TestCase):
    def setUp(self):
        self.events = []
        self.original = skills.Toolbox(None, runner.tasks()["palette"], time.monotonic()+15, self.events.append)
        self.index = discovery.Discovery(self.original)

    def test_exact_spans_including_first_and_last(self):
        expected = skills.CATALOG.read_text().splitlines(keepends=True)
        self.assertEqual(len(self.index.spans), 31)
        for name, (first, last) in self.index.spans.items():
            entry = self.index.call("get_tool_info", {"name": name})
            self.assertEqual(entry, "".join(expected[first-1:last]))
            self.assertTrue(entry.startswith("### " + name + "\n"))
            self.assertTrue(entry.rstrip().endswith("```"))
            self.assertEqual(entry, self.index.call("get_tool_info", dict(first_line=first, last_line=last)))
        self.assertTrue(all(x["ok"] for x in self.events))

    def test_offline_guard_and_invalid_spans(self):
        offline = discovery.Discovery(skills.Toolbox(
            None, runner.tasks()["rollout"], time.monotonic() + 15, self.events.append))
        first, last = self.index.spans["npm_release"]
        for args in ({"name": "npm_release"}, dict(first_line=first, last_line=last),
                     dict(first_line=1, last_line=10000), {"name": "missing"}, {}, [],
                     {"name": "probe_rollout", "first_line": first, "last_line": last}):
            self.assertTrue(offline.call("get_tool_info", args).startswith("Error"))
        self.assertEqual(len(offline.spans), 5)

    @patch("bench.base.post_chat")
    def test_provider_sees_only_requested_detail(self, chat):
        call = {"id": "a", "function": {"name": "get_tool_info", "arguments": '{"name":"npm_release"}'}}
        chat.side_effect = [{"choices": [{"message": {"role": "assistant", "tool_calls": [call]}}]},
                            {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}]
        discovery.run(toolbox=self.original, model="m", prompt="p", base_url="u", api_key="none",
                      run_bash=None, record=lambda e: None, max_turns=3, deadline=time.monotonic()+10)
        payload = chat.call_args.kwargs["payload"]
        self.assertNotIn("registry.npmjs.org", json.dumps([payload["messages"][0], payload["tools"]]))
        self.assertIn("registry.npmjs.org", payload["messages"][-1]["content"])
        self.assertNotIn("api.cdnjs.com", json.dumps(payload))
        self.assertEqual(len(payload["tools"]), 33)
        self.assertEqual(len(self.original.schemas), 31)
