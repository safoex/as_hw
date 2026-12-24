"""Run the four matched variants on two fixed, zero-price OpenRouter routes."""
import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import fcntl
from functools import partial
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError

from . import compare, openrouter, runner
from .__main__ import parse_args
from .report import report

MODELS = {
    "nano-30b": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "super-120b": "nvidia/nemotron-3.5-super-vl:free",
}
REASONING = {"enabled": False}
MAX_PRICE = {"prompt": 0, "completion": 0, "request": 0}
ROOT = runner.ROOT / "results" / "free"
SPACING = 3.2  # Starts per minute stay below 20 across all threads, including retries.
WORKERS = 4
RESERVE = 40  # Leave roughly ten turns per in-flight job near the daily limit.


def validate(catalog):
    available = {m["id"]: m for m in catalog}
    for model in MODELS.values():
        entry = available.get(model, {})
        prices = entry.get("pricing", {})
        if (not model.endswith(":free") or not {"prompt", "completion"} <= prices.keys()
                or any(Decimal(str(value)) != 0 for value in prices.values())):
            raise ValueError(f"{model} missing or not zero-priced")
        if (not {"tools", "tool_choice", "reasoning"} <= set(entry.get("supported_parameters", []))
                or (entry.get("reasoning") or {}).get("mandatory") is not False):
            raise ValueError(f"{model} needs tools and switchable reasoning")


def free_payload(payload):
    if payload.get("model") not in MODELS.values() or "models" in payload:
        raise ValueError("Expected one of the two fixed free models")
    return {**payload, "reasoning": REASONING, "provider": {"max_price": MAX_PRICE}}


def plans():
    selected = runner.tasks()
    result = {}
    for arm in compare.BATCHES:
        args = parse_args(["plan", "--agent", "base" if arm == "baseline" else arm])
        plan = runner.make_plan(args, selected, catalog=MODELS)
        plan.update(reasoning=REASONING, max_price=MAX_PRICE, workers=WORKERS, spacing_s=SPACING,
                    free_fingerprint=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        result[arm] = plan
    return result


def pending(root, matrix):
    """Match both models on each task and rotate which variants start first."""
    variants = compare.BATCHES
    groups = {}
    for arm, plan in matrix.items():
        for job in plan["jobs"]:
            dest = root / arm / job["id"]
            path = dest / "result.json"
            if path.exists() and json.loads(path.read_text())["status"] != "error":
                continue
            group = groups.setdefault((job["repeat"], job["task"]), {})
            group[arm, job["model"]] = (arm, job, dest)
    for i, group in enumerate(groups.values()):
        for offset in range(len(variants)):
            for j, model in enumerate(MODELS):
                arm = variants[(offset + i + 2 * j) % len(variants)]
                if (arm, model) in group:
                    yield group[arm, model]


class Gate:
    """One budget and clock for all agent variants, including backoff and retries."""

    def __init__(self, remaining):
        self.lock = threading.Lock()
        self.remaining = remaining
        self.next_start = 0
        self.stopped = False
        self.paused = set()

    def available(self, model):
        return not self.stopped and self.remaining > 0 and model not in self.paused

    def acquire(self, model, deadline):
        with self.lock:
            if not self.available(model):
                raise RuntimeError("Free route paused, resume this trial later")
            delay = max(0, self.next_start - time.monotonic())
            if delay:
                time.sleep(min(delay, max(0, deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                raise TimeoutError("agent deadline exceeded")
            if not self.available(model):
                raise RuntimeError("Free route paused, resume this trial later")
            self.remaining -= 1
            self.next_start = time.monotonic() + SPACING


class Chat:
    def __init__(self, gate):
        self.gate = gate
        self.pacing = 0
        self.attempts = 0

    def __call__(self, *, api_key, base_url, payload, deadline):
        model = payload["model"]
        body = json.dumps(free_payload(payload)).encode()
        for attempt in range(5):
            before = time.monotonic()
            try:
                self.gate.acquire(model, deadline)
            finally:
                self.pacing += time.monotonic() - before
            self.attempts += 1
            try:
                response = openrouter._request(f"{base_url}/chat/completions", api_key,
                                               min(180, max(0.01, deadline - time.monotonic())), body)
            except (HTTPError, URLError, TimeoutError) as exc:
                delay = 5 * 2 ** attempt
                reason = type(exc).__name__
                if isinstance(exc, HTTPError):
                    with exc:
                        reason = f"HTTP {exc.code}"
                        retry = exc.headers.get("Retry-After", "")
                        if retry.isdigit():
                            delay = max(delay, int(retry))
                    if exc.code in (401, 402, 403):
                        self.gate.stopped = True
                    if exc.code not in (408, 429, 500, 502, 503, 504):
                        raise RuntimeError(f"OpenRouter {reason}") from None
                if attempt == 4 or time.monotonic() + delay >= deadline:
                    self.gate.paused.add(model)
                    raise RuntimeError(f"{model} paused after {reason}") from None
                print(f"{model} {reason}, retry in {delay}s", flush=True)
                time.sleep(delay)
                self.pacing += delay
                continue
            metrics = openrouter.usage(response)
            if metrics["cost_usd"] not in (None, 0) or metrics["model_id"] != model:
                self.gate.stopped = True
                raise RuntimeError("Unexpected cost or model on a free route")
            if not response.get("choices") or not response["choices"][0].get("message"):
                raise RuntimeError("OpenRouter returned no assistant message")
            return response


def execute(entry, matrix, selected, key, gate):
    arm, job, dest = entry
    chat = Chat(gate)
    agent = partial(runner.load_agent(job["agent"]), chat=chat)
    result = runner.trial(job, selected[job["task"]], agent, key, matrix[arm], dest)
    result.update(request_attempts=chat.attempts, pacing_s=round(chat.pacing, 4))
    if "agent_s" in result:
        result["active_s"] = round(max(0, result["agent_s"] - chat.pacing), 4)
    runner.write_json(dest / "result.json", result)
    return result


def dispatch(root, matrix, selected, key, gate):
    queue = iter(pending(root, matrix))
    errors = Counter()
    active = set()
    with ThreadPoolExecutor(WORKERS) as pool:
        while True:
            while len(active) < WORKERS and gate.remaining > RESERVE and not gate.stopped:
                entry = next(queue, None)
                if entry is None:
                    break
                if gate.available(entry[1]["model_id"]):
                    active.add(pool.submit(execute, entry, matrix, selected, key, gate))
            compare.export(root, compare.collect(root), 30 if active else 0)
            if not active:
                break
            done, active = wait(active, timeout=30, return_when=FIRST_COMPLETED)
            for future in done:
                result = future.result()
                model = result["model_id"]
                if result["status"] == "error":
                    errors[model] += 1
                    if errors[model] >= 3:
                        gate.paused.add(model)
                else:
                    errors[model] = 0
                print(result["agent"], result["id"], result["status"], result.get("error", result["passed"]),
                      f"{result['turns']} turns, {result['wall_s']}s, {gate.remaining} requests left", flush=True)
    for arm in matrix:
        report(root / arm)


def preflight(key, selected):
    with tempfile.TemporaryDirectory() as work:
        sandbox = runner.Sandbox(work, next(iter(selected.values())))
        code, _, err = sandbox.execute(
            "test ! -r ../tests/grade.py && test -z \"$OPENROUTER_API_KEY\" && "
            "python -c 'import sqlite3, sys; assert sys.version_info[:2] == (3, 12)'", 10)
        if code:
            raise RuntimeError(f"Sandbox preflight failed ({code}): {err}")
    validate(openrouter._request(openrouter.BASE_URL + "/models/user", key, 20)["data"])
    quota = openrouter._request(openrouter.BASE_URL + "/key", key, 20)["data"]["free_model_daily_requests"]
    print(f"Account free requests remaining today {quota['remaining']}/{quota['limit']}")
    return int(quota["remaining"])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./benchmark free", description=__doc__)
    parser.add_argument("--plan", action="store_true", help="print the free matrix without making requests")
    parser.add_argument("--wait-for-reset", action="store_true", help="resume after daily quota resets at UTC midnight")
    args = parser.parse_args(argv)
    matrix = plans()
    print(*MODELS.values(), sep="\n")
    print(f"{sum(len(p['jobs']) for p in matrix.values())} trials, reasoning disabled, {WORKERS} workers")
    if args.plan:
        return 0
    ROOT.mkdir(exist_ok=True, parents=True)
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for arm, plan in matrix.items():
            path = ROOT / arm / "plan.json"
            if path.exists() and json.loads(path.read_text()) != plan:
                raise ValueError(f"Code or configuration changed since {path}, refusing to mix runs")
            path.parent.mkdir(exist_ok=True)
            runner.write_json(path, plan)
        selected = runner.tasks()
        key = openrouter.read_key()
        while any(pending(ROOT, matrix)):
            gate = Gate(preflight(key, selected))
            dispatch(ROOT, matrix, selected, key, gate)
            if not any(pending(ROOT, matrix)):
                break
            if gate.stopped or gate.paused or gate.remaining > RESERVE or not args.wait_for_reset:
                print("Incomplete trials remain. Run ./benchmark free to resume.")
                return 1
            now = datetime.now(timezone.utc)
            wake = (now + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
            print(f"Free quota reserved or exhausted, resuming at {wake.isoformat()}", flush=True)
            time.sleep((wake - now).total_seconds())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
