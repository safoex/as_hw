"""Small keyless client for Exa's hosted web_search_exa MCP tool."""
from http.client import HTTPException, HTTPSConnection
import json
import math
import re

MAX_BYTES = 128_000
HEADER = re.compile(r"^Title:[ \t]*([^\n]*)\nURL:[ \t]*(https?://\S+)[ \t]*$", re.MULTILINE)


def _results(raw: bytes) -> list[dict]:
    # The hosted server sends one SSE message. Also accept plain JSON-RPC.
    text = raw.decode("utf-8").strip().replace("\r\n", "\n")
    if not text.startswith("{"):
        text = "\n".join(line[5:].strip() for line in text.split("\n") if line.startswith("data:"))
    reply = json.loads(text)
    if (not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0"
            or reply.get("id") != 1 or "error" in reply):
        raise ValueError("Exa MCP request failed")
    result = reply.get("result")
    if not isinstance(result, dict) or result.get("isError") or not isinstance(result.get("content"), list):
        raise ValueError("Exa search failed")
    blocks = [item["text"] for item in result["content"] if isinstance(item, dict)
              and item.get("type") == "text" and isinstance(item.get("text"), str)]
    # Exa packs multiple Title / URL / Highlights sections into one text block.
    content = "\n".join(blocks).replace("\r\n", "\n")
    headers = list(HEADER.finditer(content))
    if not headers and not content.lower().startswith(("no results found", "no search results")):
        raise ValueError("Unrecognized Exa result format")
    rows = []
    for i, header in enumerate(headers[:3]):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(content)
        snippet = content[header.end():end].strip().removesuffix("---").strip()
        snippet = re.split(r"^(?:Highlights|Text):", snippet, maxsplit=1, flags=re.MULTILINE)[-1]
        rows.append({"title": header[1].strip()[:200], "url": header[2][:1024],
                     "text": snippet.strip()[:900]})
    return rows


def search(query: str, *, timeout: float) -> list[dict]:
    """Return up to three short web results. Only the search query leaves the harness."""
    if not isinstance(query, str) or not query.strip() or len(query) > 512 or not query.isprintable():
        raise ValueError("Exa expects a nonempty single-line query up to 512 characters")
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Exa timeout must be positive and finite")
    arguments = {
        "query": query.strip(), "numResults": 3,
        "objective": "Find authoritative documentation and examples relevant to the query.",
    }
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "web_search_exa", "arguments": arguments}}
    # http.client never follows redirects. No API credentials, cookies or agent URLs.
    connection = HTTPSConnection("mcp.exa.ai", timeout=timeout)
    try:
        connection.request("POST", "/mcp", json.dumps(payload),
                           {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Exa HTTP {response.status}")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Exa response too large")
        return _results(raw)
    except (HTTPException, OSError) as exc:
        raise ValueError(f"Exa transport failed: {exc}") from exc
    finally:
        connection.close()
