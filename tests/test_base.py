"""Exercise the agent and OpenRouter transport without credentials or network calls."""
import io
import json
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from bench import base, openrouter


def body(data):
    return io.BytesIO(json.dumps(data).encode())


def call(i, args, name="bash"):
    return {"id": str(i), "type": "function", "function": {"name": name, "arguments": args}}


def completion(calls=(), finish="stop", usage=None):
    msg = {"role": "assistant", "content": "Done."}
    if calls:
        msg.update(content=None, tool_calls=calls, reasoning_details=[{"type": "fixture"}])
        finish = "tool_calls"
    return body({"choices": [{"message": msg, "finish_reason": finish}],
                 "usage": usage, "provider": "fixture", "model": "demo/model"})


def http_error(status):
    return HTTPError("https://example.invalid", status, "", {"Retry-After": "3"}, io.BytesIO(b"oops"))


class BaseTests(unittest.TestCase):
    def setUp(self):
        mocked = patch.object(openrouter, "urlopen")
        self.addCleanup(mocked.stop)
        self.http = mocked.start()
        self.commands = []
        self.events = []

    def invoke(self, *responses, turns=5, timeout=30):
        def bash(command):
            self.commands.append(command)
            return "ran " + command

        self.http.side_effect = responses
        return base.run(
            model="demo/model", prompt="Inspect files", api_key="fixture-key",
            base_url="https://example.invalid/v1", run_bash=bash, record=self.events.append,
            max_turns=turns, deadline=time.monotonic() + timeout,
        )

    def test_multi_call_history_and_usage(self):
        calls = [call(1, '{"command":"pwd"}'), call(2, '{"command":"ls"}')]
        usage = {"prompt_tokens": 25, "prompt_tokens_details": {"cached_tokens": 11},
                 "completion_tokens": 17, "completion_tokens_details": {"reasoning_tokens": 6},
                 "cost": 0.001}
        self.assertEqual(self.invoke(completion(calls, usage=usage), completion()), "finished")
        self.assertEqual(self.commands, ["pwd", "ls"])
        self.assertEqual(self.http.call_count, 2)
        req = self.http.call_args.args[0]
        self.assertEqual(req.full_url, "https://example.invalid/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer fixture-key")
        payload = json.loads(req.data)
        self.assertEqual((payload["model"], payload["temperature"], payload["max_tokens"]),
                         ("demo/model", 0.1, 4096))
        self.assertEqual([t["function"]["name"] for t in payload["tools"]], ["bash"])
        messages = payload["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "tool", "tool"])
        self.assertEqual(messages[2]["tool_calls"], calls)
        self.assertEqual(messages[2]["reasoning_details"], [{"type": "fixture"}])
        self.assertEqual([(m["tool_call_id"], m["content"]) for m in messages[3:]],
                         [("1", "ran pwd"), ("2", "ran ls")])
        self.assertEqual([e["turn"] for e in self.events], [1, 2])
        self.assertEqual(self.events[0]["usage"], {
            "input_tokens": 25, "cache_tokens": 11, "output_tokens": 17, "reasoning_tokens": 6,
            "cost_usd": 0.001, "provider": "fixture", "model_id": "demo/model",
        })
        self.assertEqual(self.events[1]["content"], "Done.")
        self.assertIsNone(self.events[1]["usage"]["cache_tokens"])
        self.assertNotIn("fixture-key", json.dumps(self.events))

    def test_bad_arguments_return_errors_and_allow_recovery(self):
        calls = [call(1, "{"), call(2, "{}"), call(3, '{"command":1}'),
                 call(4, '{"command":"ignored"}', "other"), call(5, '{"command":"ok"}')]
        self.assertEqual(self.invoke(completion(calls), completion()), "finished")
        self.assertEqual(self.commands, ["ok"])
        results = json.loads(self.http.call_args.args[0].data)["messages"][3:]
        self.assertEqual([m["tool_call_id"] for m in results], ["1", "2", "3", "4", "5"])
        self.assertTrue(all(m["content"].startswith("Error") for m in results[:-1]))

    def test_turn_limit(self):
        self.assertEqual(self.invoke(completion([call(1, '{"command":"ls"}')]), turns=1), "turn_limit")
        self.assertEqual(self.commands, ["ls"])
        self.http.assert_called_once()

    def test_output_limit(self):
        self.assertEqual(self.invoke(completion(finish="length")), "length")

    def test_expired_deadline_stops_before_request(self):
        with self.assertRaises(TimeoutError):
            self.invoke(timeout=-1)
        self.http.assert_not_called()

    @patch("bench.openrouter.time.sleep")
    def test_rate_limit_retry(self, sleep):
        self.assertEqual(self.invoke(http_error(429), completion()), "finished")
        sleep.assert_called_once_with(3)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.http.call_count, 2)

    @patch("bench.openrouter.time.sleep")
    def test_retry_limit(self, sleep):
        with self.assertRaisesRegex(RuntimeError, "503"):
            self.invoke(http_error(503), http_error(503), http_error(503))
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(self.http.call_count, 3)

    def test_permanent_and_malformed_errors(self):
        for response in (http_error(401), body({"error": {"code": 400, "message": "bad"}}),
                         body({"choices": []})):
            with self.assertRaises(RuntimeError):
                self.invoke(response)
        self.assertEqual(self.http.call_count, 3)
        self.assertEqual(self.events, [])

    def test_catalog_requires_exact_id_and_tools(self):
        self.http.return_value = body({"data": [
            {"id": "demo/model", "supported_parameters": ["tools"]},
            {"id": "demo/text", "supported_parameters": ["temperature"]},
        ]})
        issues = openrouter.check_models(["demo/model", "demo/text", "demo/missing"], "fixture")
        self.assertEqual(len(issues), 2)
        self.assertIn("demo/text", " ".join(issues))
        self.assertIn("demo/missing", " ".join(issues))
