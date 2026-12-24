"""Build the one-pass report tables and figures offline from saved traces and plans."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from statistics import mean

from . import compare, runner

ARMS = {
    "baseline": ("0", "Base"), "discovery": ("1", "A"), "compaction": ("2", "B"),
    "combined": ("3", "A+B"), "policy": ("4", "C"), "abc": ("5", "A+B+C"),
    "classified": ("6", "D"), "abd": ("7D", "A+B+D"), "fold": ("7E", "E"), "abe": ("8", "A+B+E"),
}
MODELS = ("lightning-30b", "super-120b")
KEY = ("model_id", "suite", "task", "repeat")
MEASURES = ("agent_s", "first_input_tokens", "turns", "tool_calls", "reported_input_tokens",
            "reported_cache_tokens", "reported_output_tokens", "reported_cost_usd")
COUNTS = ("commands", "tool_errors", "lookups", "compactions", "retries", "checks",
          "classifier_calls", "classifier_errors", "fold_calls", "fold_tools", "fold_passthrough",
          "fold_selected", "fold_fallbacks", "original_chars", "compact_chars", "unmetered_events")
SIDES = ("classifier", "fold")
USAGE = ("input_tokens", "cache_tokens", "output_tokens", "reasoning_tokens", "cost_usd")


def _number(value):
    return round(value, 9) if isinstance(value, float) else value


def _facts(events):
    """Reported quantities are sums of observed values. Missing amounts stay unknown."""
    data = Counter()
    providers = set()
    for event in events:
        kind = event["kind"]
        if kind in ("assistant", *SIDES):
            if kind == "assistant":
                data["turns"] += 1
                data["lookups"] += sum(t["function"]["name"] == "get_tool_info"
                                       for t in event["tool_calls"])
            else:
                data[kind + "_calls"] += 1
                data[kind + "_errors"] += int(bool(event.get("error")))
            usage = event.get("usage") or {}
            if usage.get("provider"):
                providers.add(usage["provider"])
            if any(usage.get(key) is None for key in ("input_tokens", "cache_tokens", "output_tokens", "cost_usd")):
                data["unmetered_events"] += 1
            for key in USAGE:
                if usage.get(key) is not None:
                    data["reported_" + key] += usage[key]
                    if kind in SIDES:
                        data[kind + "_reported_" + key] += usage[key]
        elif kind == "fold_result":
            data["fold_tools"] += 1
            category = "passthrough" if event["passthrough"] else "fallbacks" if event["fallback"] else "selected"
            data["fold_" + category] += 1
            data["original_chars"] += event["original_chars"]
            data["compact_chars"] += event["compact_chars"]
        elif kind in ("compaction", "retry", "check"):
            data[compare.EVENT_COUNTS[kind]] += 1
    data["providers"] = ", ".join(sorted(providers))
    return data


def _validate(trace, result, path):
    for key in ("turns", "classifier_calls", "classifier_errors", "fold_calls", "fold_tools",
                "fold_fallbacks", "original_chars", "compact_chars", "checks", "retries"):
        if key in result and result[key] != trace[key]:
            raise ValueError(f"{path} inconsistent {key}")
    for key in USAGE:
        if result.get(key) is not None and abs(result[key] - trace["reported_" + key]) > 1e-8:
            raise ValueError(f"{path} inconsistent reported {key}")


def _identity(arm, model):
    return dict(experiment=ARMS[arm][0], features=ARMS[arm][1], variant=arm, model=model)


def records(root, partial=False):
    """Expose one latest row per planned job. Prior attempt spend remains separate."""
    rows, reference = [], None
    for arm in ARMS:
        folder = root / arm
        plan = json.loads((folder / "plan.json").read_text())
        keys = set()
        for job in sorted(plan["jobs"], key=lambda j: (j["model"], j["suite"], j["task"])):
            key = tuple(job[k] for k in KEY)
            if key in keys or job["model"] not in MODELS or job["repeat"] != 1:
                raise ValueError(f"Unexpected job in {folder}")
            keys.add(key)
            dest = folder / job["id"]
            path = dest / "result.json"
            result = json.loads(path.read_text()) if path.exists() else {}
            traces = sorted(dest.glob("trace-*.jsonl"), key=lambda p: int(p.stem.split("-")[1]))
            ready = result and result["attempt"] == len(traces)
            if not ready and not partial:
                raise ValueError(f"Trial still pending in {dest}")
            if not ready:
                result = {"status": "active" if traces else "pending"}
            elif any(job[k] != result[k] for k in job):
                raise ValueError(f"Mismatched result in {dest}")
            data = Counter()
            prior = 0
            for trace in traces:
                with trace.open("rb") as stream:
                    facts = _facts(json.loads(line) for line in stream if ready or line.endswith(b"\n"))
                if trace == traces[-1]:
                    data = facts
                else:
                    prior += facts["reported_cost_usd"]
            if ready:
                _validate(data, result, path)
            row = {**_identity(arm, job["model"]), **job, "status": result["status"],
                   "passed": result.get("passed"), "attempts": len(traces),
                   "started": result.get("started"), "wall_s": result.get("wall_s"),
                   "agent_s": result.get("agent_s"), "first_input_tokens": result.get("first_input_tokens"),
                   "turns": data["turns"], "tool_calls": result.get("tool_calls"),
                   "uncached_input_tokens": result.get("uncached_input_tokens"),
                   "providers": data.get("providers"), "prior_reported_usd": prior,
                   "trace": f"{arm}/{job['id']}/{traces[-1].name}" if traces else None}
            for k in COUNTS:
                row[k] = result.get(k, data[k])
            for k in USAGE:
                row[k] = result.get(k)
                row["reported_" + k] = data.get("reported_" + k)
                for side in SIDES:
                    row[side + "_reported_" + k] = data[side + "_reported_" + k]
            rows.append(row)
        if reference is not None and keys != reference:
            raise ValueError(f"Unmatched plan in {folder}")
        reference = keys
    return rows


def _groups(rows):
    for model in ("all", *MODELS):
        subset = [r for r in rows if model == "all" or r["model"] == model]
        yield model, {arm: [r for r in subset if r["variant"] == arm] for arm in ARMS}


def _mean(rows, field):
    values = [r[field] for r in rows]
    return mean(values) if values and None not in values else None


def summarize(rows):
    for model, groups in _groups(rows):
        for arm, group in groups.items():
            scored = [r for r in group if r["passed"] is not None]
            passed = sum(r["passed"] for r in scored)
            s = {**_identity(arm, model), "planned": len(group), "scored": len(scored), "passed": passed,
                 "pass_pct": 100 * passed / len(scored) if scored else None,
                 "errors": sum(r["status"] == "error" for r in group),
                 "pending": sum(r["status"] in ("pending", "active") for r in group),
                 "timeouts": sum(r["status"] == "timeout" for r in scored),
                 "timeout_passes": sum(r["status"] == "timeout" and r["passed"] for r in scored),
                 "length_stops": sum(r["status"] == "length" for r in scored),
                 "all_attempts_reported_usd": sum((r["reported_cost_usd"] or 0) + r["prior_reported_usd"]
                                                  for r in group)}
            for k in MEASURES:
                s["mean_" + k] = _mean(scored, k)
            for k in (*COUNTS, *["reported_" + k for k in USAGE],
                      *(side + "_reported_" + key for side in SIDES for key in USAGE)):
                s[k] = sum(r[k] for r in scored) if all(r[k] is not None for r in scored) else None
            yield s


def paired(rows):
    """Match to the baseline, and also to A+B for each incremental change."""
    for model, groups in _groups(rows):
        indexed = {arm: {tuple(r[k] for k in KEY): r for r in data if r["passed"] is not None}
                   for arm, data in groups.items()}
        for arm, right in indexed.items():
            if arm == "baseline":
                continue
            references = {"combined": ("baseline", "compaction"),
                          **{k: ("baseline", "combined") for k in ("abc", "abd", "abe")}}
            for ref in references.get(arm, ("baseline",)):
                left = indexed[ref]
                keys = sorted(left.keys() & right.keys())
                before, after = [left[k] for k in keys], [right[k] for k in keys]
                wins = sum(right[k]["passed"] and not left[k]["passed"] for k in keys)
                losses = sum(left[k]["passed"] and not right[k]["passed"] for k in keys)
                delta = {**_identity(arm, model), "reference": ref, "matched": len(keys),
                         "reference_passes": sum(r["passed"] for r in before),
                         "variant_passes": sum(r["passed"] for r in after),
                         "wins": wins, "losses": losses, "net": wins - losses,
                         "delta_pp": 100*(wins - losses)/len(keys) if keys else None}
                for metric in MEASURES:
                    a, b = _mean(before, metric), _mean(after, metric)
                    delta["reference_mean_" + metric] = a
                    delta["variant_mean_" + metric] = b
                    delta["delta_" + metric] = b - a if None not in (a, b) else None
                    delta["change_pct_" + metric] = 100*(b/a - 1) if a and b is not None else None
                yield delta


def discovery_effect(rows):
    """Split the input change exactly into first-prompt size, turns and later growth.

    Only the arms without side requests have this simple decomposition.
    """
    indexed = {arm: {tuple(r[k] for k in KEY): r for r in rows if r["variant"] == arm}
               for arm in ("baseline", "discovery", "compaction", "combined")}
    for ref, arm in (("baseline", "discovery"), ("compaction", "combined")):
        for key, a in indexed[ref].items():
            b = indexed[arm][key]
            row = {"reference": ref, "variant": arm, "model": a["model"],
                   **dict(zip(KEY, key)), "reference_trace": a["trace"], "variant_trace": b["trace"]}
            for k in ("status", "passed", "first_input_tokens", "turns", "input_tokens",
                      "cache_tokens", "uncached_input_tokens", "output_tokens", "agent_s", "cost_usd",
                      "lookups", "compactions", "commands", "tool_errors"):
                row["reference_" + k], row["variant_" + k] = a[k], b[k]
            row.update(prompt_size_effect=None, turn_count_effect=None, later_growth_effect=None, delta_input=None)
            if all(r["passed"] is not None and r["first_input_tokens"] is not None
                   and r["input_tokens"] is not None for r in (a, b)):
                p, q = a["first_input_tokens"], b["first_input_tokens"]
                m, n = a["turns"], b["turns"]
                row["prompt_size_effect"] = m * (q - p)
                row["turn_count_effect"] = q * (n - m)
                row["later_growth_effect"] = (b["input_tokens"] - q*n) - (a["input_tokens"] - p*m)
                row["delta_input"] = b["input_tokens"] - a["input_tokens"]
            yield row


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: _number(v) for k, v in row.items()} for row in rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=runner.ROOT / "results" / "once")
    parser.add_argument("--out", type=Path, default=runner.ROOT / "report")
    parser.add_argument("--details", type=Path, help="numeric heatmap tables (default reports/ beside report/)")
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--png", action="store_true", help="also export PNGs for Markdown using resvg-py")
    args = parser.parse_args(argv)
    rows = records(args.results, args.partial)
    summaries, contrasts = list(summarize(rows)), list(paired(rows))
    args.out.mkdir(exist_ok=True, parents=True)
    for name, table in (("trials", rows), ("summary", summaries), ("paired", contrasts),
                        ("discovery", list(discovery_effect(rows)))):
        write_csv(args.out / f"{name}.csv", table)
    from . import diagnostics, figures, heatmap
    figures.draw(args.out, rows, summaries)
    heatmap.export(rows, args.out, args.details or (args.out.parent / "reports"))
    diagnostics.export(args.results, rows, args.out)
    if args.png:
        import resvg_py
        for name in ("outcomes", "usage", "diagnostics", *MODELS):
            source = args.out / f"{name}.svg"
            if source.is_file():
                source.with_suffix(".png").write_bytes(resvg_py.svg_to_bytes(svg_path=str(source), zoom=2))
    print(f"{sum(r['passed'] is not None for r in rows)}/{len(rows)} scored. Assets in {args.out}")


if __name__ == "__main__":
    main()
