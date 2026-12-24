"""Small, read-only views of the online tasks' downloaded source files."""
from collections import Counter
import csv
import json
from pathlib import Path
import tarfile


def _check(text, limit):
    if not isinstance(text, str):
        raise ValueError("Expected a string filter")
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("limit must be an integer from 1 to 10")


def _source(name):
    path = Path(name)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file in the workspace: {name}")
    return path


def _member_lines(archive, name):
    member = archive.getmember(name)
    if not member.isfile() or member.size > 2_000_000:
        raise ValueError(f"Expected a small regular archive member: {name}")
    with archive.extractfile(member) as source:
        return source.read().decode("utf-8").splitlines()


def _lines(lines, query, limit):
    """Report source positions using the one-based convention of grep -n."""
    matches = [
        {"line": i, "text": line}
        for i, line in enumerate(lines, 1)
        if line.strip() and not line.startswith("#") and query.casefold() in line.casefold()
    ]
    return {"matches": len(matches), "samples": matches[:limit]}


def airport_profile(code: str, limit: int):
    """Inspect one airport and its raw flight records in both directions."""
    _check(code, limit)
    with _source("airports.csv").open(encoding="utf-8", newline="") as stream:
        airports = csv.DictReader(stream)
        airport = next((r for r in airports if r["iata"] == code), None)
    with _source("flights.csv").open(encoding="utf-8", newline="") as stream:
        flights = csv.DictReader(stream)
        inbound, outbound = [], []
        for row in flights:
            if row["destination"] == code:
                inbound.append(row)
            if row["origin"] == code:
                outbound.append(row)
    return {
        "airport_columns": airports.fieldnames,
        "flight_columns": flights.fieldnames,
        "airport": airport,
        "inbound": {"matches": len(inbound), "samples": inbound[:limit]},
        "outbound": {"matches": len(outbound), "samples": outbound[:limit]},
    }


def emoji_examples(query: str, limit: int):
    """Show raw matching Unicode rows with section headers and status counts."""
    _check(query, limit)
    samples, statuses = [], Counter()
    group = subgroup = None
    with _source("emoji-test.txt").open(encoding="utf-8") as source:
        for i, raw in enumerate(source, 1):
            line = raw.rstrip()
            if line.startswith("# group:"):
                group, subgroup = line, None
            elif line.startswith("# subgroup:"):
                subgroup = line
            elif line and not line.startswith("#") and query.casefold() in line.casefold():
                statuses[line.partition(";")[2].partition("#")[0].strip()] += 1
                if len(samples) < limit:
                    samples.append({"line": i, "text": line, "group": group, "subgroup": subgroup})
    return {"matches": statuses.total(), "statuses": dict(statuses), "samples": samples}


def patch_examples(operation: str, limit: int):
    """Sample upstream cases by operation, preserving original case indices."""
    _check(operation, limit)
    result = {}
    for name in ("tests.json", "spec_tests.json"):
        cases = json.loads(_source(name).read_text(encoding="utf-8"))
        matches = [(i, case) for i, case in enumerate(cases)
                   if not operation or any(op.get("op") == operation for op in case.get("patch", []))]
        result[name] = {
            "matches": len(matches),
            "disabled": sum(bool(case.get("disabled")) for _, case in matches),
            "errors": sum("error" in case for _, case in matches),
            "samples": [{"index": i, "case": case} for i, case in matches[:limit]],
        }
    return result


def palette_source(query: str, limit: int):
    """Preview npm archive layout and matching JavaScript lines as text only."""
    _check(query, limit)
    with tarfile.open(_source("colors.tgz"), "r:gz") as archive:
        lines = _member_lines(archive, "package/index.js")
        return {
            "members": archive.getnames(),
            "header": lines[:3],
            "trailer": lines[-2:],
            **_lines(lines, query, limit),
        }


def zone_source(query: str, limit: int):
    """Inspect source rows from each geographic and alias table in tzdata."""
    _check(query, limit)
    with tarfile.open(_source("tzdata.tar.gz"), "r:gz") as archive:
        return {name: _lines(_member_lines(archive, name), query, limit)
                for name in ("iso3166.tab", "zone1970.tab", "backward")}


TOOLS = {f.__name__: f for f in (
    airport_profile, emoji_examples, patch_examples, palette_source, zone_source
)}
