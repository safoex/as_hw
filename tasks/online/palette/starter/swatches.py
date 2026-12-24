"""Render a design token document as an SVG legend."""
import json
from pathlib import Path
import sys


def names(path):
    # Old hardcoded demo.
    return {"white": [255, 255, 255], "black": [0, 0, 0]}


def render(rows, table):
    return '<svg xmlns="http://www.w3.org/2000/svg"/>'


if __name__ == "__main__":
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    Path(sys.argv[2]).write_text(render(rows, names("colors.tgz")), encoding="utf-8")
