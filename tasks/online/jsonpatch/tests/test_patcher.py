from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import patcher


def run_cli(*files):
    raw = subprocess.check_output([sys.executable, "patcher.py", *files], timeout=8)
    return json.loads(raw)


class PatcherTest(unittest.TestCase):
    def test_upstream(self):
        for path, digest in [
            ("tests.json", "de3dce3d0d5029fed83007e50b54607750dd3d1478d3c59ca35fdc18fb1a04ae"),
            ("spec_tests.json", "a26b050292207033e5cccc5d6102b7bd6f8add7db0d0680e5d46a7ecf40a8c7b"),
        ]:
            raw = Path(path).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
            for i, case in enumerate(json.loads(raw)):
                if case.get("disabled"):
                    continue
                with self.subTest(path=path, i=i):
                    original = deepcopy(case)
                    if "error" in case:
                        with self.assertRaises(ValueError):
                            patcher.apply(case["doc"], case["patch"])
                    else:
                        result = patcher.apply(case["doc"], case["patch"])
                        self.assertEqual(result, case["expected"])
                    self.assertEqual(case, original)

    def test_real_reports(self):
        self.assertEqual(run_cli("spec_tests.json", "tests.json"), [
            dict(passed=16, skipped=1, failed=[]), dict(passed=92, skipped=3, failed=[]),
        ])

    def test_failures_and_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "extra.json")
            src.write_text(json.dumps([
                dict(doc=True, patch=[], expected=1),
                dict(disabled=True),
                dict(doc={}, patch=[], error="must fail"),
                dict(doc=None, patch=[], expected=None),
                dict(doc=[], patch=[dict(op="remove", path="/3")], expected=[]),
                dict(doc=[], patch=[dict(op="remove", path="/3")], error="no item"),
            ]))
            self.assertEqual(run_cli(str(src)), [dict(passed=2, skipped=1, failed=[0, 2, 4])])

    def test_move_copy_and_escaping(self):
        doc = {"~1": {"a/b": [1, 2, 3]}}
        patch = [
            {"op": "copy", "from": "/~01/a~1b", "path": "/"},
            {"op": "move", "from": "//0", "path": "//2"},
            {"op": "add", "path": "//-", "value": {"x": []}},
            {"op": "add", "path": "//3/x/-", "value": None},
        ]
        before = deepcopy((doc, patch))
        self.assertEqual(patcher.apply(doc, patch), {"~1": {"a/b": [1, 2, 3]},
                                                    "": [2, 3, 1, {"x": [None]}]})
        self.assertEqual(before, (doc, patch))

    def test_invalid_operation_aborts(self):
        for op in [
            {"op": "remove", "path": ""}, {"op": "remove", "path": "/b/00"},
            {"op": "add", "path": "/bad~2", "value": 4},
            {"op": "move", "from": "/b", "path": "/b/0"},
            {"op": "test", "path": "/b", "value": [1]},
            {"op": "replace", "path": "/b/-", "value": 1},
            {"op": "move", "from": "/missing", "path": "/missing"},
        ]:
            with self.subTest(op=op):
                doc = {"b": [True]}
                with self.assertRaises(ValueError):
                    patcher.apply(doc, [dict(op="add", path="/x", value=2), op])
                self.assertEqual(doc, {"b": [True]})

    def test_root_and_numbers(self):
        self.assertEqual(patcher.apply({"a": 2}, [
            dict(op="test", path="", value={"a": 2.0}),
            dict(op="replace", path="", value=False)
        ]), False)
