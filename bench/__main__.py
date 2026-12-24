"""Command line entry point. Only the run command makes model calls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import sys
import tempfile

from . import openrouter, runner, skills
from .report import report
from .sandbox import Sandbox


def positive(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="./benchmark", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, description in [
        ("plan", "Show the matrix without credentials or network access"),
        ("check", "Check the sandbox and OpenRouter account catalog"),
        ("tools", "Probe the public APIs, search, task helpers and bash without model calls"),
        ("run", "Start or resume a paid benchmark batch"),
        ("verify", "Grade starters and reference solutions without model calls"),
        ("report", "Rebuild CSV and summary from recorded trials"),
    ]:
        cmd = commands.add_parser(action, help=description)
        if action == "tools":
            cmd.add_argument("--out", type=Path, default=runner.ROOT / "results" / "tool-check.json")
            cmd.add_argument("--workers", type=positive, default=4)
            continue
        if action in ("run", "report"):
            cmd.add_argument("--batch", required=True, help="directory name inside results/")
        if action == "report":
            continue
        cmd.add_argument("--suite", choices=["all", "online", "offline"], default="all")
        cmd.add_argument("--tasks", nargs="+", help="select task directory names")
        if action in ("verify", "run"):
            cmd.add_argument("--workers", type=positive, default=4)
        if action == "verify":
            continue
        cmd.add_argument("--agent", default="base", help="module in bench/ (default base)")
        cmd.add_argument("--bash-only", action="store_true", help="use the original single-tool prompt")
        cmd.add_argument("--models", nargs="+", help="aliases in models.json (default all)")
        cmd.add_argument("--repeats", type=positive, default=3)
        cmd.add_argument("--seed", type=int, default=42, help="trial ordering seed")
        cmd.add_argument("--max-turns", type=positive, default=1000)
        cmd.add_argument("--timeout", type=positive, default=900, help="agent seconds per trial")
        if action == "plan":
            cmd.add_argument("--out", type=Path, help="also save the full JSON plan")
        else:
            cmd.add_argument("--key-file", type=Path, help="dotenv file with OPENROUTER_API_KEY")
        if action == "run":
            cmd.add_argument("--skip-unavailable", action="store_true",
                             help="keep unavailable models pending and run the others")
            cmd.add_argument("--retry-errors", action="store_true", help="also repeat API or setup errors")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.action == "tools":
        check = skills.check_tools(runner.tasks(), args.workers)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        runner.write_json(args.out, check)
        results = check["tools"]
        for name, row in results.items():
            print(f"{name:<22} {row['seconds']:>6.2f}s  {row.get('error', 'ok')}")
        print(f"{sum(x['ok'] for x in results.values())}/{len(results)} available, saved to {args.out}")
        return 0
    if args.action in ("report", "run"):
        if not re.fullmatch(r"[a-zA-Z0-9][\w.-]*", args.batch):
            raise ValueError("Invalid batch name")
        folder = runner.ROOT / "results" / args.batch
        if args.action == "report":
            report(folder)
            return 0
    selected = runner.tasks(args.suite, args.tasks)
    if args.action == "verify":
        with ThreadPoolExecutor(args.workers) as pool:
            counts = list(pool.map(runner.verify, selected.values()))
        for task, count in zip(selected, counts):
            print(f"{task:<14} starter rejected, reference passed {count} tests")
        print(f"{len(counts)} tasks verified, {sum(counts)} tests")
        return 0
    agent = runner.load_agent(args.agent)
    plan = runner.make_plan(args, selected)
    ids = list(dict.fromkeys(job["model_id"] for job in plan["jobs"]))
    print(f"{args.agent}   {len(ids)} models × {args.repeats} repeats × {len(selected)} tasks "
          f"= {len(plan['jobs'])} trials", flush=True)
    if args.action == "plan":
        if not args.bash_only:
            guide, specs = skills.load()
            print(f"SKILLS.md   {len(guide):,} characters   {len(specs)} skills + bash")
        print("\n".join(ids))
        print(", ".join(selected))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            runner.write_json(args.out, plan)
        return 0

    key = openrouter.read_key(args.key_file)
    with tempfile.TemporaryDirectory() as root:
        sandbox = Sandbox(root, next(iter(selected.values())))
        code, _, err = sandbox.execute(
            "test ! -r ../tests/grade.py && test -z \"$OPENROUTER_API_KEY\" && "
            "python -c 'import hashlib, sqlite3, sys; assert sys.version_info[:2] == (3, 12)'", 10)
        if code:
            raise RuntimeError(f"Sandbox preflight failed ({code}): {err}")
    issues = openrouter.check_models(ids, key)
    if issues:
        for model, reason in issues.items():
            print(f"{model} {reason}", file=sys.stderr)
        if args.action != "run" or not args.skip_unavailable or len(issues) == len(ids):
            raise RuntimeError("No completions requested. Select available models with --models.")
        print("Leaving unavailable models pending.", flush=True)
    else:
        print("Sandbox and OpenRouter model checks passed.", flush=True)
    if args.action == "run":
        runner.run_batch(folder, plan, selected, agent, key, args.workers, args.retry_errors, issues)
        summary = report(folder)
        return int(any(row["errors"] for row in summary["by_model"].values()))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(str(exc))
