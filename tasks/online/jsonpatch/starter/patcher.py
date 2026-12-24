"""Apply JSON Patch and report conformance against JSON test files."""
import json
import sys


def apply(doc, patch):
    if patch:
        raise ValueError("unimplemented")
    return doc


def run(cases):
    raise NotImplementedError


if __name__ == "__main__":
    reports = []
    for path in sys.argv[1:]:
        with open(path, encoding="utf-8") as source:
            reports.append(run(json.load(source)))
    print(json.dumps(reports))
