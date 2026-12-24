"""Plan repeatable trials, record one trace per attempt, and grade independently."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import fcntl
from functools import partial
import hashlib
import importlib
import json
import random
import re
import sys
import tempfile
import time

from . import openrouter, skills
from .openrouter import ROOT
from .sandbox import Sandbox

METRICS = ("input_tokens", "cache_tokens", "output_tokens", "cost_usd", "reasoning_tokens")
POLICIES = {"policy": ("base", "C"), "abc": ("combined", "C"),
            "classified": ("base", "D"), "abd": ("combined", "D"),
            "fold": ("base", "E"), "abe": ("combined", "E")}


def sum_known(items, field):
    values = [i.get(field) for i in items]
    return sum(values) if values and None not in values else None


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def load_agent(name):
    if name in POLICIES:
        agent, mode = POLICIES[name]
        return partial(load_agent(agent), tool_policy=mode)
    if not name.isidentifier() or not (ROOT / "bench" / f"{name}.py").is_file():
        raise ValueError(f"Expected an agent module at bench/{name}.py")
    agent = importlib.import_module(f"bench.{name}")
    if not callable(getattr(agent, "run", None)):
        raise ValueError(f"Missing run() in bench/{name}.py")
    return agent.run


def tasks(suite="all", names=None):
    folders = ["offline", "online"] if suite == "all" else [suite]
    selected = {p.name: p for s in folders for p in sorted((ROOT / "tasks" / s).iterdir())
                if (p / "prompt.md").exists() and (not names or p.name in names)}
    if not selected or (names and set(names) != selected.keys()):
        raise ValueError(f"Unknown task selection for {suite}: {names}")
    return selected


def make_plan(args, selected, catalog=None):
    if catalog is None:
        catalog = json.loads((ROOT / "models.json").read_text())
    aliases = args.models or list(catalog)
    if len(set(aliases)) != len(aliases) or any(
        alias not in catalog or not re.fullmatch(r"[a-zA-Z0-9][\w.-]*", alias) for alias in aliases
    ):
        raise ValueError(f"Choose distinct models from {', '.join(catalog)}")
    jobs = []
    rng = random.Random(args.seed)
    for repeat in range(1, args.repeats + 1):
        block = [
            {"id": f"{alias}__{slug}__{repeat}", "agent": args.agent, "model": alias,
             "model_id": catalog[alias], "suite": task.parent.name, "task": slug, "repeat": repeat}
            for alias in aliases for slug, task in selected.items()
        ]
        rng.shuffle(block)
        jobs.extend(block)
    # Refuse to silently mix changes to prompts, graders, harness or agent on resume.
    digest = hashlib.sha256()
    agent, mode = POLICIES.get(args.agent, (args.agent, None))
    paths = [ROOT / "bench" / name for name in
             ("__main__.py", "runner.py", "openrouter.py", "sandbox.py", "fetch", "grade.py", f"{agent}.py")]
    if mode:
        if args.bash_only:
            raise ValueError("Policy variants require the skills toolset")
        paths.append(ROOT / "bench" / ("fold.py" if mode == "E" else "policy.py"))
        if mode == "D":
            paths.append(ROOT / "bench" / "classifier.py")
    if agent in ("discovery", "compaction", "combined"):
        paths.append(ROOT / "bench" / "base.py")
        if agent == "combined":
            paths.extend(ROOT / "bench" / name for name in ("discovery.py", "compaction.py"))
    if not args.bash_only:
        skills.load()  # Fail on a malformed catalog before queuing trials.
        paths.append(skills.CATALOG)
        paths.extend(ROOT / "bench" / name for name in
                     ("skills.py", "exa.py", "local_online.py", "local_offline.py"))
    for folder in selected.values():
        paths.extend(sorted(folder.rglob("*")))
    for path in paths:
        if path.is_file() and "__pycache__" not in path.parts and not path.name.startswith("."):
            digest.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes() + b"\0")
    return {"fingerprint": digest.hexdigest(), "platform": sys.platform,
            "toolset": "bash" if args.bash_only else "skills",
            "max_turns": args.max_turns, "timeout": args.timeout, "seed": args.seed, "jobs": jobs}


def prompt_for(task, toolbox=None):
    online = task.parent.name == "online"
    network = ("Direct networking is disabled in bash and Python. curl, wget and urllib cannot download data. "
               "Only the provided tools can access the network. In bash, use fetch --list for pinned names "
               "and fetch --ensure NAME to save or repair a file. Use the filename, not a URL. "
               "A bare fetch prints data to stdout. Always save binary data to disk."
               if online else "No internet access. Direct networking is disabled. Work offline.")
    instructions = ""
    extra = ""
    if toolbox is not None:
        instructions = ("Call the provided functions directly using the tool interface with JSON arguments. "
                        "They are not shell commands or Python imports. Use bash to edit and test files. "
                        "Code in a text reply does not change the workspace.\n")
        spec = next(((name, s) for name, s in toolbox.specs.items() if s.get("task") == task.name), None)
        if spec:
            name, info = spec
            example = json.dumps(info['example'])
            if online:
                instructions += (f"First call the native tool {name} with {example}. It downloads the required "
                                 "files into this workspace. Check the files before using fetch as a fallback.\n")
            else:
                instructions += f"Use the native tool {name} with {example} to check your implementation.\n"
        if (task / "tools.md").exists():
            extra = "\n" + (task / "tools.md").read_text()
    return (instructions + "Work in the current directory. Each bash command starts there. Use relative "
            "paths for files. Python 3.12 and its standard library are available. " + network + "\n\n"
            + (task / "prompt.md").read_text() + extra
            + "\nWrite the solution in the workspace and run checks before your final reply.")


def trial(job, task, agent, api_key, plan, dest):
    start = time.monotonic()
    result = {**job, "started": datetime.now(timezone.utc).isoformat(),
              "status": "error", "passed": None, "commands": 0, "toolset": plan["toolset"],
              "tool_counts": {}, "tool_errors": 0, "checks": 0, "retries": 0, "classifier_errors": 0,
              "fold_tools": 0, "fold_fallbacks": 0, "original_chars": 0, "compact_chars": 0}
    usages, classifiers, folds = [], [], []
    dest.mkdir(parents=True, exist_ok=True)
    attempt = len(list(dest.glob("trace-*.jsonl"))) + 1
    result["attempt"] = attempt
    with (dest / f"trace-{attempt}.jsonl").open("x") as trace:
        def log(event):
            if event["kind"] == "tool":
                result["tool_errors"] += int(not event["ok"])
            elif event["kind"] == "classifier":
                classifiers.append(event.get("usage") or {})
                result["classifier_errors"] += int("error" in event)
            elif event["kind"] == "fold":
                folds.append(event.get("usage") or {})
            elif event["kind"] == "fold_result":
                result["fold_tools"] += 1
                result["fold_fallbacks"] += int(event["fallback"])
                result["original_chars"] += event["original_chars"]
                result["compact_chars"] += event["compact_chars"]
            elif event["kind"] == "retry":
                result["retries"] += 1
                if event.get("readonly") and event["name"] == "bash":
                    result["commands"] += 1
            elif event["kind"] == "check":
                result["checks"] += 1
            print(json.dumps({"elapsed_s": round(time.monotonic() - start, 4), **event}), file=trace, flush=True)

        def record(event):
            usages.append(event["usage"])
            for call in event["tool_calls"]:
                name = call["function"]["name"]
                result["tool_counts"][name] = result["tool_counts"].get(name, 0) + 1
            log({"kind": "assistant", **event})

        def bash(command):
            result["commands"] += 1
            log({"kind": "bash", "command": command})
            output = sandbox.bash(command, deadline)
            log({"kind": "result", "output": output})
            return output

        try:
            with tempfile.TemporaryDirectory() as work:
                sandbox = Sandbox(work, task)
                begin = time.monotonic()
                deadline = begin + plan["timeout"]
                toolbox = skills.Toolbox(sandbox, task, deadline, log) if plan["toolset"] == "skills" else None
                prompt = prompt_for(task, toolbox)
                log({"kind": "prompt", "text": prompt})
                try:
                    status = agent(prompt=prompt, model=job["model_id"], api_key=api_key,
                                   base_url=openrouter.BASE_URL, run_bash=bash, record=record,
                                   deadline=deadline, max_turns=plan["max_turns"], toolbox=toolbox)
                except TimeoutError:
                    if time.monotonic() < deadline:
                        raise
                    status = "timeout"
                finally:
                    result["agent_s"] = round(time.monotonic() - begin, 4)
                    result["fetched"] = sorted(sandbox.fetched)
                grade = sandbox.grade()
                log({"kind": "grade", **grade})
                result.update(status=status, passed=grade["passed"], tests=grade["counts"])
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}".replace(api_key, "[redacted]")[:1000]
            log({"kind": "error", "error": result["error"]})
    result["wall_s"] = round(time.monotonic() - start, 4)
    result["turns"] = len(usages)
    result["first_input_tokens"] = usages[0].get("input_tokens") if usages else None
    result["tool_calls"] = sum(result["tool_counts"].values())
    for kind, requests in (("classifier", classifiers), ("fold", folds)):
        result[kind + "_calls"] = len(requests)
        result.update({kind + "_" + k: sum_known(requests, k) if requests else 0 for k in METRICS})
    all_usage = usages + classifiers + folds
    result.update({k: sum_known(all_usage, k) for k in METRICS})
    total, cached = result["input_tokens"], result["cache_tokens"]
    result["uncached_input_tokens"] = total - cached if None not in (total, cached) else None
    write_json(dest / "result.json", result)
    return result


def verify(task):
    """Negative and positive controls use the same sandbox and grader as a trial."""
    for reference in (False, True):
        with tempfile.TemporaryDirectory() as root:
            sandbox = Sandbox(root, task, reference)
            if sandbox.sources:
                prepare = (task / "reference" / "prepare.sh").read_text()
                code, _, err = sandbox.execute(prepare, 90)
                if code or set(sandbox.sources) != sandbox.fetched:
                    raise RuntimeError(f"{task.name} fetch failed: {err}")
            grade = sandbox.grade()
            if grade["passed"] != reference or not grade["counts"]:
                raise RuntimeError(f"{task.name} unexpected grade, reference={reference}: {grade}")
    return grade["counts"]["tests"]


def run_batch(folder, plan, selected, agent, key, workers, retry_errors, unavailable=()):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manifest = folder / "plan.json"
        if manifest.exists() and json.loads(manifest.read_text()) != plan:
            raise ValueError("Batch configuration or code changed. Choose a new --batch name.")
        write_json(manifest, plan)
        pending = []
        for job in plan["jobs"]:
            if job["model_id"] in unavailable:
                continue
            final = folder / job["id"] / "result.json"
            if not final.exists() or (retry_errors and json.loads(final.read_text())["status"] == "error"):
                pending.append(job)
        print(f"{len(pending)} queued out of {len(plan['jobs'])} trials", flush=True)
        with ThreadPoolExecutor(workers) as pool:
            futures = [pool.submit(trial, j, selected[j["task"]], agent, key, plan, folder / j["id"])
                       for j in pending]
            try:
                for future in as_completed(futures):
                    result = future.result()
                    label = "pass" if result["passed"] else "fail"
                    print(result["id"], result["status"], result.get("error", label),
                          f"{result['wall_s']}s", flush=True)
            finally:
                for f in futures:
                    f.cancel()
