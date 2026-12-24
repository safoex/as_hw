"""Apply JSON Patch and report conformance against JSON test files."""
from copy import deepcopy
import json
import re
import sys


def equal(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equal(v, right[k]) for k, v in left.items())
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return isinstance(left, bool) == isinstance(right, bool) and left == right


def pointer(path):
    if path == "":
        return []
    if not isinstance(path, str) or not path.startswith("/") or re.search(r"~(?![01])", path):
        raise ValueError("invalid pointer")
    return [s.replace("~1", "/").replace("~0", "~") for s in path[1:].split("/")]


def key(parent, token, add=False):
    if isinstance(parent, dict):
        if add or token in parent:
            return token
    elif isinstance(parent, list):
        if add and token == "-":
            return len(parent)
        if re.fullmatch(r"0|[1-9][0-9]*", token) and int(token) < len(parent) + int(add):
            return int(token)
    raise ValueError("invalid location")


def read(doc, tokens):
    for token in tokens:
        doc = doc[key(doc, token)]
    return doc


def remove(doc, tokens):
    if not tokens:
        raise ValueError("cannot remove root")
    parent = read(doc, tokens[:-1])
    return parent.pop(key(parent, tokens[-1]))


def apply(doc, patch):
    doc = deepcopy(doc)
    for op in patch:
        if not isinstance(op, dict):
            raise ValueError("expected an operation")
        kind = op.get("op")
        path = pointer(op.get("path"))
        if kind == "remove":
            remove(doc, path)
            continue
        if kind in ("copy", "move"):
            src = pointer(op.get("from"))
            value = read(doc, src)
            if kind == "move":
                if src == path:
                    continue
                if path[:len(src)] == src:
                    raise ValueError("cannot move into descendant")
                remove(doc, src)
        elif kind in ("test", "replace", "add") and "value" in op:
            value = op["value"]
            if kind == "test":
                if not equal(read(doc, path), value):
                    raise ValueError("test failed")
                continue
        else:
            raise ValueError("unknown or incomplete operation")

        value = deepcopy(value)
        if not path:
            doc = value
        else:
            parent = read(doc, path[:-1])
            add = kind != "replace"
            target = key(parent, path[-1], add)
            if isinstance(parent, list) and add:
                parent.insert(target, value)
            else:
                parent[target] = value
    return doc


def run(cases):
    report = dict(passed=0, skipped=0, failed=[])
    for i, case in enumerate(cases):
        if case.get("disabled"):
            report["skipped"] += 1
            continue
        try:
            actual = apply(case["doc"], case["patch"])
        except ValueError:
            ok = "error" in case
        else:
            ok = "expected" in case and equal(actual, case["expected"])
        if ok:
            report["passed"] += 1
        else:
            report["failed"].append(i)
    return report


if __name__ == "__main__":
    reports = []
    for path in sys.argv[1:]:
        with open(path, encoding="utf-8") as source:
            reports.append(run(json.load(source)))
    print(json.dumps(reports))
