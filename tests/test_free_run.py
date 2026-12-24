"""Exercise the free scheduler and network boundary with synthetic completions."""
import io
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from bench import free, runner

MODEL = free.MODELS["nano-30b"]


def complete(chat):
    return chat(api_key="test-key", base_url="https://example.invalid", deadline=time.monotonic() + 180,
                payload={"model": MODEL, "messages": [], "tools": []})


def error(code):
    return HTTPError("https://example.invalid", code, "", {"Retry-After": "9"}, io.BytesIO())


def response():
    return {"model": MODEL, "choices": [{"message": {"role": "assistant", "content": "done"}}],
            "usage": {"cost": 0, "prompt_tokens": 25, "completion_tokens": 3,
                      "completion_tokens_details": {"reasoning_tokens": 0}}}


class Transport(unittest.TestCase):
    def test_quota_shared_across_calls_and_agents(self):
        gate = free.Gate(2)
        with patch("bench.free.openrouter._request", return_value=response()) as request, \
                patch("bench.free.time.sleep") as sleep:
            complete(free.Chat(gate))
            complete(free.Chat(gate))
            self.assertTrue(3 < sleep.call_args.args[0] <= free.SPACING)
            with self.assertRaises(RuntimeError):
                complete(free.Chat(gate))
        self.assertEqual(request.call_count, 2)
        self.assertEqual(gate.remaining, 0)

    def test_retry_respects_budget_and_reasoning(self):
        chat = free.Chat(free.Gate(4))
        with patch("bench.free.openrouter._request", side_effect=[error(429), response()]) as request, \
                patch("bench.free.time.sleep") as sleep:
            complete(chat)
        sleep.assert_any_call(9)
        self.assertEqual(chat.attempts, 2)
        self.assertEqual(chat.gate.remaining, 2)
        self.assertGreaterEqual(chat.pacing, 9)
        for call in request.call_args_list:
            payload = json.loads(call.args[3])
            self.assertEqual(payload["reasoning"], {"enabled": False})
            self.assertEqual(payload["provider"]["max_price"]["completion"], 0)

    def test_billing_or_unexpected_model_stops_other_workers(self):
        for result in (error(402), dict(response(), model="something-else"),
                       dict(response(), usage={"cost": 0.1})):
            gate = free.Gate(10)
            with self.subTest(result=result), patch("bench.free.openrouter._request", side_effect=[result]) as request:
                for _ in range(2):
                    with self.assertRaises(RuntimeError):
                        complete(free.Chat(gate))
                self.assertEqual(request.call_count, 1)
                self.assertTrue(gate.stopped)

    def test_persistent_rate_limit_only_pauses_affected_model(self):
        chat = free.Chat(free.Gate(10))
        with patch("bench.free.openrouter._request", side_effect=[error(429) for _ in range(5)]), \
                patch("bench.free.time.sleep"), self.assertRaises(RuntimeError):
            complete(chat)
        self.assertEqual(chat.attempts, 5)
        self.assertFalse(chat.gate.available(MODEL))
        self.assertTrue(chat.gate.available(free.MODELS["super-120b"]))


class Schedule(unittest.TestCase):
    def test_wait_for_reset_rechecks_account_and_skips_completed_jobs(self):
        # Simulate the last minute of the UTC day without waiting or making requests.
        with tempfile.TemporaryDirectory() as work, patch("bench.free.ROOT", Path(work)), \
                patch("bench.free.openrouter.read_key", return_value="test-key"), \
                patch("bench.free.preflight", side_effect=[0, 1000]) as check, \
                patch("bench.free.datetime") as clock, patch("bench.free.time.sleep") as sleep, \
                patch("bench.free.dispatch") as dispatch:
            clock.now.return_value = datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)

            def finish(root, matrix, selected, key, gate):
                if gate.remaining:
                    for _, _, dest in free.pending(root, matrix):
                        dest.mkdir(parents=True)
                        runner.write_json(dest / "result.json", {"status": "finished"})

            dispatch.side_effect = finish
            self.assertEqual(free.main(["--wait-for-reset"]), 0)
            self.assertEqual(free.main(["--wait-for-reset"]), 0)
            sleep.assert_called_once_with(120)
            self.assertEqual(check.call_count, 2)
            self.assertEqual(dispatch.call_count, 2)

    def test_balanced_order_and_resume(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            matrix = free.plans()
            queue = list(free.pending(root, matrix))
            self.assertEqual(len(queue), 240)
            for i in range(0, 240, 8):
                group = queue[i:i+8]
                self.assertEqual(len({(j["task"], j["repeat"]) for _, j, _ in group}), 1)
                self.assertEqual(len({(arm, j["model"]) for arm, j, _ in group}), 8)
            for idx, status in enumerate(("finished", "timeout", "error")):
                dest = queue[idx][2]
                dest.mkdir(parents=True)
                runner.write_json(dest / "result.json", {"status": status})
            self.assertEqual(list(free.pending(root, matrix)), queue[2:])

    def test_reserve_leaves_unstarted_jobs_pending(self):
        with tempfile.TemporaryDirectory() as work, patch("bench.free.execute") as execute, \
                patch("bench.free.compare.export"), patch("bench.free.report"):
            free.dispatch(Path(work), free.plans(), runner.tasks(), "test-key", free.Gate(free.RESERVE))
            execute.assert_not_called()

    def test_all_variants_use_guarded_transport(self):
        matrix = free.plans()
        selected = runner.tasks()
        with tempfile.TemporaryDirectory() as work:
            queue = list(free.pending(Path(work), matrix))
            for arm, plan in matrix.items():
                entry = next(e for e in queue if e[0] == arm and e[1]["model_id"] == MODEL)
                with self.subTest(arm=arm), patch("bench.free.openrouter._request",
                                                  return_value=response()) as request:
                    result = free.execute(entry, matrix, selected, "test-key", free.Gate(5))
                    self.assertEqual(result["status"], "finished", result.get("error"))
                    self.assertEqual(result["request_attempts"], 1)
                    self.assertLessEqual(result["active_s"], result["agent_s"])
                    self.assertEqual(result["reasoning_tokens"], 0)
                    self.assertEqual(result["cost_usd"], 0)
                    body = json.loads(request.call_args.args[3])
                    self.assertEqual(body["model"], MODEL)
                    self.assertEqual(body["reasoning"], {"enabled": False})
                    self.assertEqual(body["provider"]["max_price"], free.MAX_PRICE)
