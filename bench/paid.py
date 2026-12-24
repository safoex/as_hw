"""One matched trial per task, model and agent on two non-thinking Nemotron routes."""
import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import fcntl
from functools import partial
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

from . import compare, openrouter, runner
from .__main__ import parse_args, positive
from .report import report

ROOT = runner.ROOT / "results" / "once"
WORKERS = 30
TIMEOUT = 330
MODELS = {"lightning-30b": "nvidia/nemotron-3.5-lightning", "super-120b": "nvidia/nemotron-3.5-super-vl"}
PRICES = {MODELS["lightning-30b"]: {"prompt": 0.02, "completion": 0.096, "request": 0},
          MODELS["super-120b"]: {"prompt": 0.06, "completion": 0.35, "request": 0}}
VARIANTS = (*compare.BATCHES, *compare.POLICY_BATCHES, *compare.FOLD_BATCHES)


def plans(lightning_rerun=False):
    selected = runner.tasks()
    result = {}
    variants = ("baseline", "combined") if lightning_rerun else VARIANTS
    for arm in variants:
        args = parse_args(["plan", "--agent", "base" if arm == "baseline" else arm,
                           "--repeats", "2" if lightning_rerun else "1", "--timeout", str(TIMEOUT),
                           *(["--models", "lightning-30b"] if lightning_rerun else [])])
        plan = runner.make_plan(args, selected, catalog=MODELS)
        plan.update(reasoning={"enabled": False}, max_price=PRICES,
                    paid_fingerprint=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        result[arm] = plan
    return result


def pending(root, matrix):
    """Spread downloads and long tasks across workers, rotating the agent for each pair."""
    groups = {}
    for arm, plan in matrix.items():
        for job in plan["jobs"]:
            dest = root / arm / job["id"]
            group = groups.setdefault((job["repeat"], job["task"]), {})
            path = dest / "result.json"
            if path.exists() and json.loads(path.read_text())["status"] != "error":
                continue
            group[arm, job["model"]] = (arm, job, dest)
    arms = tuple(matrix)
    for offset in range(len(arms)):
        for i, group in enumerate(groups.values()):
            for j, model in enumerate(MODELS):
                arm = arms[(offset + i + len(arms) // 2 * j) % len(arms)]
                if (arm, model) in group:
                    yield group[arm, model]


class Transport:
    """Share the credit guard across workers, including the D and E side requests."""
    def __init__(self, budget):
        self.budget = budget
        self.spent = 0.0
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.reason = ""

    def stop(self, reason):
        self.reason = reason
        self.stopped.set()

    def __call__(self, *, api_key, base_url, payload, deadline):
        if self.stopped.is_set():
            raise RuntimeError(self.reason)
        model = payload["model"]
        if model not in PRICES or "models" in payload:
            raise ValueError("Unexpected paid route")
        body = {**payload, "reasoning": {"enabled": False}, "provider": {"max_price": PRICES[model]}}
        try:
            response = openrouter.post_chat(api_key=api_key, base_url=base_url, payload=body, deadline=deadline)
        except RuntimeError as exc:
            if any(str(exc).startswith(f"OpenRouter {prefix}{code}")
                   for prefix in ("HTTP ", "") for code in (401, 402, 403)):
                self.stop("OpenRouter billing or authorization failure")
            raise
        metrics = openrouter.usage(response)
        with self.lock:
            if metrics["model_id"] != model or metrics["cost_usd"] is None:
                self.stop("Unexpected model or missing price, check the route before resuming")
                raise RuntimeError(self.reason)
            self.spent += metrics["cost_usd"]
            if self.spent >= self.budget:
                self.stop("Credit reserve reached")
        return response


def preflight(key, workers, models=None):
    with tempfile.TemporaryDirectory() as work:
        sandbox = runner.Sandbox(work, next(iter(runner.tasks().values())))
        code, _, err = sandbox.execute(
            "test ! -r ../tests/grade.py && test -z \"$OPENROUTER_API_KEY\" && "
            "python -c 'import sqlite3, sys; assert sys.version_info[:2] == (3, 12)'", 10)
        if code:
            raise RuntimeError(f"Sandbox preflight failed ({code}): {err}")
    catalog = {m["id"]: m for m in openrouter._request(openrouter.BASE_URL + "/models/user", key, 20)["data"]}
    for model in models or MODELS.values():
        entry = catalog.get(model, {})
        if (not {"tools", "tool_choice", "reasoning"} <= set(entry.get("supported_parameters", []))
                or (entry.get("reasoning") or {}).get("mandatory") is not False):
            raise ValueError(f"{model} missing or incompatible")
    credits = openrouter._request(openrouter.BASE_URL + "/credits", key, 20)["data"]
    # Leave room for in-flight calls after the stop signal, even at full context.
    budget = credits["total_credits"] - credits["total_usage"] - 0.07 * workers
    if budget <= 0:
        raise RuntimeError("Not enough credits after the in-flight reserve")
    print(f"Session budget after reserve USD {budget:.4f}")
    return Transport(budget)


def dispatch(root, matrix, key, workers, transport):
    selected, errors = runner.tasks(), Counter()
    queue = iter(pending(root, matrix))
    active = set()
    refresh = 0
    with ThreadPoolExecutor(workers) as pool:
        while True:
            while len(active) < workers and not transport.stopped.is_set():
                entry = next(queue, None)
                if not entry:
                    break
                arm, job, dest = entry
                agent = partial(runner.load_agent(job["agent"]), chat=transport)
                active.add(pool.submit(runner.trial, job, selected[job["task"]], agent, key, matrix[arm], dest))
            if not active or time.monotonic() >= refresh:
                compare.export(root, compare.collect(root), 20 if active else 0)
                refresh = time.monotonic() + 20
            if not active:
                break
            done, active = wait(active, timeout=20, return_when=FIRST_COMPLETED)
            for future in done:
                row = future.result()
                model = row["model"]
                if row["status"] == "error":
                    errors[model] += 1
                    if errors[model] >= 4 and not transport.stopped.is_set():
                        transport.stop(f"Repeated infrastructure errors from {model}")
                else:
                    errors[model] = 0
                print(row["agent"], row["id"], row["status"], row.get("error", row["passed"]),
                      f"{row['turns']} turns, {row['classifier_calls']} classifications, "
                      f"{row['wall_s']}s, session USD {transport.spent:.5f}", flush=True)
    for arm in matrix:
        report(root / arm)
    if transport.stopped.is_set():
        print(f"Paused. {transport.reason}")
    return int(any(pending(root, matrix)))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./benchmark paid", description=__doc__)
    parser.add_argument("--plan", action="store_true", help="inspect the matrix offline")
    parser.add_argument("--lightning-rerun", action="store_true",
                        help="Base and A+B, two Lightning trials per task, separate results")
    parser.add_argument("--workers", type=positive)
    parser.add_argument("--key-file", type=Path)
    args = parser.parse_args(argv)
    matrix = plans(args.lightning_rerun)
    models = list(dict.fromkeys(job["model_id"] for p in matrix.values() for job in p["jobs"]))
    args.workers = args.workers or (40 if args.lightning_rerun else WORKERS)
    root = ROOT.with_name("lightning-rerun") if args.lightning_rerun else ROOT
    print(*models, sep="\n")
    print(f"{len(matrix)} agents, {sum(len(p['jobs']) for p in matrix.values())} trials, "
          f"{'two repeats' if args.lightning_rerun else 'one repeat'}, "
          f"{args.workers} workers, {TIMEOUT}s per trial, reasoning disabled")
    if args.plan:
        return 0
    root.mkdir(exist_ok=True, parents=True)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for arm, plan in matrix.items():
            path = root / arm / "plan.json"
            if path.exists() and json.loads(path.read_text()) != plan:
                raise ValueError(f"Code or configuration changed since {path}, refusing to mix runs")
            path.parent.mkdir(exist_ok=True)
            runner.write_json(path, plan)
        if not any(pending(root, matrix)):
            print("All trials already scored")
            return 0
        key = openrouter.read_key(args.key_file)
        return dispatch(root, matrix, key, args.workers, preflight(key, args.workers, models))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
