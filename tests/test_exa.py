"""Test Exa's MCP request and bounded reply handling without sending queries."""
import json
import unittest
from unittest.mock import patch

from bench import exa


def response(text):
    return json.dumps({"jsonrpc": "2.0", "id": 1,
                       "result": {"content": [{"type": "text", "text": text}]}}).encode()


class ExaTests(unittest.TestCase):
    def setUp(self):
        mocked = patch.object(exa, "HTTPSConnection")
        self.addCleanup(mocked.stop)
        self.client = mocked.start()
        self.conn = self.client.return_value
        self.resp = self.conn.getresponse.return_value
        self.resp.status = 200

    def test_keyless_search_and_sse(self):
        records = [f"Title: Item {i}\nURL: https://example.org/{i}\nAuthor: A\nHighlights:\n" + "x" * 1500
                   for i in range(5)]
        self.resp.read.return_value = b"event: message\r\ndata: " + response("\n\n---\n\n".join(records)) + b"\r\n\r\n"
        rows = exa.search(" test query ", timeout=5)
        self.client.assert_called_once_with("mcp.exa.ai", timeout=5)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/mcp"))
        self.assertEqual(set(headers), {"Content-Type", "Accept"})
        request = json.loads(body)
        self.assertEqual(request["method"], "tools/call")
        self.assertEqual(request["params"]["name"], "web_search_exa")
        args = request["params"]["arguments"]
        self.assertEqual((args["query"], args["numResults"]), ("test query", 3))
        self.assertTrue(args["objective"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1], {"title": "Item 1", "url": "https://example.org/1", "text": "x" * 900})
        self.resp.read.assert_called_once_with(exa.MAX_BYTES + 1)
        self.conn.close.assert_called_once()

    def test_empty_json_reply(self):
        self.resp.read.return_value = response("No results found.")
        self.assertEqual(exa.search("nothing", timeout=1), [])

    def test_reject_invalid_queries_and_timeouts_before_connecting(self):
        for query in ("", " ", "a\nb", "x" * 513, None):
            with self.assertRaises(ValueError):
                exa.search(query, timeout=1)
        for timeout in (-1, 0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                exa.search("test", timeout=timeout)
        self.client.assert_not_called()

    def test_no_redirects_or_http_error_bodies(self):
        for status in (301, 307, 401, 429, 502):
            self.resp.status = status
            with self.assertRaisesRegex(ValueError, str(status)):
                exa.search("test", timeout=1)
        self.resp.read.assert_not_called()
        self.assertEqual(self.conn.request.call_count, 5)

    def test_mcp_errors_malformed_and_oversized_results(self):
        for raw in (b'{"jsonrpc":"2.0","id":1,"error":{"code":-32001}}',
                    b'{"jsonrpc":"2.0","id":1,"result":{"isError":true,"content":[]}}',
                    b'not JSON', response("Rate limit exceeded"), b"x" * (exa.MAX_BYTES + 1)):
            self.resp.read.return_value = raw
            with self.assertRaises(ValueError):
                exa.search("test", timeout=1)
