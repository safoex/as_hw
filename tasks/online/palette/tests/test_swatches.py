import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET

import swatches

SVG = "{http://www.w3.org/2000/svg}"


def draw(colors):
    rows = [{"label": f"Fête & <{i}>", "color": color} for i, color in enumerate(colors)]
    return ET.fromstring(swatches.render(rows, swatches.names("colors.tgz")))


class SwatchTest(unittest.TestCase):
    def test_archive(self):
        self.assertEqual(hashlib.sha256(Path("colors.tgz").read_bytes()).hexdigest(),
                         "507b7c4461e8eb941355af9a59e9a7e02cd0e7c6176b48d1809766344f3f1708")
        table = swatches.names("colors.tgz")
        self.assertEqual(len(table), 148)
        self.assertEqual(table["rebeccapurple"], [102, 51, 153])
        self.assertEqual(table["darkslategrey"], table["darkslategray"])

    def test_custom_source_and_distance_tie(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "small.tgz")
            data = b"""'use strict'\nmodule.exports = {"z": [4,2,2], "a": [2,2,2]};\n"""
            with tarfile.open(src, "w:gz") as tgz:
                info = tarfile.TarInfo("package/index.js")
                info.size = len(data)
                tgz.addfile(info, io.BytesIO(data))
            table = swatches.names(str(src))
            self.assertEqual(table, {"z": [4, 2, 2], "a": [2, 2, 2]})
            svg = swatches.render([{"label": "q", "color": "#030202"}], table)
            self.assertEqual(ET.fromstring(svg)[0][1].text, "q | #030202 | a")

    def test_geometry_and_labels(self):
        root = draw([" CYAN ", "#AbC", "Magenta", "#ABC123"])
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual((root.get("width"), root.get("height"), len(root)), ("480", "128", 4))
        for i, (color, name) in enumerate([
            ("#00ffff", "aqua"), ("#aabbcc", "lightsteelblue"),
            ("#ff00ff", "fuchsia"), ("#abc123", "yellowgreen")
        ]):
            group = root[i]
            self.assertEqual(group.tag, SVG + "g")
            rect, text = group
            self.assertEqual((rect.tag, text.tag), (SVG + "rect", SVG + "text"))
            self.assertEqual([rect.get(k) for k in ("x", "y", "width", "height", "fill")],
                             ["0", str(32 * i), "480", "32", color])
            self.assertEqual((text.get("x"), text.get("y")), ("8", str(32 * i + 21)))
            self.assertEqual(text.text, f"Fête & <{i}> | {color} | {name}")

    def test_contrast_threshold(self):
        svg = draw(["#767676", "#747474", "#c6397d", "#fff", "#000"])
        self.assertEqual([g[1].get("fill") for g in svg],
                         ["#000000", "#ffffff", "#ffffff", "#000000", "#ffffff"])
        self.assertEqual(draw([]).get("height"), "0")

    def test_invalid_values(self):
        for color in ("#fffe", "#1122zz", "123", "none", "#abcd1234"):
            with self.subTest(color=color), self.assertRaises(ValueError):
                draw([color])

    def test_cli_and_failed_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp, "in.json"), Path(tmp, "preview.svg")
            cmd = [sys.executable, "swatches.py", str(src), str(dst)]
            src.write_text(json.dumps([{"label": "B", "color": "#123"}]))
            subprocess.run(cmd, check=True, timeout=8)
            self.assertEqual(ET.parse(dst).getroot()[0][1].text, "B | #112233 | darkslategray")
            before = dst.read_bytes()
            src.write_text(json.dumps([{"label": "B", "color": "#1234"}]))
            result = subprocess.run(cmd, capture_output=True, timeout=8)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(result.stderr.strip())
            self.assertEqual(dst.read_bytes(), before)
