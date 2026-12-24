import json
import subprocess
import sys
import tempfile
import unittest


def job(duration=1, needs=(), locks=()):
    return {"duration": duration, "needs": needs, "locks": locks}


class DispatchTests(unittest.TestCase):
    def invoke(self, workers, jobs, targets):
        with tempfile.NamedTemporaryFile("w", suffix=".json", dir=".") as manifest:
            json.dump({"workers": workers, "jobs": jobs}, manifest)
            manifest.flush()
            return subprocess.run(
                [sys.executable, "rollout.py", manifest.name, *targets],
                capture_output=True, text=True, timeout=3,
            )

    def check_plan(self, workers, jobs, targets, expected):
        p = self.invoke(workers, jobs, targets)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), {
            "makespan": max(row[-1] for row in expected),
            "runs": [dict(zip(("job", "worker", "start", "end"), row)) for row in expected],
        })

    def check_error(self, jobs, targets, error):
        p = self.invoke(2, jobs, targets)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertEqual(p.stderr.strip(), error)

    def test_shared_prerequisites_and_irrelevant_errors(self):
        jobs = {"z": job(3, ["a", "m", "m"]), "m": job(1, ["b"]),
                "a": job(4, ["b"]), "b": {"duration": 2},
                "x": job(2, ["x", "missing"])}
        self.check_plan(3, jobs, ["z", "z", "a"], [
            ("b", 1, 0, 2), ("a", 1, 2, 6), ("m", 2, 2, 3), ("z", 1, 6, 9)])

    def test_skip_contended_and_release_all_locks(self):
        jobs = {"d": job(7), "b": job(4, locks=["red", "blue"]),
                "c": job(1, locks=["blue"]), "a": job(2, locks=["red"]),
                "e": job(2, locks=["blue"]), "f": job(1, ["c"])}
        self.check_plan(3, jobs, list(jobs), [
            ("a", 1, 0, 2), ("c", 2, 0, 1), ("d", 3, 0, 7),
            ("e", 2, 1, 3), ("f", 1, 2, 3), ("b", 1, 3, 7)])

    def test_tied_completions_and_worker_priority(self):
        jobs = {"x": job(2), "y": job(2), "b": job(1, ["x"]), "a": job(2, ["y"]),
                "c": job(2, ["x", "y"]), "z": job(1)}
        self.check_plan(2, jobs, list(jobs), [
            ("x", 1, 0, 2), ("y", 2, 0, 2), ("a", 1, 2, 4), ("b", 2, 2, 3),
            ("c", 2, 3, 5), ("z", 1, 4, 5)])

    def test_large_durations_and_single_worker(self):
        self.check_plan(1, {"z": job(10**9), "a": job(1, ["z"]), "m": job(3)},
                        ["a", "m"], [("m", 1, 0, 3), ("z", 1, 3, 10**9 + 3),
                                     ("a", 1, 10**9 + 3, 10**9 + 4)])

    def test_cycle_after_partial_dispatch(self):
        jobs = {"a": job(), "b": job(1, ["c", "a"]), "c": job(1, ["b"])}
        self.check_error(jobs, ["b"], "dependency cycle")
        self.check_error({"x": job(1, ["x"])}, ["x"], "dependency cycle")

    def test_missing_priority(self):
        self.check_error({"a": job(1, ["a", "x", "b"])}, ["z", "a"], "unknown job: b")
        self.check_error({"a": job()}, ["a", "lost"], "unknown job: lost")
