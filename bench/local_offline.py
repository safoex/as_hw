"""Small probes of the current submission. Run only inside the trial sandbox."""
from contextlib import closing, redirect_stdout
from functools import wraps
import json
from pathlib import Path
import runpy
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from wsgiref.util import setup_testing_defaults


def _error(exc):
    info = {"error": type(exc).__name__, "message": str(exc)[:500]}
    if hasattr(exc, "code"):
        info["code"] = str(exc.code)[:80]
    return info


def _probe(fn):
    @wraps(fn)
    def observe(*args, **kwargs):
        if not all(isinstance(value, str) for value in (*args, *kwargs.values())):
            return {"error": "TypeError", "message": "All probe arguments must be strings"}
        # The isolated interpreter doesn't include cwd. Support local helper
        # imports without importing through the host's benchmark package.
        original = sys.path.copy()
        sys.path.append(str(Path.cwd()))
        try:
            with redirect_stdout(sys.stderr):
                result = fn(*args, **kwargs)
            data = json.dumps(result, default=repr)
            if len(data) > 8000:
                return {"truncated": True, "preview": data[:4000]}
            return json.loads(data)
        except Exception as exc:
            return _error(exc)
        finally:
            sys.path[:] = original

    return observe


@_probe
def probe_rollout(targets: str):
    """Run the planner CLI on the local manifest and group its runs by worker."""
    argv = [sys.executable, "-B", "rollout.py", "release.json", *shlex.split(targets)]
    with tempfile.TemporaryFile(dir=".") as out, tempfile.TemporaryFile(dir=".") as err:
        proc = subprocess.run(argv, stdout=out, stderr=err, timeout=5)
        out.seek(0)
        err.seek(0)
        raw = out.read(5000).decode(errors="replace")
        result = {"exit_code": proc.returncode, "stderr": err.read(1500).decode(errors="replace")}
    try:
        result["plan"] = json.loads(raw)
    except ValueError:
        result["stdout"] = raw
        return result
    timeline = {}
    try:
        for run in result["plan"]["runs"]:
            timeline.setdefault(str(run["worker"]), []).append(
                f'{run["start"]}-{run["end"]} {run["job"]}')
        result["timeline"] = timeline
    except (KeyError, TypeError) as exc:
        result["timeline_error"] = _error(exc)
    return result


def _snapshot(db):
    tables = {}
    for table in ("circulation", "members", "loans"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            cursor = db.execute(f"SELECT * FROM {table} LIMIT 8")
            tables[table] = {"columns": [c[0] for c in cursor.description], "rows": cursor.fetchall()}
    return {"version": db.execute("PRAGMA user_version").fetchone()[0],
            "in_transaction": db.in_transaction, "tables": tables}


@_probe
def probe_lending(copy: str, email: str, day: str):
    """Trace the public lending API against a fresh in-memory sample."""
    desk = runpy.run_path("desk.py")
    stages = []
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(Path("sample.sql").read_text())
        ticket = None
        for action in ("upgrade", "upgrade", "checkout", "checkin"):
            stage = {"action": action}
            stages.append(stage)
            try:
                if action == "checkout":
                    ticket = desk[action](db, copy, email, day)
                    stage["ticket"] = ticket
                elif action == "checkin":
                    desk[action](db, ticket, day)
                else:
                    desk[action](db)
            except Exception as exc:
                stage.update(_error(exc))
            try:
                stage.update(_snapshot(db))
            except sqlite3.Error as exc:
                stage["snapshot_error"] = _error(exc)
            if "error" in stage or "snapshot_error" in stage:
                break
    return {"stages": stages}


@_probe
def probe_profiles(text: str, name: str):
    """Resolve supplied profile text, falling back to the local example."""
    resolve = runpy.run_path("profiles.py")["resolve"]
    return {"resolved": resolve(text or Path("example.ini").read_text(), name)}


@_probe
def probe_telemetry(chunks: str):
    """Feed separated hex chunks and re-encode the decoder's actual records."""
    codec = runpy.run_path("telemetry.py")
    decoder = codec["Decoder"]()
    trace = []
    for part in chunks.split("|"):
        event = {"index": len(trace), "records": []}
        trace.append(event)
        try:
            for channel, payload in decoder.feed(bytes.fromhex(part)):
                record = {"channel": channel, "payload_hex": payload.hex(" ")}
                event["records"].append(record)
                try:
                    record["encoded_hex"] = codec["encode"](channel, payload).hex(" ")
                except Exception as exc:
                    record["encode_error"] = _error(exc)
            event["rejected"] = decoder.rejected
        except Exception as exc:
            event.update(_error(exc))
            return {"feeds": trace}
    decoder.finish()
    return {"feeds": trace, "rejected_after_finish": decoder.rejected}


@_probe
def probe_download(method: str, path: str, byte_range: str, if_none_match: str, if_range: str):
    """Issue a single WSGI request without opening a socket."""
    make_app = runpy.run_path("downloads.py")["make_app"]
    app = make_app({"/preview": (b"example!", "text/plain", '"edition-1"'),
                    "/empty": (b"", "text/plain", '"edition-0"')})
    env = {"REQUEST_METHOD": method, "PATH_INFO": path}
    for key, value in (("HTTP_RANGE", byte_range), ("HTTP_IF_NONE_MATCH", if_none_match),
                       ("HTTP_IF_RANGE", if_range)):
        if value:
            env[key] = value
    setup_testing_defaults(env)
    calls = []

    def start_response(status, headers, exc_info=None):
        calls.append({"status": status, "headers": headers})

    chunks = app(env, start_response)
    try:
        body = b"".join(chunks)
    finally:
        if hasattr(chunks, "close"):
            chunks.close()
    return {"responses": calls, "body_hex": body.hex(" "), "body": body.decode(errors="replace")}


TOOLS = {probe.__name__: probe for probe in
         (probe_rollout, probe_lending, probe_profiles, probe_telemetry, probe_download)}
