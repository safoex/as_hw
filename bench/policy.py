"""C and D share the same execution policy. The agent sees one final tool reply."""
from dataclasses import dataclass
import hashlib
import json
import re
import shlex
import time


@dataclass(frozen=True)
class Decision:
    kind: int
    check: dict | None = None


def _relative(path):
    return (isinstance(path, str) and 0 < len(path) <= 512 and path.isprintable()
            and not {"", ".."}.intersection(path.split("/")) and path.strip("./") != "")


def parse_decision(value):
    """Allow only structured observations. A classifier cannot supply a verifier program."""
    if not isinstance(value, dict) or set(value) - {"kind", "check"} or type(value.get("kind")) is not int:
        raise ValueError("Invalid classification")
    kind, check = value["kind"], value.get("check")
    if kind in (1, 3) and check is None:
        return Decision(kind)
    if kind != 2 or not isinstance(check, dict):
        raise ValueError("Expected type 2 and a check")
    op = check.get("op")
    if check == {"op": "sources"}:
        return Decision(2, check)
    if _relative(check.get("path")):
        if op in ("write", "directory", "absent") and check.keys() == {"op", "path"}:
            return Decision(2, check)
        if (op == "equals" and check.keys() == {"op", "path", "text"}
                and isinstance(check["text"], str) and len(check["text"]) <= 4096):
            check["text"].encode("utf-8")
            return Decision(2, check)
    raise ValueError("Unsupported postcondition")


def _toolbox(toolbox):
    return getattr(toolbox, "toolbox", toolbox)  # Discovery wraps the original dispatcher.


def _passive(command):
    """Allow replay of simple reads only. Even a predicted read may contain a write."""
    return bool(re.fullmatch(
        r"(?:pwd|ls|cat|head|tail|wc|grep|cut|nl|stat|du|df|readlink|uname|whoami|fetch --list)"
        r"(?:[ \t]+[A-Za-z0-9._,/:=+?* '\t\"-]+)?", command))


def _readonly_retry(box, command, original):
    """Complex D reads run with filesystem writes disabled, even if misclassified."""
    if not command or "\0" in command or re.search(
            r">|(?:^|[;&|\n])\s*(?:rm|mkdir|rmdir|touch|mv|cp|chmod|tee|truncate)\b", command):
        return original
    if time.monotonic() >= box.deadline:
        raise TimeoutError("agent deadline exceeded")
    box.log({"kind": "retry", "name": "bash", "readonly": True, "command": command})
    try:
        output = box.sandbox.bash(command, box.deadline, readonly=True)
    except (OSError, RuntimeError, ValueError) as exc:
        output = f"Error running read-only retry: {exc}"
    box.log({"kind": "result", "readonly": True, "output": output})
    return original if _failed(output) else output


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_PATH = r"(?!-)[a-zA-Z0-9._/-]+"


def _mutation(command, sources):
    """Recognize only single, idempotent operations with a complete expected result."""
    if match := re.fullmatch(rf"(mkdir(?: -p)?|rm(?: -f)?) +({_PATH})", command):
        op = "directory" if match[1].startswith("mkdir") else "absent"
        if _relative(match[2]):
            return {"op": op, "path": match[2]}, None

    header, _, body = command.partition("\n")
    if match := re.fullmatch(rf"""cat[ \t]*>[ \t]*({_PATH})[ \t]+<<[ \t]*(['"])(\w+)\2""", header):
        path, marker = match[1], match[3]
    elif match := re.fullmatch(rf"""cat[ \t]*<<[ \t]*(['"])(\w+)\1[ \t]*>[ \t]*({_PATH})""", header):
        path, marker = match[3], match[2]
    else:
        path = marker = None
    if marker and _relative(path):
        # The first terminator must also be the last line. No trailing shell commands.
        lines = body.removesuffix("\n").split("\n")
        if lines[-1] == marker and marker not in lines[:-1]:
            return {"op": "write", "path": path}, _digest(body[:body.rfind(marker)])
    if match := re.fullmatch(rf"""(?:echo|printf +'%s(\\n)?') +(['"])([^'"\x60$\\\n]*)\2 *> *({_PATH})""", command):
        literal, path = match[3], match[4]
        if _relative(path) and not literal.startswith("-"):
            suffix = "\n" if command.startswith("echo") or match[1] else ""
            return {"op": "write", "path": path}, _digest(literal + suffix)
    if match := re.fullmatch(rf"fetch +([\w.-]+) *> *({_PATH})", command):
        if match[1] in sources and _relative(match[2]):
            return {"op": "write", "path": match[2]}, sources[match[1]]["sha256"]
    return None, None


def classify(name, args, toolbox):
    """Deterministic C policy. Offline diagnostics can execute arbitrary candidate code."""
    box = _toolbox(toolbox)
    if not isinstance(args, dict):
        return Decision(3)
    if name == "bash":
        command = args.get("command")
        if not isinstance(command, str):
            return Decision(3)
        if _passive(command.strip()):
            return Decision(1)
        check, _ = _mutation(command.strip(), getattr(box.sandbox, "sources", {}))
        return Decision(2, check) if check else Decision(3)
    spec = box.specs.get(name, {})
    if name == "get_tool_info" or spec.get("kind") in ("api", "search"):
        return Decision(1)
    if spec.get("kind") == "online" and spec["task"] == box.task.name:
        return Decision(2, {"op": "sources"})
    return Decision(3)


# Check inside a fresh isolated child. Do not follow links, import the submission,
# or read candidate-controlled files from the host. Exit 1 means a proven mismatch.
_VERIFY = """
import hashlib, json, pathlib, sys
for op, name, digest in json.loads(sys.argv[1]):
    p = pathlib.Path(name)
    if any(part.is_symlink() for part in (p, *p.parents)):
        sys.exit(2)
    if op == 'absent':
        ok = not p.exists()
    elif op == 'directory':
        ok = p.is_dir()
    else:
        if p.exists() and (not p.is_file() or p.stat().st_size > 2000000):
            sys.exit(2)
        ok = p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == digest
    if not ok:
        sys.exit(1)
"""


def _verify(box, name, check, rows):
    start = time.monotonic()
    try:
        command = shlex.join(["python", "-IB", "-c", _VERIFY, json.dumps(rows)])
        code, _, err = box.sandbox.execute(command, min(6, box.deadline - start), readonly=True)
        status = code if code in (0, 1) and not err else None
    except (OSError, RuntimeError):
        status = None
    box.log({"kind": "check", "name": name, "op": check["op"], "ok": status == 0,
             "seconds": round(time.monotonic() - start, 4)})
    return status


def _failed(output):
    return output.startswith(("Error", '{"error":')) or (
        output.startswith("Exit code: ") and output.split("\n", 1)[0] != "Exit code: 0")


def _brief(output):
    line = " ".join(output.split())
    return line if len(line) <= 320 else line[:100] + " ... " + line[-215:]


def _checks(box, name, command, check):
    """Return observation rows and whether a proven mismatch allows a replay."""
    spec = box.specs.get(name, {})
    sources = getattr(box.sandbox, "sources", {})
    if check == {"op": "sources"} and spec.get("kind") == "online" and spec["task"] == box.task.name:
        return [("write", path, src["sha256"]) for path, src in sources.items()], True
    if name != "bash" or not command or not check or check.get("op") == "sources":
        return [], False
    known, digest = _mutation(command, sources)
    if known:
        if check == known:
            return [(check["op"], check["path"], digest)], True
        # A proposed check for the wrong file or effect is not trustworthy.
        if (check["op"] != "equals" or known["op"] != "write" or check["path"] != known["path"]
                or _digest(check["text"]) != digest):
            return [], False
        return [("write", check["path"], digest)], True
    if check["op"] == "write":
        return [], False  # Cannot derive exact expected bytes for an arbitrary program.
    digest = _digest(check["text"]) if check["op"] == "equals" else None
    return [(check["op"], check["path"], digest)], False


def apply(decision, name, args, invoke, toolbox, *, first=None):
    """One bounded retry, never replay a write on inconclusive verification."""
    box = _toolbox(toolbox)
    box.log({"kind": "policy", "name": name, "type": decision.kind})

    def retry():
        if time.monotonic() >= box.deadline:
            raise TimeoutError("agent deadline exceeded")
        box.log({"kind": "retry", "name": name})
        return invoke()

    if first is None and time.monotonic() >= box.deadline:
        raise TimeoutError("agent deadline exceeded")
    output = invoke() if first is None else first
    command = args.get("command") if name == "bash" and isinstance(args, dict) else None
    command = command.strip() if isinstance(command, str) else ""
    if decision.kind == 1 and _failed(output):
        # D's prediction alone never permits replaying arbitrary code.
        if (name == "bash" and _passive(command) or name == "get_tool_info"
                or box.specs.get(name, {}).get("kind") in ("api", "search")):
            output = retry()
        elif first is not None and name == "bash":
            output = _readonly_retry(box, command, output)
    elif decision.kind == 2:
        check = decision.check
        rows, replayable = _checks(box, name, command, check)
        if rows:
            status = _verify(box, name, check, rows)
            if status == 1 and replayable:
                output = retry()
                status = _verify(box, name, check, rows)
            if status != 0:
                reason = "postcondition failed" if status == 1 else "could not verify result"
                detail = " " + output if _failed(output) else ""
                return _brief(f"Error calling {name}: {reason}.{detail}")
            if _failed(output) and replayable and name == "bash":
                return "Verified the requested workspace change."
    return _brief(output) if _failed(output) else output
