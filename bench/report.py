"""CSV export and model / task aggregates. A missing count never means zero."""
import csv
from collections import Counter, defaultdict
import json
from statistics import mean

from .runner import METRICS, sum_known, write_json

POLICY_FIELDS = ("retries", "checks", "classifier_calls", "classifier_errors",
                 *("classifier_" + k for k in METRICS),
                 "fold_calls", "fold_tools", "fold_fallbacks", "original_chars", "compact_chars",
                 *("fold_" + k for k in METRICS))


def aggregate(rows):
    scored = [row for row in rows if row["passed"] is not None]
    passed = sum(row["passed"] for row in scored)
    calls = Counter()
    for row in rows:
        calls.update(row.get("tool_counts", {}))
    initial = [r["first_input_tokens"] for r in rows if r.get("first_input_tokens") is not None]
    return {
        "runs": len(rows), "errors": len(rows) - len(scored), "passed": passed,
        "success_rate": passed / len(scored) if scored else None,
        "mean_agent_s": round(mean(r["agent_s"] for r in scored), 3) if scored else None,
        "wall_s": round(sum(r["wall_s"] for r in rows), 3),
        "mean_first_input_tokens": round(mean(initial), 1) if initial else None,
        "tool_counts": dict(calls), "tool_errors": sum(r.get("tool_errors", 0) for r in rows),
        "uncached_input_tokens": sum_known(rows, "uncached_input_tokens"),
        **{k: sum_known(rows, k) for k in METRICS},
        **{k: sum_known(rows, k) for k in POLICY_FIELDS},
    }


def report(folder):
    manifest = json.loads((folder / "plan.json").read_text())
    rows, models, tasks = [], defaultdict(list), defaultdict(list)
    for job in manifest["jobs"]:
        path = folder / job["id"] / "result.json"
        if not path.exists():
            continue
        row = json.loads(path.read_text())
        rows.append(row)
        models[job["model"]].append(row)
        tasks[job["model"] + "/" + job["task"]].append(row)
    result = {"agent": manifest["jobs"][0]["agent"], "toolset": manifest.get("toolset", "bash"),
              "planned": len(manifest["jobs"]),
              "recorded": len(rows), "by_model": {k: aggregate(v) for k, v in sorted(models.items())},
              "by_model_task": {k: aggregate(v) for k, v in sorted(tasks.items())}}
    write_json(folder / "summary.json", result)
    columns = ["id", "agent", "toolset", "model", "model_id", "suite", "task", "repeat", "attempt", "started",
               "tool_calls", "tool_errors", "first_input_tokens",
               "status", "passed", "turns", "commands", "agent_s", "wall_s", *METRICS, "uncached_input_tokens", "error"]
    columns.extend(POLICY_FIELDS)
    if "spacing_s" in manifest:
        columns.extend(["request_attempts", "pacing_s", "active_s"])
    with (folder / "runs.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{folder.name} ({result['agent']})   {len(rows)}/{result['planned']} recorded")
    print("model           pass/scored   errors   mean_s     input    cached    output")
    for model, agg in result["by_model"].items():
        values = [agg[k] if agg[k] is not None else "?" for k in
                  ("mean_agent_s", "input_tokens", "cache_tokens", "output_tokens")]
        print(f"{model:<16}{agg['passed']:>4}/{agg['runs'] - agg['errors']:<6}{agg['errors']:>8}"
              + "".join(f"{v:>10}" for v in values))
    return result
