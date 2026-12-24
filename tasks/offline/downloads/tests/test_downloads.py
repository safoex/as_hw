import unittest
from wsgiref.util import setup_testing_defaults

from downloads import make_app


DATA = b"\x00\x01\xaa\xff\x80abcdef"
TAG = '"rev-2"'
MIME = "application/octet-stream"


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {
            "/bin": (DATA, MIME, TAG),
            "/empty": (b"", "text/plain", '"zero"'),
            "/csv": (b"x,y\n", "text/csv", '"csv"'),
        }
        self.app = make_app(self.catalog.copy())

    def check(self, code, body=b"", method="GET", path="/bin", content_range=None, **headers):
        calls = []
        env = dict(PATH_INFO=path, REQUEST_METHOD=method, QUERY_STRING="v=1")
        env.update({"HTTP_" + k: v for k, v in headers.items()})
        setup_testing_defaults(env)
        chunks = self.app(env, lambda status, fields, exc_info=None: calls.append((status, fields)))
        try:
            actual = list(chunks)
        finally:
            if hasattr(chunks, "close"):
                chunks.close()
        self.assertTrue(all(isinstance(part, bytes) for part in actual))
        self.assertEqual(b"".join(actual), body)
        self.assertEqual(len(calls), 1)
        status, fields = calls[0]
        self.assertRegex(status, rf"^{code} .+")
        self.assertIsInstance(fields, list)
        self.assertTrue(all(isinstance(k, str) and isinstance(v, str) for k, v in fields))
        h = {k.lower(): v for k, v in fields}
        self.assertEqual(len(fields), len(h))
        self.assertEqual(h.get("content-range"), content_range)
        if code == 405:
            self.assertEqual(h.get("allow"), "GET, HEAD")
        if code not in (404, 405):
            self.assertEqual(h.get("etag"), self.catalog[path][2])
            self.assertEqual(h.get("accept-ranges"), "bytes")
        if code in (200, 206):
            self.assertEqual(h.get("content-type"), self.catalog[path][1])
        if code == 304:
            self.assertNotIn("content-length", h)
        else:
            size = len(self.catalog[path][0]) if code == 200 else len(body)
            self.assertEqual(h.get("content-length"), str(size))

    def test_lookup_and_methods(self):
        self.check(200, DATA)
        self.check(200, b"x,y\n", path="/csv")
        self.check(404, path="/bin/", IF_NONE_MATCH="*")
        self.check(405, method="PATCH", path="/missing")
        self.check(405, method="POST", RANGE="bytes=0-1")
        self.check(200, method="HEAD", RANGE="bytes=500-")

    def test_preconditions(self):
        for value in [TAG, "*", '"old", W/"rev-2" , "later"']:
            with self.subTest(value=value):
                self.check(304, IF_NONE_MATCH=value, RANGE="bytes=12-")
        self.check(304, method="HEAD", IF_NONE_MATCH='W/"rev-2"')
        self.check(200, DATA, IF_NONE_MATCH='"rev-22"')

    def test_closed_open_and_suffix_ranges(self):
        for value, start, end in [("00-0", 0, 0), ("3-6", 3, 6), ("10-", 10, 10),
                                  ("4-900", 4, 10), ("-2", 9, 10), ("-80", 0, 10)]:
            with self.subTest(value=value):
                self.check(206, DATA[start:end + 1], RANGE="bytes=" + value,
                           content_range=f"bytes {start}-{end}/11")

    def test_if_range_requires_strong_match(self):
        self.check(206, DATA[:2], IF_NONE_MATCH='"old"', RANGE="bytes=0-1",
                   IF_RANGE=TAG, content_range="bytes 0-1/11")
        for value in ['"different"', 'W/"rev-2"', ""]:
            with self.subTest(value=value):
                self.check(200, DATA, RANGE="bytes=11-", IF_RANGE=value)

    def test_unsatisfiable_and_empty(self):
        for value in ["11-12", "9-8", "-0", "999-"]:
            with self.subTest(value=value):
                self.check(416, RANGE="bytes=" + value, content_range="bytes */11")
        self.check(200, path="/empty")
        self.check(416, path="/empty", RANGE="bytes=-5", content_range="bytes */0")

    def test_malformed_headers_are_ignored(self):
        for value in ["BYTES=0-1", "bytes=1-2,4-5", "bytes= 2-3", "bytes=-",
                      "bytes=1--3", "bytes=+1-3", "bytes=１-2", "records=1-2",
                      "bytes=1234567890123456789-"]:
            with self.subTest(value=value):
                self.check(200, DATA, RANGE=value)

    def test_separate_instances_keep_their_own_catalog(self):
        other = make_app({})
        self.assertTrue(callable(other))
        self.check(200, DATA)
