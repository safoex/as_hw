"""Parse the standalone catalog into tool schemas and dispatch fixed operations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import json
import math
import re
from string import Formatter
import tempfile
import time
from urllib.parse import quote, urlsplit

from . import exa
from .openrouter import ROOT
from .sandbox import Sandbox

CATALOG = ROOT / "SKILLS.md"
BLOCK = re.compile(r"^### (\w+)\n\n(.+?)\n\n```json\n(.*?)\n```$", re.M | re.S)
TYPES = {int: "integer", float: "number", str: "string"}


def load(path=CATALOG):
    """Examples define the required argument names, JSON types and smoke inputs."""
    guide = path.read_text(encoding="utf-8")
    specs = {}
    for name, description, raw in BLOCK.findall(guide):
        spec = json.loads(raw)
        if name in specs or name == "bash" or spec["kind"] not in {"api", "search", "online", "offline"}:
            raise ValueError(f"Invalid or duplicate skill {name}")
        example = spec["example"]
        if not isinstance(example, dict) or not example or any(type(v) not in TYPES for v in example.values()):
            raise ValueError(f"Invalid example for {name}")
        if spec["kind"] == "api":
            url = urlsplit(spec["url"])
            fields = {k for _, k, _, _ in Formatter().parse(spec["url"]) if k is not None}
            if (url.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", url.netloc)
                    or fields != set(example) or any(not k.isidentifier() for k in fields)):
                raise ValueError(f"Invalid URL template for {name}")
        specs[name] = dict(spec, description=description)
    if not specs or len(specs) != len(re.findall(r"^### ", guide, re.M)):
        raise ValueError("Malformed SKILLS.md section")
    return guide, specs


def schema(name, spec):
    fields = {k: {"type": TYPES[type(v)]} for k, v in spec["example"].items()}
    if "limit" in fields:
        fields["limit"].update(minimum=1, maximum=10)
    return {"type": "function", "function": {
        "name": name, "description": spec["description"].split(". ", 1)[0] + ".",
        "parameters": {"type": "object", "properties": fields, "required": list(fields),
                       "additionalProperties": False},
    }}


def _validate(spec, args):
    example = spec["example"]
    if not isinstance(args, dict) or args.keys() != example.keys():
        raise ValueError(f"Expected arguments {list(example)}")
    for key, value in args.items():
        expected = type(example[key])
        if type(value) is not expected and not (expected is float and type(value) is int):
            raise ValueError(f"{key} must be {TYPES[expected]}")
        if isinstance(value, str):
            if len(value) > 4096 or "\0" in value:
                raise ValueError(f"Invalid {key}")
            if spec["kind"] == "api" and (not value.strip() or len(value) > 160 or not value.isprintable()
                                         or value in {".", ".."}):
                raise ValueError(f"Invalid public query field {key}")
        elif abs(value) > 10**12 or not math.isfinite(value):
            raise ValueError(f"Invalid number {key}")
    if "limit" in args and not 1 <= args["limit"] <= 10:
        raise ValueError("limit must be from 1 to 10")


def _pick(data, fields):
    if not fields:
        return data
    result = {}
    for field in fields:
        node = data
        try:
            for part in field.split("."):
                node = node[int(part)] if isinstance(node, list) else node[part]
        except (KeyError, TypeError, IndexError, ValueError):
            continue
        result[field] = node
    if not result:
        raise ValueError("No matching fields in service response")
    return result


def lookup(spec, args, timeout):
    url = urlsplit(spec["url"].format(**{k: quote(str(v), safe="") for k, v in args.items()}))
    # A template fixes the destination. Never follow redirects or pass credentials.
    conn = HTTPSConnection(url.hostname, timeout=timeout)
    try:
        conn.request("GET", url.path + ("?" + url.query if url.query else ""),
                     headers={"Accept": "application/json",
                              "User-Agent": "as-hw-benchmark/1.0 (+https://github.com/safoex/as_hw)"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Response exceeds 2 MB")
        data = json.loads(raw)
        if data is None or isinstance(data, dict) and (data.get("error") or data.get("errors")):
            raise ValueError("Service returned an error or missing record")
        return _pick(data, spec.get("select"))
    finally:
        conn.close()


def _preview(value):
    # Limit large arrays before rendering, then put a hard cap on model-visible text.
    if isinstance(value, list):
        return [_preview(v) for v in value[:10]]
    if isinstance(value, dict):
        return {k: _preview(v) for k, v in value.items()}
    return value


class Toolbox:
    def __init__(self, sandbox, task, deadline, log):
        self.guide, specs = load()
        self.sandbox = sandbox
        self.task = task
        self.deadline = deadline
        self.log = log
        self.specs = {k: v for k, v in specs.items()
                      if task.parent.name == "online" or v["kind"] == "offline"}
        self.schemas = [schema(k, v) for k, v in self.specs.items()]

    def call(self, name, args):
        start = time.monotonic()
        remaining = self.deadline - start
        if remaining <= 0:
            raise TimeoutError("agent deadline exceeded")
        ok = False
        try:
            if name not in self.specs:
                raise ValueError(f"Unknown or disabled tool {name}")
            spec = self.specs[name]
            _validate(spec, args)
            kind = spec["kind"]
            if kind == "api":
                data = _preview(lookup(spec, args, min(12, remaining)))
            elif kind == "search":
                data = exa.search(**args, timeout=min(15, remaining))
            else:
                if spec["task"] != self.task.name:
                    raise ValueError(f"This probe needs the {spec['task']} workspace")
                data = self.sandbox.inspect_task(kind, name, args, remaining)
            text = json.dumps(data, ensure_ascii=False)
            if len(text) > 8000:
                text = json.dumps({"truncated": True, "preview": text[:7000]}, ensure_ascii=False)
            ok = True
        except (ValueError, OSError, RuntimeError, HTTPException, RecursionError) as exc:
            text = f"Error calling {name}: {str(exc)[:500]}"
        self.log({"kind": "tool", "name": name, "args": args, "ok": ok, "output": text,
                  "seconds": round(time.monotonic() - start, 4)})
        return text


def check_tools(tasks, workers):
    """Use the same dispatcher as model calls. No LLM, account key or grading."""
    guide, specs = load()

    def probe(name):
        start = time.monotonic()
        spec = specs.get(name, {})
        task = tasks[spec.get("task", "airports")]
        try:
            with tempfile.TemporaryDirectory() as root:
                sandbox = Sandbox(root, task, reference=True)
                if name == "bash":
                    code, out, err = sandbox.execute("printf ready", 10)
                    if code or out != "ready":
                        raise RuntimeError(err or "bash probe failed")
                else:
                    events = []
                    box = Toolbox(sandbox, task, start + 60, events.append)
                    text = box.call(name, spec["example"])
                    if not events[-1]["ok"]:
                        raise ValueError(text)
                    data = json.loads(text)
                    if not data or isinstance(data, dict) and "error" in data:
                        raise ValueError("Missing or invalid sample result")
            status = {"ok": True}
        except (ValueError, RuntimeError, OSError, HTTPException) as exc:
            status = {"ok": False, "error": str(exc)[:250]}
        return name, {**status, "seconds": round(time.monotonic() - start, 3)}

    with ThreadPoolExecutor(workers) as pool:
        results = dict(pool.map(probe, [*specs, "bash"]))
    return {"checked_at": datetime.now(timezone.utc).isoformat(),
            "guide_characters": len(guide), "tools": results}
