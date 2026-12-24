"""Loop feedback, actual tool execution and stopping use one shared agent path."""
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from bench import base, compaction


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.payloads, self.events, self.records = [], [], []
        self.bash = Mock(return_value="Exit code: 0\n")
        self.box = SimpleNamespace(guide="fixture", schemas=[], log=self.events.append,
                                   call=Mock(return_value="Error calling lookup: offline"))

    def run_agent(self, steps, history=None, with_box=True):
        def chat(*, payload, **_):
            turn = len(self.payloads) + 1
            self.payloads.append(payload)
            commands = steps[turn - 1] if turn <= len(steps) else []
            if isinstance(commands, str):
                commands = [commands]
            calls = []
            for idx, command in enumerate(commands):
                if isinstance(command, str):
                    fn = {"name": "bash", "arguments": json.dumps({"command": command})}
                else:
                    fn = command
                calls.append({"id": f"{turn}-{idx}", "type": "function", "function": fn})
            msg = {"role": "assistant", "content": f"plan {turn}", "tool_calls": calls}
            return {"choices": [{"message": msg}], "usage": {"prompt_tokens": 15_000}}

        return base.run(prompt="work", model="fixture", api_key="fixture", base_url="test",
                        run_bash=self.bash, record=self.records.append, max_turns=len(steps) + 1,
                        deadline=time.monotonic() + 10, toolbox=self.box if with_box else None,
                        chat=chat, history_factory=history)

    def test_warn_then_suppress_repeated_write_and_stop_if_ignored(self):
        self.assertEqual(self.run_agent(["echo abc >> log"] * 9), "loop")
        self.assertEqual(self.bash.call_count, 3)
        self.assertEqual(len(self.records), 7)
        self.assertEqual([e["action"] for e in self.events], ["warn", "block", "block", "block", "stop"])
        self.assertEqual([e["tool_call_ids"] for e in self.events], [[f"{n}-0"] for n in range(3, 8)])
        self.assertNotIn("Loop detected", self.payloads[2]["messages"][-1]["content"])
        self.assertIn("Loop detected", self.payloads[3]["messages"][-1]["content"])
        self.assertIn("Skipped repeated call", self.payloads[4]["messages"][-1]["content"])
        self.assertEqual(self.records[-1]["usage"]["input_tokens"], 15_000)

    def test_alternating_loop_and_compaction(self):
        self.bash.return_value = "diagnostic" * 450
        self.assertEqual(self.run_agent(["pwd", "ls"] * 6, compaction.History), "loop")
        self.assertEqual(self.bash.call_count, 6)
        self.assertTrue(any(e["kind"] == "compaction" for e in self.events))
        warnings = [e for e in self.events if e.get("action") == "warn"]
        self.assertEqual(warnings[0]["turn"], 6)
        self.assertIn("Loop detected", self.payloads[6]["messages"][-1]["content"])

    def test_json_spacing_key_order_and_changing_ids_are_irrelevant(self):
        commands = [[{"name": "lookup", "arguments": args}] for args in
                    ['{"x":1,"y":2}', '{ "y":2, "x":1 }', '{"y":2, "x":1}', '{"x":1,"y":2}']]
        self.assertEqual(self.run_agent(commands), "finished")
        self.assertEqual(self.box.call.call_count, 3)
        self.assertEqual(self.events[-1]["tool_call_ids"], ["4-0"])
        self.assertEqual(self.bash.call_count, 0)

    def test_edit_test_cycles_and_new_results_are_progress(self):
        steps = [cmd for i in range(6) for cmd in (f"echo {i} > state", "run_tests")]
        self.bash.side_effect = ["ok", "same failure"] * 6 + [str(i) for i in range(8)]
        self.assertEqual(self.run_agent(steps + ["run_tests"] * 8), "finished")
        self.assertEqual(self.bash.call_count, 20)
        self.assertEqual(self.events, [])

    def test_new_action_reenables_later_calls_in_same_batch(self):
        self.assertEqual(self.run_agent(["test"] * 3 + [["test", "edit", "test"], "test"]), "finished")
        self.assertEqual([c.args[0] for c in self.bash.call_args_list],
                         ["test", "test", "test", "edit", "test", "test"])
        self.assertEqual(self.events[-1]["tool_call_ids"], ["4-0"])
        replies = self.payloads[4]["messages"][-3:]
        self.assertEqual([r["tool_call_id"] for r in replies], ["4-0", "4-1", "4-2"])
        self.assertIn("Skipped repeated call", replies[0]["content"])
        self.assertEqual(replies[2]["content"], self.bash.return_value)

    def test_bash_only_can_recover_after_warning(self):
        self.assertEqual(self.run_agent(["pwd"] * 3 + ["ls", "pwd"], with_box=False), "finished")
        self.assertEqual(self.bash.call_count, 5)
        self.assertIn("Loop detected", self.payloads[3]["messages"][-1]["content"])
        self.assertEqual(self.payloads[0]["messages"][:2], self.payloads[-1]["messages"][:2])
