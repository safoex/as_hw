"""A small release plan simulator."""
import json
import sys


def plan(manifest, targets):
    runs = []
    now = 0
    for name, spec in manifest["jobs"].items():
        if name in targets:
            end = now + spec["duration"]
            runs.append({"job": name, "worker": 1, "start": now, "end": end})
            now = end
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
