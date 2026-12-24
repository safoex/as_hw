"""Compare two revised Lightning repeats with the original trials, entirely offline."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from . import archive, diagnostics, figures, paid, skills, study

ARMS = ("baseline", "combined")
MODEL = "lightning-30b"
MEASURES = ("input_tokens", "cache_tokens", "uncached_input_tokens", "output_tokens",
            "turns", "agent_s", "cost_usd")


def load_trials(path, phase):
    inspectors = {s["task"]: name for name, s in skills.load()[1].items() if s["kind"] == "online"}
    rows = []
    with ZipFile(path) as z:
        manifest = json.loads(z.read("manifest.json"))
        archive.verify(path, manifest)
        for arm in ARMS:
            plan = json.loads(z.read(f"{arm}/plan.json"))
            if plan["timeout"] != paid.TIMEOUT or plan["reasoning"] != {"enabled": False}:
                raise ValueError(f"{path}: incomparable settings")
            for job in plan["jobs"]:
                if job["model"] != MODEL:
                    continue
                folder = f"{arm}/{job['id']}"
                r = json.loads(z.read(f"{folder}/result.json"))
                if (r["model_id"] != paid.MODELS[MODEL] or r["passed"] is None
                        or any(r[k] != v for k, v in job.items())):
                    raise ValueError(f"Unmatched or ungraded trial in {path} at {folder}")
                trace = f"{folder}/trace-{r['attempt']}.jsonl"
                events = [json.loads(line) for line in z.read(trace).splitlines()]
                facts = study._facts(events)
                study._validate(facts, r, trace)
                record = {**r, **study._identity(arm, MODEL), "trace": trace}
                inspector = inspectors.get(r["task"])
                audit = diagnostics.inspect_trial(record, events, inspector, plan["timeout"])
                if not audit["dispatch_matches"] or facts["unmetered_events"]:
                    raise ValueError(f"Check dispatch and token accounting for {trace}")
                warnings = [e for e in events if e["kind"] == "loop" and e["action"] == "warn"]
                blocked = sum(len(e["tool_call_ids"]) for e in events if e["kind"] == "loop"
                              and e["action"] in ("block", "stop"))
                first = next(e for e in events if e["kind"] == "assistant")
                first_inspector = any(c["function"]["name"] == inspector for c in first["tool_calls"])
                rows.append(dict(phase=phase, repeat=r["repeat"], **audit,
                                 **{key: r[key] for key in (*MEASURES, "started", "wall_s", "attempt")},
                                 provider=facts["providers"], first_inspector=first_inspector if inspector else None,
                                 loop_warnings=len(warnings), blocked_calls=blocked))
    expected = Counter((arm, task, rep) for arm in ARMS for task, _ in figures.TASKS
                       for rep in ((1,) if phase == "original" else (1, 2)))
    if Counter((r["variant"], r["task"], r["repeat"]) for r in rows) != expected:
        raise ValueError(f"Unexpected comparison matrix in {path}")
    return sorted(rows, key=lambda x: (x["variant"], x["suite"], x["task"], x["repeat"]))


def summarize(rows):
    for arm in (*ARMS, "both"):
        for phase in ("original", "revised"):
            group = [r for r in rows if r["phase"] == phase and (arm == "both" or r["variant"] == arm)]
            online = [r for r in group if r["suite"] == "online"]
            counted = [r for r in group if r["methods_ok"] is not None]
            yield {
                "variant": arm, "phase": phase, "trials": len(group),
                "passed": sum(r["passed"] for r in group),
                "tasks_passed_at_least_once": len({(r["variant"], r["task"]) for r in group if r["passed"]}),
                "methods_ok": sum(r["methods_ok"] for r in counted),
                "methods_run": sum(r["methods_run"] for r in counted),
                "online_trials": len(online),
                **{k: sum(r[k] for r in online) for k in ("first_inspector", "used_inspector", "fetch_url",
                                                          "missing_source")},
                **{k: sum(r["status"] == k for r in group) for k in ("timeout", "length", "loop")},
                "trials_warned": sum(bool(r["loop_warnings"]) for r in group),
                "blocked_calls": sum(r["blocked_calls"] for r in group),
                "repeated_5x": sum(r["max_identical_calls"] >= 5 for r in group),
                **{"mean_" + k: mean(r[k] for r in group) for k in MEASURES},
                "total_cost_usd": sum(r["cost_usd"] for r in group),
            }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=paid.ROOT.with_name("lightning-rerun"))
    parser.add_argument("--original", type=Path, default=archive.ROOT / "report" / "traces.zip")
    parser.add_argument("--out", type=Path, default=archive.ROOT / "report" / "lightning-rerun")
    parser.add_argument("--from-archive", action="store_true", help="reuse the published rerun ZIP")
    parser.add_argument("--png", action="store_true")
    args = parser.parse_args(argv)
    path = args.out / "traces.zip"
    if path.resolve() == args.original.resolve():
        parser.error("Choose a separate output directory for the rerun")
    if not args.from_archive:
        archive.create_archive(args.results, path, portable=True, lightning_rerun=True)
    rows = load_trials(args.original, "original") + load_trials(path, "revised")
    study.write_csv(args.out / "trials.csv", rows)
    study.write_csv(args.out / "summary.csv", list(summarize(rows)))
    from . import rerun_plot
    svg = args.out / "comparison.svg"
    rerun_plot.draw(svg, rows)
    if args.png:
        import resvg_py
        svg.with_suffix(".png").write_bytes(resvg_py.svg_to_bytes(svg_path=str(svg), zoom=2))
    print(f"{len(rows)} Lightning trials compared in {args.out}")


if __name__ == "__main__":
    main()
