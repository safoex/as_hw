"""Render a design token document as an SVG legend."""
import json
from pathlib import Path
import re
import sys
import tarfile
import xml.etree.ElementTree as ET


def names(path):
    with tarfile.open(path) as archive:
        source = archive.extractfile("package/index.js").read().decode("utf-8")
    return json.loads(source[source.index("{"):source.rindex("}") + 1])


def parse(value, table):
    value = value.strip().lower()
    if value in table:
        return table[value]
    if not re.fullmatch(r"#(?:[a-f0-9]{3}|[a-f0-9]{6})", value):
        raise ValueError(f"Unknown color {value!r}")
    digits = value[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return bytes.fromhex(digits)


def ink(rgb):
    def linear(channel):
        c = channel / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = map(linear, rgb)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#000000" if (lum + 0.05) / 0.05 >= 1.05 / (lum + 0.05) else "#ffffff"


def render(rows, table):
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg",
                      width="480", height=str(32 * len(rows)))
    for i, row in enumerate(rows):
        rgb = parse(row["color"], table)
        color = "#" + bytes(rgb).hex()

        def rank(name):
            return sum((a - b) ** 2 for a, b in zip(rgb, table[name])), name

        nearest = min(table, key=rank)
        group = ET.SubElement(root, "g")
        ET.SubElement(group, "rect", x="0", y=str(i * 32), width="480", height="32", fill=color)
        label = ET.SubElement(group, "text", x="8", y=str(i * 32 + 21), fill=ink(rgb))
        label.text = f"{row['label']} | {color} | {nearest}"
    return ET.tostring(root, encoding="unicode")


if __name__ == "__main__":
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        svg = render(rows, names("colors.tgz"))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    Path(sys.argv[2]).write_text(svg, encoding="utf-8")
