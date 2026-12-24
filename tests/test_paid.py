"""One-pass matrix, execution overlap, single-result history and cost accounting."""
from copy import deepcopy
from contextlib import redirect_stdout
from functools import partial
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from bench import compare, paid, runner, skills


def call(n, command):
    return {"id": str(n), "type": "function", "function": {
        "name": "bash", "arguments": json.dumps({"command": command})}}


def response(model, content, calls=None):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg.update(tool_calls=calls)
    return {"choices": [{"message": msg}], "model": model,
            "usage": {"cost": 0.001, "prompt_tokens": 200, "completion_tokens": 10,
                      "prompt_tokens_details": {"cached_tokens": 120},
                      "completion_tokens_details": {"reasoning_tokens": 0}}}


class Experiment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.model = paid.MODELS["lightning-30b"]

    def test_isolated_lightning_repeats(self):
        plans = paid.plans(lightning_rerun=True)
        self.assertEqual(list(plans), ["baseline", "combined"])
        rows = list(paid.pending(self.root, plans))
        self.assertEqual(len(rows), 40)
        self.assertEqual(len({dest for arm, job, dest in rows}), 40)
        self.assertEqual({(arm, job["model_id"], job["task"], job["repeat"]) for arm, job, dest in rows},
                         {(arm, self.model, task, repeat) for arm in plans
                          for task in runner.tasks() for repeat in (1, 2)})
        for plan in plans.values():
            self.assertEqual(plan["timeout"], 330)
            self.assertEqual(plan["reasoning"], {"enabled": False})
        with patch.object(paid, "preflight") as preflight:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(paid.main(["--lightning-rerun", "--plan"]), 0)
            preflight.assert_not_called()

    def test_matrix_order_pairs_and_retry(self):
        plans = paid.plans()
        self.assertEqual(len(plans), 10)
        self.assertTrue(all(plan["timeout"] == 330 for plan in plans.values()))
        self.assertEqual(paid.WORKERS, 30)
        rows = list(paid.pending(self.root, plans))
        self.assertEqual(len(rows), 200)
        self.assertEqual(len(set(dest for _, _, dest in rows)), 200)
        self.assertEqual({job["repeat"] for _, job, _ in rows}, {1})
        self.assertEqual({(arm, job["model"], job["task"]) for arm, job, _ in rows},
                         {(arm, model, task) for arm in paid.VARIANTS for model in paid.MODELS
                          for task in runner.tasks()})
        for i in range(0, 200, 20):
            block = rows[i:i+20]
            self.assertEqual(len({(job["model"], job["task"]) for _, job, _ in block}), 20)
            self.assertEqual(len({(arm, job["model"]) for arm, job, _ in block}), 20)
        for i, status in enumerate(("finished", "error", "timeout")):
            path = rows[i][2]
            path.mkdir(parents=True)
            runner.write_json(path / "result.json", {"status": status})
        self.assertEqual(list(paid.pending(self.root, plans)), [rows[1], *rows[3:]])

    def test_transport_applies_same_caps_and_stops_before_new_requests(self):
        transport = paid.Transport(0.002)
        payload = {"model": self.model, "provider": {}, "reasoning": {"enabled": True}}
        req = dict(api_key="fixture", base_url="test", deadline=time.monotonic()+3, payload=payload)
        with patch("bench.openrouter.post_chat", return_value=response(self.model, "done")) as post:
            transport(**req)
            transport(**req)
            with self.assertRaises(RuntimeError):
                transport(**req)
        self.assertEqual(post.call_count, 2)
        for args in post.call_args_list:
            sent = args.kwargs["payload"]
            self.assertEqual(sent["provider"]["max_price"], paid.PRICES[self.model])
            self.assertEqual(sent["reasoning"], {"enabled": False})
        self.assertTrue(payload["reasoning"]["enabled"])
        for error in ("OpenRouter HTTP 402: balance", "OpenRouter 401: failure"):
            transport = paid.Transport(10)
            with patch("bench.openrouter.post_chat", side_effect=RuntimeError(error)), self.assertRaises(RuntimeError):
                transport(**req)
            self.assertTrue(transport.stopped.is_set())

    def test_matched_grades_reach_ten_way_report(self):
        matrix = paid.plans()
        for arm, plan in matrix.items():
            plan["jobs"] = [next(j for j in plan["jobs"] if j["task"] == "lending"
                                 and j["model_id"] == self.model)]
            dest = self.root / arm
            dest.mkdir()
            runner.write_json(dest / "plan.json", plan)

        def fake_post(*, payload, **kw):
            if payload["tool_choice"] == "none":
                return response(self.model, '{"kind":1}')
            calls = [call(1, "pwd")] if len(payload["messages"]) == 2 else None
            return response(self.model, "testing", calls)

        transport = paid.Transport(0.1)
        with patch("bench.openrouter.post_chat", side_effect=fake_post) as post, redirect_stdout(io.StringIO()):
            for _ in range(2):
                self.assertEqual(paid.dispatch(self.root, matrix, "fixture", 4, transport), 0)
            self.assertEqual(post.call_count, 22)
        self.assertAlmostEqual(transport.spent, 0.022)
        rows = [r for r in compare.collect(self.root) if r["model"] == "all"]
        self.assertEqual(len(rows), 10)
        for row in rows:
            self.assertEqual(row["scored"], 1)
            self.assertEqual(row["classifier_calls"], int(row["variant"] in ("abd", "classified")))
            self.assertEqual(row["fold_tools"], int(row["variant"] in ("fold", "abe")))
            if row["variant"] != "baseline":
                self.assertEqual(row["matched_jobs"], 1)
            self.assertTrue((self.root / row["variant"] / "runs.csv").exists())

    def test_classifier_overlaps_and_intermediates_never_reach_main_history(self):
        for agent in ("policy", "abc", "classified", "abd"):
            with self.subTest(agent=agent):
                dynamic = agent in ("classified", "abd")
                barrier = threading.Barrier(2, timeout=3)
                reads, events, queries, branches = [], [], [], []
                deadline = time.monotonic()+10
                box = skills.Toolbox(None, runner.tasks()["lending"], deadline, events.append)

                def bash(command):
                    reads.append(command)
                    if len(reads) == 1:
                        if dynamic:
                            barrier.wait()
                        return "Exit code: 1\nSECRET RETRY DETAIL"
                    return "Exit code: 0\nok"

                def chat(*, payload, **kw):
                    if payload["tool_choice"] == "none":
                        branches.append(deepcopy(payload))
                        if len(branches) == 1:
                            barrier.wait()
                        return response(self.model, '{"kind":1}')
                    queries.append(deepcopy(payload))
                    if len(queries) == 1:
                        return response(self.model, "", [call(1, "ls"), call(2, "pwd")])
                    return response(self.model, "done")

                result = runner.load_agent(agent)(
                    prompt="Inspect", model=self.model, api_key="fixture", base_url="test", run_bash=bash,
                    record=lambda e: None, max_turns=3, deadline=deadline, toolbox=box, chat=chat)
                self.assertEqual(result, "finished")
                self.assertEqual(reads, ["ls", "ls", "pwd"])
                self.assertEqual(len(branches), 2 if dynamic else 0)
                for branch in branches:
                    self.assertEqual(branch["messages"][:-1], queries[0]["messages"])
                    self.assertEqual(branch["tools"], queries[0]["tools"])
                self.assertEqual(sum(e["kind"] == "classifier" for e in events), len(branches))
                self.assertEqual(sum(e["kind"] == "retry" for e in events), 1)
                self.assertNotIn("SECRET RETRY DETAIL", json.dumps(queries + branches))
                self.assertNotIn("Classify just", json.dumps(queries))
                tools = [m for m in queries[-1]["messages"] if m["role"] == "tool"]
                self.assertEqual([(t["tool_call_id"], t["content"]) for t in tools],
                                 [("1", "Exit code: 0\nok"), ("2", "Exit code: 0\nok")])

    def test_fold_and_abe_keep_only_selected_tool_result(self):
        for arm in ("fold", "abe"):
            with self.subTest(arm=arm):
                queries, branches, events, commands = [], [], [], []
                deadline = time.monotonic() + 10
                box = skills.Toolbox(None, runner.tasks()["lending"], deadline, events.append)

                def chat(*, payload, **kw):
                    if payload["tool_choice"] == "none":
                        branches.append(deepcopy(payload))
                        return response(self.model, "[[2,3]]" if len(branches) == 1 else "[[2,2]]")
                    queries.append(deepcopy(payload))
                    calls = [call(1, "cat example")] if len(queries) == 1 else None
                    return response(self.model, "Read example", calls)

                def bash(command):
                    commands.append(command)
                    return "Exit code: 0\nKEEP-ME\n" + "DISCARD-ME\n" * 250

                status = runner.load_agent(arm)(
                    prompt="Inspect example", model=self.model, api_key="fixture", base_url="test",
                    run_bash=bash, record=lambda e: None, max_turns=3, deadline=deadline, toolbox=box, chat=chat)
                self.assertEqual(status, "finished")
                self.assertEqual(commands, ["cat example"])
                self.assertEqual(len(branches), 2)
                self.assertIn("DISCARD-ME", json.dumps(branches[0]))
                self.assertIn("[[2,3]]", json.dumps(branches[1]))
                self.assertNotIn("DISCARD-ME", json.dumps(queries))
                self.assertNotIn("[[2,3]]", json.dumps(queries))
                self.assertNotIn("[[2,2]]", json.dumps(queries))
                self.assertEqual(len(branches[0]["tools"]), 1)
                self.assertEqual(box.guide in queries[0]["messages"][0]["content"], arm == "fold")
                self.assertEqual([e["kind"] for e in events], ["fold", "fold", "fold_result"])
                reply = queries[1]["messages"][-1]
                self.assertEqual((reply["role"], reply["tool_call_id"]), ("tool", "1"))
                self.assertIn("KEEP-ME", reply["content"])

    def test_real_sandbox_read_only_replay_cannot_edit_or_request_download(self):
        box = runner.Sandbox(self.root, runner.tasks()["airports"])
        (box.work / "protected").write_text("contents")
        deadline = time.monotonic()+15
        self.assertIn("contents", box.bash("cat protected | head", deadline, readonly=True))
        for cmd in ["echo bad > protected", "touch cant-write",
                    "rm protected", "touch ../requests/airports.csv"]:
            self.assertNotIn("Exit code: 0", box.bash(cmd, deadline, readonly=True))
        self.assertEqual((box.work / "protected").read_text(), "contents")
        self.assertFalse((box.work / "cant-write").exists())
        self.assertEqual(list(box.requests.iterdir()), [])

    def test_classifier_metrics_in_grades_and_report(self):
        plan = paid.plans()["abd"]
        job = next(j for j in plan["jobs"] if j["task"] == "lending")
        dest = self.root / job["id"]
        queries = []

        def chat(*, payload, **kwargs):
            if payload["tool_choice"] == "none":
                return response(job["model_id"], '{"kind":2,"check":{"op":"directory","path":"out"}}')
            queries.append(payload)
            if len(queries) == 1:
                return response(job["model_id"], "", [call(1, "mkdir out")])
            return response(job["model_id"], "done")

        result = runner.trial(job, runner.tasks()["lending"], partial(runner.load_agent("abd"), chat=chat),
                              "fixture", plan, dest)
        self.assertEqual(result["status"], "finished", result.get("error"))
        self.assertEqual(result["turns"], 2)
        self.assertEqual(result["classifier_calls"], 1)
        self.assertEqual(result["checks"], 1)
        self.assertEqual(result["input_tokens"], 600)
        self.assertEqual(result["classifier_input_tokens"], 200)
        self.assertEqual(result["cache_tokens"], 360)
        self.assertEqual(result["uncached_input_tokens"], 240)
        self.assertEqual(result["output_tokens"], 30)
        self.assertAlmostEqual(result["cost_usd"], 0.003)
        self.assertAlmostEqual(compare._job(dest)["known_cost"], 0.003)
        self.assertEqual(queries[-1]["messages"][-1]["content"], "Exit code: 0\n")
