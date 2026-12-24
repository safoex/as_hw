"""Compare local benchmark batches without making any model calls."""
import argparse
import csv
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
from statistics import mean
import time

BATCHES = ("baseline", "discovery", "compaction", "combined")
POLICY_BATCHES = ("policy", "abc", "classified", "abd")
FOLD_BATCHES = ("fold", "abe")
METRICS = ("first_input_tokens", "input_tokens", "cache_tokens", "output_tokens", "agent_s", "cost_usd")
USAGE_METRICS = ("input_tokens", "cache_tokens", "output_tokens", "cost_usd")
POLICY_TOTALS = ("retries", "checks", "classifier_calls", *("classifier_" + m for m in USAGE_METRICS))
FOLD_TOTALS = ("fold_tools", "fold_fallbacks", "original_chars", "compact_chars",
               "fold_calls", *("fold_" + m for m in USAGE_METRICS))
EVENT_COUNTS = {"compaction": "compactions", "retry": "retries", "check": "checks"}


def _aggregate(values, fn=sum):
    values = list(values)
    return round(fn(values), 9) if values and None not in values else None


@lru_cache(maxsize=1024)
def _trace(path, stamp):
    """Cache only the summary. File identity, size and mtime invalidate it on changes."""
    turns, side = [], {"classifier": [], "fold": []}
    counts = dict(compactions=0, discovery_calls=0, retries=0, checks=0, partial=False,
                  fold_tools=0, fold_fallbacks=0, original_chars=0, compact_chars=0)
    with path.open("rb") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except ValueError:
                counts["partial"] = True
                continue
            kind = event.get("kind")
            if kind in EVENT_COUNTS:
                counts[EVENT_COUNTS[kind]] += 1
            elif kind in side:
                side[kind].append(event.get("usage") or {})
            elif kind == "fold_result":
                counts["fold_tools"] += 1
                counts["fold_fallbacks"] += int(event["fallback"])
                counts["original_chars"] += event["original_chars"]
                counts["compact_chars"] += event["compact_chars"]
            elif kind == "assistant":
                turns.append(event.get("usage") or {})
                counts["discovery_calls"] += sum(call["function"]["name"] == "get_tool_info"
                                                 for call in event.get("tool_calls") or [])
    counts["turns"] = len(turns)
    if turns:
        counts["first_input_tokens"] = turns[0].get("input_tokens")
    requests = list(turns)
    for kind, calls in side.items():
        counts[kind + "_calls"] = len(calls)
        for key in USAGE_METRICS:
            counts[kind + "_" + key] = _aggregate(c.get(key) for c in calls) if calls else 0
        requests.extend(calls)
    for key in USAGE_METRICS:
        counts[key] = _aggregate(r.get(key) for r in requests)
    counts["known_cost"] = _aggregate(r["cost_usd"] for r in requests if r.get("cost_usd") is not None)
    return counts


def _job(folder):
    """Only score the latest attempt, but account for usage in every attempt."""
    path = folder / "result.json"
    result = json.loads(path.read_text()) if path.exists() else {}
    finished = result.get("attempt", 1 if result else 0)
    traces = {int(m[1]): p for p in folder.glob("trace-*.jsonl")
              if (m := re.fullmatch(r"trace-(\d+)\.jsonl", p.name))}
    latest = max([finished, *traces])
    costs, incomplete = [], 0
    row = {"attempts": latest, "recorded": bool(result) and latest == finished, "passed": None}
    for number in range(1, latest + 1):
        counts = {}
        if number in traces:
            path = traces[number]
            stat = path.stat()
            counts = _trace(path, (stat.st_ino, stat.st_size, stat.st_mtime_ns))
        saved = result if number == finished else {}
        # Side requests are billable, but only main agent messages count as turns.
        complete = not counts.get("partial", True) and all(
            saved.get(k, counts[k]) == counts[k] for k in ("turns", "classifier_calls", "fold_calls"))
        # Saved totals include all side calls. A partial trace may still have known costs.
        if saved.get("cost_usd") is not None:
            costs.append(saved["cost_usd"])
        else:
            if counts.get("known_cost") is not None:
                costs.append(counts["known_cost"])
            incomplete += int(not complete or counts.get("cost_usd") is None)
        if number == latest and saved:
            row["status"] = saved.get("status", "finished")
            row["passed"] = saved.get("passed") if saved.get("status") != "error" else None
            for key in ("compactions", "discovery_calls", *POLICY_TOTALS, *FOLD_TOTALS, *METRICS):
                row[key] = saved.get(key, counts.get(key) if complete else None)
            if "tool_counts" in saved:
                row["discovery_calls"] = saved["tool_counts"].get("get_tool_info", 0)
    row["known_cost"] = round(sum(costs), 9) if costs else None
    row["incomplete_costs"] = incomplete
    return row


def _batch(folder):
    plan = folder / "plan.json"
    if not plan.exists():
        return None
    jobs = {}
    for job in json.loads(plan.read_text())["jobs"]:
        key = (job["model"], job.get("model_id"), job.get("suite"), job["task"], job["repeat"])
        if key in jobs:
            raise ValueError(f"Duplicate trial in {plan}: {key}")
        jobs[key] = _job(folder / job["id"])
    return jobs


def _means(rows):
    return {f"mean_{key}": _aggregate((r[key] for r in rows), mean) for key in METRICS}


def _summarize(variant, model, batch, baseline):
    selected = {k: v for k, v in (batch or {}).items() if model == "all" or k[0] == model}
    scored = {k: v for k, v in selected.items() if v["passed"] is not None}
    recorded = sum(r["recorded"] for r in selected.values())
    passed = sum(r["passed"] for r in scored.values())
    summary = {
        "variant": variant, "model": model, "planned": len(selected) if batch is not None else None,
        "tasks": len({k[3] for k in selected}), "repeats": len({k[4] for k in selected}),
        "recorded": recorded, "scored": len(scored), "passed": passed, "failed": len(scored) - passed,
        "errors": recorded - len(scored), "pass_pct": round(100 * passed / len(scored), 2) if scored else None,
        "length_stops": sum(r["status"] == "length" for r in scored.values()),
        "timeouts": sum(r["status"] == "timeout" for r in scored.values()),
        "attempts": sum(r["attempts"] for r in selected.values()),
        "open_attempts": sum(1 for r in selected.values() if r["attempts"] and not r["recorded"]),
        "known_attempt_cost_usd": _aggregate(r["known_cost"] for r in selected.values()
                                             if r["known_cost"] is not None),
        "incomplete_attempt_costs": sum(r["incomplete_costs"] for r in selected.values()),
        "scored_cost_usd": _aggregate(r["cost_usd"] for r in scored.values()),
        "cache_known_jobs": sum(r["cache_tokens"] is not None for r in scored.values()),
        "discovery_calls": _aggregate(r["discovery_calls"] for r in scored.values()),
        "compactions": _aggregate(r["compactions"] for r in scored.values()),
        **{key: _aggregate(r[key] for r in scored.values()) for key in (*POLICY_TOTALS, *FOLD_TOTALS)},
        **_means(scored.values()),
    }
    # Recompute the baseline for each variant's overlap. The sets may differ
    # substantially during a run or after transport failures.
    keys = [k for k in scored if k in baseline and baseline[k]["passed"] is not None]
    left = [baseline[k] for k in keys]
    right = [scored[k] for k in keys]
    if variant != "baseline":
        summary.update({
            "matched_jobs": len(keys),
            "baseline_passed": sum(r["passed"] for r in left),
            "matched_passed": sum(r["passed"] for r in right),
            "wins": sum(b["passed"] and not a["passed"] for a, b in zip(left, right)),
            "losses": sum(a["passed"] and not b["passed"] for a, b in zip(left, right)),
            **{"baseline_" + key: val for key, val in _means(left).items()},
            **{"matched_" + key: val for key, val in _means(right).items()},
        })
    return summary


def collect(root):
    batches = {name: _batch(root / name) for name in BATCHES}
    for name in (*POLICY_BATCHES, *FOLD_BATCHES):
        batch = _batch(root / name)
        if batch is not None:
            batches[name] = batch
    return [_summarize(name, model, batch, batches["baseline"] or {})
            for name, batch in batches.items()
            for model in ["all", *sorted({key[0] for key in batch or {}})]]


def _number(value, spec=",.0f"):
    return "—" if value is None else format(value, spec)


def _cost(row):
    value = _number(row["known_attempt_cost_usd"], ".5f")
    return value + ("†" if row["incomplete_attempt_costs"] else "")


def _scope(rows):
    parts = ["OpenRouter"]
    for key in ("tasks", "repeats"):
        counts = {r[key] for r in rows if r["model"] == "all" and r["planned"]}
        if len(counts) == 1:
            count = counts.pop()
            parts.append(f"{count} {key[:-1] if count == 1 else key}")
    return " · ".join(parts)


def markdown(rows):
    lines = [
        "# Agent benchmark",
        "",
        _scope(rows),
        "",
        "## All scored jobs",
        "",
        "Done includes infrastructure errors. Pass counts and means use only the latest scored attempts. "
        "First is the first prompt. Input includes cached tokens. Token counts, seconds and USD/job are means. "
        "Lookups and compactions are totals over scored jobs.",
        "",
        "| Variant | Model | Done/plan | Pass/scored | Fail | Err | First | Input | Cached | Output | Seconds | USD/job | Lookups | Compactions | Logged USD |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        counts = " | ".join(_number(row["mean_" + k]) for k in METRICS[:4])
        lines.append(
            f"| {row['variant']} | {row['model']} | {row['recorded']}/{_number(row['planned'])} "
            f"| {row['passed']}/{row['scored']} | {row['failed']} | {row['errors']} | {counts} "
            f"| {_number(row['mean_agent_s'], '.2f')} | {_number(row['mean_cost_usd'], '.5f')} "
            f"| {_number(row['discovery_calls'])} | {_number(row['compactions'])} | {_cost(row)} |"
        )
    lines += [
        "",
        "Logged USD sums reported model costs across all attempts, including retries, errors and work in progress. "
        "† marks incomplete cost data. A dash means unavailable. Missing cache data makes the mean unavailable.",
        "",
        "## Scored pairs against baseline",
        "",
        "Each pair has the same model, suite, task and repeat. Wins and losses count changes in test outcome. "
        "Each delta is the variant mean minus the baseline mean over those pairs.",
        "",
        "| Variant | Model | Pairs | Pass base → variant | Wins | Losses | Δ First | Δ Input | Δ Cached | Δ Output | Δ Seconds | Δ USD/job |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        if not row.get("matched_jobs"):
            continue
        deltas = []
        for key in METRICS:
            a, b = row["baseline_mean_" + key], row["matched_mean_" + key]
            fmt = {"agent_s": "+.2f", "cost_usd": "+.5f"}.get(key, "+,.0f")
            deltas.append(_number(None if None in (a, b) else b - a, fmt))
        lines.append(
            f"| {row['variant']} | {row['model']} | {row['matched_jobs']} "
            f"| {row['baseline_passed']} → {row['matched_passed']} | {row['wins']} | {row['losses']} "
            f"| {' | '.join(deltas)} |"
        )
    if not any(row.get("matched_jobs") for row in rows):
        lines.extend(["", "No scored pairs yet."])
    policies = [r for r in rows if r["variant"] in POLICY_BATCHES]
    if policies:
        lines += [
            "",
            "## Tool policy totals",
            "",
            "Policy and ABC use fixed rules. Classified and ABD classify each tool call with the model. "
            "These totals cover scored jobs. Classifier tokens and cost are included in overall usage.",
            "",
            "| Variant | Model | Retries | Checks | Classifier calls | Input | Cached | Output | USD |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in policies:
            totals = " | ".join(_number(row[k], ".6f" if k.endswith("_usd") else ",.0f") for k in POLICY_TOTALS)
            lines.append(f"| {row['variant']} | {row['model']} | {totals} |")
    folds = [r for r in rows if r["variant"] in FOLD_BATCHES]
    if folds:
        lines += [
            "",
            "## Tool output folding",
            "",
            "Totals cover scored trials. Character counts compare original tool results with the text returned "
            "to the agent. Overall usage already includes folding requests.",
            "",
            "| Variant | Model | Tools | Fallbacks | Original chars | Compact chars | Fold calls | Input | Cached | Output | USD |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in folds:
            totals = " | ".join(_number(row[k], ".6f" if k.endswith("_usd") else ",.0f") for k in FOLD_TOTALS)
            lines.append(f"| {row['variant']} | {row['model']} | {totals} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path(__file__).resolve().parents[1] / "results")
    parser.add_argument("--watch", type=int, default=0, metavar="SECONDS",
                        help="refresh reports until all batches finish")
    args = parser.parse_args(argv)
    while True:
        rows = collect(args.results)
        totals = [r for r in rows if r["model"] == "all"]
        complete = all(r["planned"] and r["recorded"] == r["planned"] for r in totals)
        refresh = max(10, args.watch) if args.watch and not complete else 0
        export(args.results, rows, refresh)
        if not refresh:
            return
        time.sleep(refresh)


def export(root, rows, refresh):
    page = Path(__file__).with_name("progress.html").read_text(encoding="utf-8")
    data = {"rows": rows, "scope": _scope(rows), "seconds": refresh, "updated": datetime.now(timezone.utc).isoformat()}
    root.mkdir(exist_ok=True, parents=True)
    tmp = root / ".comparison.html.tmp"
    tmp.write_text(page.replace("/*DATA*/", json.dumps(data).replace("<", r"\u003c")), encoding="utf-8")
    tmp.replace(root / "comparison.html")
    (root / "comparison.md").write_text(markdown(rows), encoding="utf-8")
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with (root / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        if row["model"] != "all":
            continue
        progress = (f"{row['recorded']}/{row['planned']} recorded, "
                    f"{row['passed']}/{row['scored']} passed, {row['errors']} errors, "
                    f"{row['attempts']} attempts, {_cost(row)} USD logged")
        print(f"{row['variant']:<12} {progress if row['planned'] is not None else 'no plan yet'}")


if __name__ == "__main__":
    main()
