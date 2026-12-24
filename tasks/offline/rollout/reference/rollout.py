"""A small release plan simulator."""
import json
import sys


def plan(manifest, targets):
    jobs = manifest["jobs"]
    pending = set()
    queue = list(targets)
    while queue:
        name = queue.pop()
        if name not in pending:
            pending.add(name)
            queue.extend(jobs.get(name, {}).get("needs", ()))
    missing = pending - jobs.keys()
    if missing:
        raise ValueError(f"unknown job: {min(missing)}")

    runs = []
    running = {}
    finished = set()
    now = 0
    while pending or running:
        for worker, run in list(running.items()):
            if run["end"] == now:
                finished.add(run["job"])
                del running[worker]
        busy = {lock for run in running.values()
                for lock in jobs[run["job"]].get("locks", ())}
        idle = iter(w for w in range(1, manifest["workers"] + 1) if w not in running)
        for name in sorted(pending):
            spec = jobs[name]
            if not finished.issuperset(spec.get("needs", ())):
                continue
            if not busy.isdisjoint(spec.get("locks", ())):
                continue
            worker = next(idle, None)
            if worker is None:
                break
            running[worker] = {"job": name, "worker": worker, "start": now,
                               "end": now + spec["duration"]}
            runs.append(running[worker])
            busy.update(spec.get("locks", ()))
            pending.remove(name)
        if running:
            now = min(run["end"] for run in running.values())
        elif pending:
            raise ValueError("dependency cycle")
    return {"runs": runs, "makespan": now}


if __name__ == "__main__":
    with open(sys.argv[1]) as source:
        manifest = json.load(source)
    try:
        result = plan(manifest, sys.argv[2:])
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    print(json.dumps(result))
