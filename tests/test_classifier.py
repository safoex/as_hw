"""Classifier branches share main traffic's prefix, never its conversation state."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import Mock, patch

from bench import base, classifier, policy


def reply(content, *, reason="stop", calls=None):
    return {"model": "fixture", "provider": "example",
            "choices": [{"finish_reason": reason, "message": {"content": content, "tool_calls": calls}}],
            "usage": {"prompt_tokens": 210, "completion_tokens": 6, "cost": 0.0002,
                      "prompt_tokens_details": {"cached_tokens": 128},
                      "completion_tokens_details": {"reasoning_tokens": 0}}}


class ClassifierTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "model": "fixture", "tool_choice": "auto", "tools": base.TOOLS, "max_tokens": 4096,
            "temperature": 0.1, "reasoning": {"enabled": False},
            "messages": [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "task"},
                {"role": "assistant", "tool_calls": [{"id": "previous", "function": {
                    "name": "bash", "arguments": '{"command":"pwd"}'}}]},
                {"role": "tool", "tool_call_id": "previous", "content": "/work"},
            ],
        }
        self.call = {"id": "current", "function": {"name": "bash", "arguments": '{"command":"mkdir output"}'}}
        self.deadline = time.monotonic() + 10
        self.chat = Mock()

    def classify(self):
        return classifier.classify(call=self.call, payload=self.payload, chat=self.chat,
                                   api_key="fixture-key", base_url="test", deadline=self.deadline)

    def test_exact_prefix_plus_one_microtask_and_separate_billing(self):
        original = deepcopy(self.payload)
        check = {"op": "directory", "path": "output"}
        self.chat.return_value = reply(json.dumps({"kind": 2, "check": check}))
        decision, event = self.classify()
        self.assertEqual(decision, policy.Decision(2, check))
        self.assertEqual(self.payload, original)
        self.chat.assert_called_once()
        kwargs = self.chat.call_args.kwargs
        self.assertEqual(kwargs["deadline"], self.deadline)
        branch = kwargs["payload"]
        for field in ("tools", "model", "reasoning"):
            self.assertEqual(branch[field], original[field])
        self.assertEqual(branch["messages"][:-1], original["messages"])
        self.assertEqual(branch["messages"][-1]["role"], "user")
        self.assertIn(json.dumps(self.call["function"]), branch["messages"][-1]["content"])
        self.assertEqual(branch["tool_choice"], "none")
        self.assertLess(branch["max_tokens"], original["max_tokens"])
        self.assertEqual(event["kind"], "classifier")
        self.assertEqual(event["tool_call_id"], "current")
        self.assertEqual(event["decision"], 2)
        self.assertEqual(event["usage"], {"model_id": "fixture", "provider": "example",
                                          "input_tokens": 210, "cache_tokens": 128, "output_tokens": 6,
                                          "reasoning_tokens": 0, "cost_usd": 0.0002})
        self.assertNotIn("error", event)

    def test_unknown_tools_also_use_model_decisions(self):
        self.call["function"] = {"name": "new_tool", "arguments": "{}"}
        for kind in (1, 3):
            self.chat.return_value = reply(json.dumps({"kind": kind}))
            decision, event = self.classify()
            self.assertEqual(decision, policy.Decision(kind))
            self.assertNotIn("error", event)
        self.assertEqual(self.chat.call_count, 2)

    def test_malformed_or_truncated_decisions_cannot_authorize_replay(self):
        for answer in (reply("malformed"), reply('{"kind":true}'), reply('{"kind":3,"kind":1}'),
                       reply('{"kind":2,"check":{"op":"bash","command":"pwd"}}'),
                       reply('{"kind":1}', reason="length"), reply('{"kind":1}', calls=[self.call])):
            with self.subTest(answer=answer):
                self.chat.return_value = answer
                decision, event = self.classify()
                self.assertEqual(decision, policy.Decision(3))
                self.assertIn("error", event)
                self.assertEqual(event["usage"]["cost_usd"], 0.0002)

    def test_malformed_tool_call_still_classified_but_never_replayed(self):
        self.call["function"]["arguments"] = "["
        self.chat.return_value = reply('{"kind":1}')
        decision, event = self.classify()
        self.chat.assert_called_once()
        self.assertEqual(decision, policy.Decision(3))
        self.assertEqual(event["usage"]["output_tokens"], 6)
        self.assertIn("invalid tool call", event["error"])

    def test_provider_failure_never_exposes_secrets(self):
        self.chat.side_effect = RuntimeError("fixture-key")
        decision, event = self.classify()
        self.assertEqual(decision, policy.Decision(3))
        self.assertIsNone(event["usage"])
        self.assertNotIn("fixture-key", json.dumps(event))

    def test_expired_deadline_and_late_reply(self):
        self.deadline = 4
        with patch("bench.classifier.time.monotonic", return_value=5):
            decision, event = self.classify()
        self.chat.assert_not_called()
        self.assertEqual(decision, policy.Decision(3))
        self.assertIsNone(event["usage"])
        self.chat.return_value = reply('{"kind":1}')
        with patch("bench.classifier.time.monotonic", side_effect=[3, 5, 5]):
            decision, event = self.classify()
        self.assertEqual(decision, policy.Decision(3))
        self.assertEqual(event["usage"]["input_tokens"], 210)
