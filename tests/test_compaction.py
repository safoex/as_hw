from copy import deepcopy
import json
import time
from unittest import TestCase
from unittest.mock import patch

from bench import base, combined, compaction, runner, skills


def step(n, size=6_000):
    calls = [{"id": f"{n}-{i}", "function": {"name": "bash", "arguments": '{"command":"ls -la"}'}}
             for i in range(2)]
    return [{"role": "assistant", "content": f"plan {n}", "tool_calls": calls,
             "reasoning_details": [{"id": str(n)}]}] + [
        {"role": "tool", "tool_call_id": c["id"], "content": "data " + "x" * size + " test failed"}
        for c in calls
    ]


class HistoryTests(TestCase):
    def setUp(self):
        self.events = []
        self.history = compaction.History("system", "prompt", base.TOOLS, self.events.append)

    def test_keep_three_whole_turns(self):
        steps = [step(i) for i in range(4)]
        original = deepcopy(steps)
        for exchange in steps[:3]:
            self.history.append(exchange, 50_000)
        self.assertEqual(self.events, [])
        self.history.append(steps[3], 18_000)
        prompt = self.history.messages()
        self.assertEqual(prompt[:2], [{"role": "system", "content": "system"},
                                     {"role": "user", "content": "prompt"}])
        self.assertEqual(prompt[3:], sum(original[1:], []))
        self.assertEqual(original, steps)
        self.assertIn("plan 0", prompt[2]["content"])
        self.assertIn("test failed", prompt[2]["content"])
        self.assertNotIn("reasoning_details", prompt[2]["content"])
        self.assertGreater(self.events[0]["estimated_saved"], 2000)

    def test_noop_under_threshold_or_insufficient_saving(self):
        for i in range(8):
            self.history.append(step(i, 0), 4000)
        self.assertEqual(self.events, [])
        other = compaction.History("s", "p", [], self.events.append)
        for i in range(4):
            other.append(step(i, 0), 14000)
        self.assertEqual(self.events, [])

    def test_repeated_summary_is_bounded_and_no_orphan_calls(self):
        for i in range(50):
            s = step(i)
            s[1]["content"] = "☃\\\n" * 2500
            self.history.append(s, None)
        messages = self.history.messages()
        self.assertGreater(len(self.events), 5)
        self.assertEqual(len(messages), 12)
        self.assertEqual(self.history.archived, 47)
        self.assertEqual(messages[2]["content"].count("Condensed steps"), 1)
        self.assertTrue(all(e["estimated_summary"] <= compaction.TARGET for e in self.events))
        self.assertIn("plan 46", messages[2]["content"])
        self.assertEqual([x["tool_call_id"] for x in messages if x["role"] == "tool"],
                         [f"{i}-{j}" for i in range(47, 50) for j in range(2)])

    @patch("bench.compaction.post_chat")
    def test_compaction_only_and_combination(self, chat):
        for agent in (compaction, combined):
            self.events.clear()
            recorded = []
            box = skills.Toolbox(None, runner.tasks()["profiles"], time.monotonic() + 10, self.events.append)
            first = {"role": "assistant", "tool_calls": [
                {"id": "a", "function": {"name": "get_tool_info", "arguments": '{"name":"probe_profiles"}'}}]}
            messages = [first if agent is combined else step(0)[0]] + [step(i)[0] for i in range(1, 6)]
            messages.append({"role": "assistant", "content": "done"})
            chat.side_effect = [{"choices": [{"message": m}], "usage": {"prompt_tokens": 13000}} for m in messages]
            status = agent.run(prompt="task", toolbox=box, run_bash=lambda _: "test" * 2000,
                               record=recorded.append, model="test", api_key="fixture", base_url="test",
                               max_turns=8, deadline=time.monotonic()+10)
            self.assertEqual(status, "finished")
            self.assertEqual(len(recorded), len(messages))
            last = chat.call_args.kwargs["payload"]
            self.assertIn("Condensed steps", last["messages"][2]["content"])
            self.assertEqual(last["messages"][1]["content"], "task")
            self.assertEqual(last["tools"][-1], base.TOOLS[0])
            self.assertEqual(box.guide in last["messages"][0]["content"], agent is compaction)
            self.assertEqual(last["messages"][-3], step(5)[0])
            if agent is combined:
                self.assertEqual(self.events[0]["name"], "get_tool_info")
                self.assertTrue(self.events[0]["ok"])
