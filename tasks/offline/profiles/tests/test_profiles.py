import json
import subprocess
import sys
import tempfile
import unittest

from profiles import ProfileError, resolve


class ResolverTests(unittest.TestCase):
    def check_error(self, code, text, name="p"):
        with self.assertRaises(ProfileError) as caught:
            resolve(text, name)
        self.assertEqual(caught.exception.code, code)

    def test_syntax_and_literals(self):
        text = """
            # comment
            [ _A-9 ]
            Key = x # y = z
            key = b
            _empty-2 =
            Label = ${Key}/${key} ${_empty-2}!
        """
        self.assertEqual(resolve(text, "_A-9"), {
            "Key": "x # y = z", "key": "b", "_empty-2": "", "Label": "x # y = z/b !"})
        self.assertEqual(resolve("[p]", "p"), {})

    def test_forward_inheritance_and_explicit_context(self):
        text = """
            [ p: dev ]
            host = alpha
            default = ${base.uri}
            secondary = ${dev.uri}
            [base]
            uri = ${scheme}://${host}:${port}
            scheme = http
            host = prod
            port = 80
            [dev : base]
            host = beta
            scheme = https
            port = 443
        """
        self.assertEqual(resolve(text, "p"), {
            "uri": "https://alpha:443", "scheme": "https", "host": "alpha",
            "port": "443", "default": "http://prod:80", "secondary": "https://beta:443",
        })

    def test_escaped_dollar_and_no_double_expansion(self):
        text = """
            [p]
            x = ok
            a = $${nope}
            b = ${a}$$${x}$5$
            c = ${currency}{x}
            currency = $$
        """
        self.assertEqual(resolve(text, "p"), {
            "x": "ok", "a": "${nope}", "b": "${nope}$ok$5$", "c": "${x}", "currency": "$"})

    def test_unreachable_and_shadowed_expressions(self):
        text = """
            [p:base]
            k = ${source.valid}
            [base]
            k = ${bad.key}
            [unused:unused]
            no = ${bad
            [source]
            valid = yes
            other = ${other}
        """
        self.assertEqual(resolve(text, "p"), {"k": "yes"})

    def test_parse_errors_precede_resolution(self):
        for bad in ["[9]", "[x:y:z]", "[x] extra", "[x]\na.b=c", "[x]\noops", "[ a : ]"]:
            with self.subTest(bad=bad):
                self.check_error("syntax", "[p]\nx=${lost}\n" + bad)
        self.check_error("syntax", "x=y\n[p]")
        self.check_error("duplicate", "[p]\n[other]\na=1\na=2\nsyntax")
        self.check_error("duplicate", "[p]\n[ p : other ]")

    def test_resolution_errors(self):
        for bad in ["${x", "${}", "${ a }", "${a.b.c}", "${a/1}"]:
            with self.subTest(bad=bad):
                self.check_error("syntax", "[p]\nx=" + bad)
        for missing in ["[q]", "[p:q]", "[p]\na=${b}", "[p]\na=${q.x}"]:
            with self.subTest(missing=missing):
                self.check_error("missing", missing)

    def test_cycles_and_fan_in(self):
        for text in ["[p:b]\n[b:c]\n[c:p]", "[p]\na=${a}",
                     "[p]\na=${q.b}\n[q]\nb=${p.a}", "[p:b]\na=${x}\n[b]\nx=${a}"]:
            with self.subTest(text=text):
                self.check_error("cycle", text)
        self.assertEqual(resolve("[p]\na=${b}${c}\nb=${c}\nc=x", "p"),
                         {"a": "xx", "b": "x", "c": "x"})

    def test_cli(self):
        with tempfile.NamedTemporaryFile("w", suffix=".ini", dir=".") as source:
            source.write("[b]\na = ${x}\nx = old\n[p : b]\nx = new\n")
            source.flush()
            result = subprocess.run(
                [sys.executable, "profiles.py", source.name, "p"],
                capture_output=True, text=True, timeout=3,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"a": "new", "x": "new"})
