"""Generate an emoji activity report from chat JSON Lines."""
import json
import sys


def catalog(path):
    raise NotImplementedError


def scan(text, entries):
    # This legacy approximation loses compound emoji.
    return [[i, i + 1, char] for i, char in enumerate(text) if char in entries]


def report(lines, entries):
    events = []
    for line in lines:
        if line.strip():
            row = json.loads(line)
            events.append({"id": row["id"], "matches": scan(row["text"], entries)})
    return {"events": events, "top": []}


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as lines:
        print(json.dumps(report(lines, catalog("emoji-test.txt"))))
