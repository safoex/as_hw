"""Exercise each probe on starter files and known-good edits."""
from contextlib import chdir
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from bench.local_offline import TOOLS


TASKS = Path(__file__).resolve().parents[1] / "tasks" / "offline"


class OfflineProbes(unittest.TestCase):
    def probe(self, task, tool, reference=False, **kwargs):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copytree(TASKS / task / "starter", folder, dirs_exist_ok=True)
            if reference:
                shutil.copytree(TASKS / task / "reference", folder, dirs_exist_ok=True)
            with chdir(folder):
                result = TOOLS[tool](**kwargs)
                json.dumps(result)
                return result

    def test_rollout(self):
        bad = self.probe("rollout", "probe_rollout", targets=["deploy"])
        self.assertEqual(bad["error"], "TypeError")
        plan = self.probe("rollout", "probe_rollout", targets="deploy")
        self.assertEqual(plan["timeline"], {"1": ["0-3 deploy"]})
        plan = self.probe("rollout", "probe_rollout", True, targets="deploy archive")
        self.assertEqual(plan["exit_code"], 0)
        self.assertEqual(len(plan["plan"]["runs"]), 7)
        error = self.probe("rollout", "probe_rollout", True, targets="absent")
        self.assertEqual(error["exit_code"], 2)
        self.assertIn("unknown job: absent", error["stderr"])

    def test_lending(self):
        def stages(copy, reference=True):
            return self.probe("lending", "probe_lending", reference,
                              copy=copy, email=" Mira@Desk.io ", day="2026-04-08")["stages"]

        self.assertEqual(stages("gold", False)[0]["error"], "NotImplementedError")
        trace = stages("gold")
        self.assertEqual([s["action"] for s in trace], ["upgrade", "upgrade", "checkout", "checkin"])
        self.assertEqual(len(trace[-1]["tables"]["members"]["rows"]), 2)
        self.assertFalse(trace[-1]["in_transaction"])
        self.assertEqual(trace[-1]["tables"]["loans"]["rows"][-1][-1], "2026-04-08")
        busy = stages("blue")[-1]
        self.assertEqual(busy["error"], "ValueError")
        self.assertFalse(busy["in_transaction"])

    def test_profiles(self):
        def demo(reference, text=""):
            return self.probe("profiles", "probe_profiles", reference, text=text, name="demo")

        self.assertEqual(demo(False)["code"], "missing")
        self.assertEqual(demo(True)["resolved"]["dir"], "out/test")
        self.assertEqual(demo(True, "[demo]\nk=${k}")["code"], "cycle")
        self.assertTrue(demo(True, "[demo]\nk=" + "x" * 10000)["truncated"])

    def test_telemetry(self):
        def capture(reference):
            return self.probe("telemetry", "probe_telemetry", reference,
                              chunks="aa 7e 01|01 7d|5e 80 7e 00")

        self.assertEqual(capture(False)["feeds"][2]["records"], [])
        trace = capture(True)
        self.assertEqual(trace["feeds"][2]["records"], [
            {"channel": 1, "payload_hex": "7e", "encoded_hex": "7e 01 01 7d 5e 80 7e"}])
        self.assertEqual(trace["rejected_after_finish"], 1)
        bad = self.probe("telemetry", "probe_telemetry", chunks="7e|no")
        self.assertEqual(bad["feeds"][1]["error"], "ValueError")

    def test_download(self):
        def request(reference, match=""):
            return self.probe("downloads", "probe_download", reference, method="GET",
                              path="/preview", byte_range="bytes=3-5", if_none_match=match, if_range="")

        self.assertEqual(request(False)["body"], "example!")
        response = request(True)
        self.assertEqual(response["body"], "mpl")
        self.assertEqual(response["responses"][0]["status"], "206 Partial Content")
        self.assertEqual(request(True, "*")["responses"][0]["status"], "304 Not Modified")
