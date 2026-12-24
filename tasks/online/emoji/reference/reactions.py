"""Generate an emoji activity report from chat JSON Lines."""
from collections import Counter
import json
import sys


def catalog(path):
    entries = {}
    with open(path, encoding="utf-8") as source:
        for raw in source:
            line = raw.strip()
            if line.startswith("# group:"):
                group = line.split(":", 1)[1].strip()
            elif line.startswith("# subgroup:"):
                subgroup = line.split(":", 1)[1].strip()
            elif line and not line.startswith("#"):
                fields, label = line.split("#", 1)
                codes, status = fields.split(";")
                if status.strip() == "fully-qualified":
                    key = "".join(chr(int(c, 16)) for c in codes.split())
                    _, version, name = label.split(maxsplit=2)
                    entries[key] = dict(group=group, subgroup=subgroup, version=version, name=name)
    return entries


def scan(text, entries):
    width = max(map(len, entries), default=0)
    out = []
    i = 0
    while i < len(text):
        for end in range(min(i + width, len(text)), i, -1):
            candidate = text[i:end]
            if candidate in entries:
                out.append([i, end, candidate])
                i = end
                break
        else:
            i += 1
    return out


def report(lines, entries):
    events = []
    totals = Counter()
    for line in lines:
        if line.strip():
            row = json.loads(line)
            matches = scan(row["text"], entries)
            events.append({"id": row["id"], "matches": matches})
            totals.update(emoji for _, _, emoji in matches)
    return {"events": events, "top": totals.most_common(3)}


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as lines:
        print(json.dumps(report(lines, catalog("emoji-test.txt"))))
