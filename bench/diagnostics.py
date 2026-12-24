"""Audit native tool dispatch and partial progress from recorded trials, without executing calls."""
from collections import Counter
import json
import re

from . import figures, skills, study

# unittest can print one header more than once for failed subtests. Count distinct methods.
_METHOD = re.compile(r"^(test_\w+ \([^)]+\)) \.\.\. (.*)$", re.MULTILINE)
_FETCH_URL = re.compile(r"""\bfetch\s+['"]?https?://""")


def inspect_trial(row, events, inspector, timeout):
    requested, executed = [], []
    blocked = {(e["turn"], call_id) for e in events
               if e["kind"] == "loop" and e["action"] in ("block", "stop")
               for call_id in e["tool_call_ids"]}
    dispatchable = []
    late = retries = replies = invalid = 0
    retry = False
    grade = None
    for event in events:
        kind = event["kind"]
        if kind == "assistant":
            for call in event["tool_calls"]:
                fn = call["function"]
                try:
                    args = json.loads(fn["arguments"])
                    if not isinstance(args, dict):
                        raise ValueError
                except (ValueError, TypeError):
                    invalid += 1
                    continue
                requested.append((fn["name"], args))
                if (event.get("turn"), call.get("id")) not in blocked:
                    dispatchable.append(requested[-1])
            # The runner starts its trace clock just before setting the agent deadline.
            # Only exclude a final, undispatched suffix on a timed-out turn.
            if row["status"] == "timeout" and event["elapsed_s"] >= timeout:
                late = len(event["tool_calls"])
        elif kind == "retry":
            retries += 1
            # A read-only Bash retry logs a result without another "bash" event.
            retry = not event.get("readonly")
        elif kind in ("bash", "tool"):
            if not retry:
                executed.append(("bash", {"command": event["command"]}) if kind == "bash"
                                else (event["name"], event["args"]))
            retry = False
        elif kind == "grade":
            grade = event
        if kind in ("result", "tool"):
            replies += 1

    gap = len(dispatchable) - len(executed)
    expired = gap if 0 < gap <= late else 0
    matched = (not invalid and dispatchable[:len(dispatchable)-expired] == executed
               and len(executed) + retries == replies)
    counts = grade["counts"]
    verdict = (grade["exit_code"] == 0 and bool(counts) and counts["tests"] > 0
               and not any(counts[k] for k in ("errors", "failures", "skipped"))
               and not grade["missing_sources"])
    if verdict != grade["passed"] or verdict != row["passed"]:
        raise ValueError(f"Inconsistent grade in {row['trace']}")
    methods = _METHOD.findall(grade["log"])
    n = counts.get("tests")
    ok = len({name for name, result in methods if result == "ok"})
    if n is None or len({name for name, _ in methods}) != n:
        ok = None  # No aggregate guess from subtest failures or incomplete logs.
    calls = Counter((name, json.dumps(args, sort_keys=True)) for name, args in requested)
    return {
        **{k: row[k] for k in ("experiment", "variant", "model", "suite", "task", "status", "passed")},
        "native_calls": len(requested) + invalid, "invalid_arguments": invalid,
        "bash_calls": sum(name == "bash" for name, _ in requested),
        "dispatched": len(executed), "expired": expired, "retries": retries,
        "tool_results": replies, "dispatch_matches": matched,
        "max_identical_calls": max(calls.values(), default=0),
        "used_inspector": any(name == inspector for name, _ in executed) if inspector else None,
        "fetch_url": any(_FETCH_URL.search(args.get("command", "")) for name, args in executed
                         if name == "bash") if inspector else None,
        "missing_source": bool(grade["missing_sources"]) if inspector else None,
        "grade_exit": grade["exit_code"], "methods_ok": ok, "methods_run": n,
        "trace": row["trace"],
    }


def export(root, rows, out):
    inspectors = {s["task"]: name for name, s in skills.load()[1].items() if s["kind"] == "online"}
    limits = {arm: json.loads((root / arm / "plan.json").read_text())["timeout"] for arm in study.ARMS}
    audit = []
    for row in rows:
        if row["passed"] is None:
            continue
        events = [json.loads(line) for line in (root / row["trace"]).read_text().splitlines()]
        if not events or events[-1]["kind"] != "grade":
            raise ValueError(f"Missing grade in {row['trace']}")
        audit.append(inspect_trial(row, events, inspectors.get(row["task"]), limits[row["variant"]]))
    if audit:
        study.write_csv(out / "diagnostics.csv", audit)
        draw(out / "diagnostics.svg", audit)


def draw(path, rows):
    """Two side-by-side comparisons, each bar using its own labeled denominator."""
    g = figures.Chart(578, "Test results and tool use by model",
                      "Hidden test methods passed by task and tool-use patterns by model. "
                      "Counts for source access cover online tasks only.")
    colors = ("#8d4a9b", "#087962")
    for x, name, color in zip((705, 955), ("Lightning 30B", "Super VL 120B"), colors):
        g.rect(x, 24, 22, 14, color, 3)
        g.text(x+33, 38, name, 20, color, True)
    g.rect(26, 64, 1188, 1, figures.LINE)
    g.text(26, 100, "Hidden test methods passed", 22, bold=True)
    g.text(618, 100, "Trials with each outcome", 22, bold=True)
    g.rect(580, 83, 1, 415, figures.LINE)
    groups = [[r for r in rows if r["model"] == model] for model in study.MODELS]

    def bars(x, y, width, pairs):
        for i, (n, d) in enumerate(pairs):
            top = y+17*i
            g.rect(x, top, width, 11, figures.LINE, 2)
            if n:
                g.rect(x, top, width*n/d, 11, colors[i], 2)
            g.text(x+width+12, top+11, f"{n}/{d}" if d else "—", 16, colors[i], True)

    for idx, (task, name) in enumerate(figures.TASKS):
        y = 124+38*idx
        g.text(26, y+20, name, 18, bold=True)
        counts = []
        for group in groups:
            samples = [r for r in group if r["task"] == task and r["methods_ok"] is not None]
            counts.append((sum(r["methods_ok"] for r in samples), sum(r["methods_run"] for r in samples)))
        bars(157, y, 317, counts)

    signals = (
        ("Reached time limit", lambda r: r["status"] == "timeout"),
        ("Reached output limit", lambda r: r["status"] == "length"),
        ("Same call 5+ times", lambda r: r["max_identical_calls"] >= 5),
        ("One test short", lambda r: r["methods_ok"] is not None and r["methods_ok"] == r["methods_run"] - 1),
        ("Used task inspector", lambda r: r["used_inspector"]),
        ("Tried fetch with URL", lambda r: r["fetch_url"]),
        ("Missing downloads", lambda r: r["missing_source"]),
    )
    for idx, (name, measure) in enumerate(signals):
        y = 124+50*idx+(45 if idx >= 4 else 0)
        g.text(618, y+20, name, 18, bold=True)
        counts = []
        for group in groups:
            values = [v for v in map(measure, group) if v is not None]
            counts.append((sum(values), len(values)))
        bars(826, y, 299, counts)
    g.text(618, 348, "Online tasks only", 19, figures.SOFT, True)
    g.rect(26, 515, 1188, 1, figures.LINE)
    g.text(26, 551, "Partial results are diagnostic only. Missing grader logs are excluded from method counts. Trial outcomes can overlap.",
           18, figures.SOFT)
    g.write(path)
