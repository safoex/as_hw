"""Side passes never execute tools or insert model-written facts into the main history."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import Mock

from bench import base, discovery, fold, runner, skills


def response(text, **extra):
    return {"choices": [{"message": {"content": text, **extra}}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 12, "cost": 0.0001}}


class FoldTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.deadline = time.monotonic() + 40
        self.box = skills.Toolbox(None, runner.tasks()["timezones"], self.deadline, self.events.append)
        self.call = {"id": "request", "type": "function",
                     "function": {"name": "bash", "arguments": '{"command":"cat main.py"}'}}
        self.execute = Mock(return_value="Exit code: 0\n" + "unneeded\n" * 50 + "def useful():\n    return 17\n")
        self.chat = Mock(side_effect=[response("[[52,52]]"), response("[[52,53]]")])

    def run_call(self):
        payload = {"model": "fixture", "tools": [*self.box.schemas, *base.TOOLS], "tool_choice": "auto",
                   "messages": [{"role": "system", "content": "original\n\n" + self.box.guide},
                                {"role": "user", "content": "original user task"},
                                {"role": "user", "content": "unrelated compacted history"}]}
        before = deepcopy(payload)
        result = fold.run_fold_tool_call(call=self.call, toolbox=self.box, execute=self.execute,
                                         payload=payload, chat=self.chat, api_key="fixture-key",
                                         base_url="test", deadline=self.deadline)
        self.assertEqual(payload, before)
        self.execute.assert_called_once_with()
        self.assertEqual([e["kind"] for e in self.events], ["fold"] * self.chat.call_count + ["fold_result"])
        self.assertEqual(self.events[-1]["original_chars"], len(self.execute.return_value))
        self.assertEqual(self.events[-1]["compact_chars"], len(result))
        return result

    def test_selects_exact_code_with_two_short_tool_disabled_requests(self):
        result = self.run_call()
        self.assertTrue(result.startswith("Exit code: 0"))
        self.assertIn("def useful():\n    return 17", result)
        self.assertNotIn("unneeded", result)
        self.assertNotIn("[[", result)
        self.assertFalse(self.events[-1]["fallback"])
        self.assertEqual([e["stage"] for e in self.events[:-1]], ["draft", "verify"])
        for event, request in zip(self.events[:-1], self.chat.call_args_list, strict=True):
            self.assertEqual(event["usage"]["cost_usd"], 0.0001)
            self.assertLessEqual(request.kwargs["deadline"], self.deadline)
            branch = request.kwargs["payload"]
            self.assertEqual(branch["model"], "fixture")
            self.assertEqual(branch["tools"], base.TOOLS)
            self.assertEqual(branch["tool_choice"], "none")
            self.assertLessEqual(branch["max_tokens"], 128)
            messages = branch["messages"]
            self.assertEqual(messages[0], {"role": "system", "content": "original"})
            self.assertEqual(messages[1]["content"], "original user task")
            self.assertEqual(messages[2]["tool_calls"], [self.call])
            self.assertEqual(messages[3]["tool_call_id"], self.call["id"])
            self.assertIn("52|def useful()", messages[3]["content"])
            self.assertNotIn("unrelated compacted history", json.dumps(messages))
        self.assertEqual(len(self.chat.call_args_list[0].kwargs["payload"]["messages"]), 5)
        self.assertEqual(self.chat.call_args.kwargs["payload"]["messages"][-2]["content"], "[[52,52]]")

    def test_discovery_expands_only_called_description_and_splits_json(self):
        description = self.box.specs["zone_source"]["description"]
        self.box = discovery.Discovery(self.box)
        self.call["function"] = {"name": "zone_source", "arguments": "{}"}
        self.execute.return_value = json.dumps({"rows": ["data"] * 500, "x": 1})
        self.chat.side_effect = [response("[[1,3]]"), response("[[1,1]]")]
        result = self.run_call()
        self.assertLess(len(result), len(self.execute.return_value))
        self.assertFalse(self.events[-1]["fallback"])
        branch = self.chat.call_args.kwargs["payload"]
        self.assertEqual(len(branch["tools"]), 1)
        self.assertEqual(branch["tools"][0]["function"]["description"], description)
        self.assertEqual(branch["messages"][0]["content"], "original")
        self.assertIn("2|", branch["messages"][3]["content"])

    def test_short_output_passes_through_without_inference(self):
        self.execute.return_value = "Exit code: 0\nok"
        self.assertEqual(self.run_call(), self.execute.return_value)
        self.chat.assert_not_called()
        self.assertTrue(self.events[-1]["passthrough"])

    def test_verifier_cannot_drop_errors_or_change_status(self):
        self.execute.return_value = "Exit code: 1\n" + "file.py\n" * 60 + "STDERR:\nKeyError: unknown\n"
        self.chat.side_effect = [response("[[2,2]]")] * 2
        result = self.run_call()
        self.assertTrue(result.startswith("Exit code: 1"))
        self.assertIn("STDERR:\nKeyError: unknown", result)

    def test_invalid_selection_falls_back_to_real_data(self):
        self.chat.side_effect = [response("[[1,4]]"), response("fabricated output")]
        result = self.run_call()
        self.assertTrue(self.events[-1]["fallback"])
        self.assertNotIn("fabricated", result)
        self.assertIn("return 17", result)
        self.assertLess(len(result), len(self.execute.return_value))
        self.assertEqual(self.events[1]["usage"]["output_tokens"], 12)

    def test_side_tool_call_rejected_without_execution(self):
        self.chat.side_effect = [response("call another tool", tool_calls=[self.call])]
        self.run_call()
        self.assertEqual(self.chat.call_count, 1)
        self.assertTrue(self.events[-1]["fallback"])

    def test_provider_failure_never_exposes_secrets(self):
        self.chat.side_effect = RuntimeError("fixture-key")
        result = self.run_call()
        self.assertEqual(self.chat.call_count, 1)
        self.assertTrue(self.events[-1]["fallback"])
        self.assertIsNone(self.events[0]["usage"])
        self.assertNotIn("fixture-key", result + json.dumps(self.events))

    def test_expired_budget_prevents_inference(self):
        self.deadline = 0
        self.assertIn("return 17", self.run_call())
        self.chat.assert_not_called()
        self.assertTrue(self.events[-1]["fallback"])

    def test_binary_noise_omitted_but_error_survives(self):
        self.execute.return_value = "Exit code: 1\n" + "\x00\ufffd" * 4000 + "\nSTDERR:\ncorrupt input"
        result = self.run_call()
        self.assertNotIn("\x00", result)
        self.assertIn("corrupt input", result)
        self.chat.assert_not_called()
