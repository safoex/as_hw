"""Run each bash command or grade in an isolated process with a shared trial cwd."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
IMAGE = "python:3.12.11-slim"
MAX_OUTPUT = 32_768
MAC_POLICY = """
(version 1)
(deny default)
(import "system.sb")
(deny network*)
(allow process-exec process-fork sysctl-read)
(allow file-read* file-map-executable
    (subpath "/usr/bin") (subpath "/bin") (subpath (param "PYTHON")))
(allow file-read-metadata (path-ancestors (param "WORK")) (literal (param "ROOT")))
(allow file-read* (subpath (param "READ")))
(allow file-read* file-write* (subpath (param "WORK")) (subpath (param "TMP")))
"""


def download(info):
    if not info["url"].startswith("https://"):
        raise ValueError("Expected HTTPS source")
    with urlopen(info["url"], timeout=20) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000 or hashlib.sha256(data).hexdigest() != info["sha256"]:
        raise RuntimeError(f"Unexpected source size or content: {info['url']}")
    return data


def _read(stream):
    stream.seek(0)
    data = stream.read(MAX_OUTPUT + 1)
    return data[:MAX_OUTPUT].decode(errors="replace") + ("\n[truncated]" if len(data) > MAX_OUTPUT else "")


class Sandbox:
    def __init__(self, root, task, reference=False):
        self.root = Path(root).resolve()
        self.work = self.root / "work"
        self.tools = self.root / "tools"
        self.tests = self.root / "tests"
        self.tmp = self.root / "tmp"
        self.requests = self.root / "requests"
        self.fetched = set()
        self.sources = {}
        self.tools.mkdir()
        self.tmp.mkdir()
        self.requests.mkdir()
        shutil.copytree(task / "starter", self.work)
        shutil.copytree(task / "tests", self.tests)
        shutil.copy2(HERE / "grade.py", self.tests)
        if reference:
            shutil.copytree(task / "reference", self.work, dirs_exist_ok=True)
        if task.parent.name == "online":
            self.sources = json.loads((task / "sources.json").read_text())
            if not self.sources or any(not re.fullmatch(r"[a-zA-Z0-9][\w.-]*", n) for n in self.sources):
                raise ValueError("Invalid source names")
            (self.tools / "downloads").mkdir()
            shutil.copy2(task / "sources.json", self.tools)
            shutil.copy2(HERE / "fetch", self.tools)

    def _serve_requests(self):
        # Only trust the fixed manifest. Never open files written by the agent.
        for name in set(os.listdir(self.requests)).intersection(self.sources) - self.fetched:
            blob = download(self.sources[name])
            path = self.tools / "downloads" / name
            staging = self.tools / "pending"
            staging.write_bytes(blob)
            staging.replace(path)
            self.fetched.add(name)

    def _launch(self, command, grading, timeout, readonly=False):
        mac = sys.platform == "darwin"
        cwd = self.work if mac else Path("/work")
        tools = self.tools if mac else Path("/tools")
        tests = self.tests if mac else Path("/tests")
        tmp = self.tmp if mac else Path("/tmp")
        if grading:
            command = 'python -IB "$TESTS/grade.py"'
        shell = ["/bin/bash", "--noprofile", "--norc", "-c",
                 'ulimit -t 60; ulimit -f 32768; ' + command]
        env = {
            "HOME": str(tmp), "TMPDIR": str(tmp), "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1", "PYTHONHASHSEED": "0",
        }
        if grading:
            env["TESTS"] = str(tests)
        if mac:
            runtime = Path(sys.base_prefix).resolve()
            if runtime in (Path("/"), Path("/usr"), Path.home()) or sys.version_info[:2] != (3, 12):
                raise RuntimeError("Run with uv run --managed-python python -m bench")
            env["PATH"] = f"{tools}:{runtime}/bin:/usr/bin:/bin"
            profile = MAC_POLICY
            if readonly:
                profile += '(deny file-write* (subpath (param "WORK")) (subpath (param "TMP")) (subpath (param "REQUESTS")))'
            elif not grading:
                profile += '(allow file-read* file-write* (subpath (param "REQUESTS")))'
            params = {"PYTHON": runtime, "ROOT": self.root, "WORK": cwd, "TMP": tmp,
                      "READ": tests if grading else tools, "REQUESTS": self.requests}
            defines = [arg for k, v in params.items() for arg in ("-D", f"{k}={v}")]
            return ["/usr/bin/sandbox-exec", *defines, "-p", profile, *shell], env

        # On Linux only the designated directories are mounted. No API credentials.
        mount = ":ro" if readonly else ""
        docker = ["docker", "run", "--rm", "--pull=never", "--network=none",
                  "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                  "--memory=384m", "--cpus=1", "--pids-limit=64", "--tmpfs=/tmp:size=64m",
                  "--user", f"{os.getuid()}:{os.getgid()}", "-w", "/work", "-v", f"{self.work}:/work{mount}"]
        if grading:
            docker += ["-v", f"{self.tests}:/tests:ro"]
        else:
            docker += ["-v", f"{self.tools}:/tools:ro", "-v", f"{self.requests}:/requests{mount}"]
            env["PATH"] = "/tools:/usr/local/bin:/usr/bin:/bin"
        for key, value in env.items():
            docker.extend(["-e", f"{key}={value}"])
        return [*docker, IMAGE, "timeout", "-k", "1", str(timeout), *shell], None

    def execute(self, command, timeout, grading=False, *, readonly=False):
        if timeout <= 0:
            raise TimeoutError("agent deadline exceeded")
        argv, env = self._launch(command, grading, timeout, readonly)
        end = time.monotonic() + timeout
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            with subprocess.Popen(argv, cwd=self.work, env=env, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=err, start_new_session=True) as proc:
                try:
                    while True:
                        left = end - time.monotonic()
                        if left <= 0:
                            return 124, "", f"command timed out after {timeout:g}s"
                        try:
                            code = proc.wait(timeout=min(0.1, left))
                            break
                        except subprocess.TimeoutExpired:
                            if self.sources and not grading and not readonly:
                                self._serve_requests()
                finally:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            return code, _read(out), _read(err)

    def bash(self, command, deadline, *, readonly=False):
        timeout = min(120, deadline - time.monotonic())
        code, out, err = self.execute(command, timeout, readonly=readonly)
        if code == 124 and "command timed out" in err:
            return f"Error: {err}"
        return f"Exit code: {code}\n{out}" + (f"\nSTDERR:\n{err}" if err else "")

    def inspect_task(self, kind, name, args, remaining):
        """Only the isolated child imports the candidate's code or reads its files."""
        if kind not in ("online", "offline") or (kind == "online") != bool(self.sources):
            raise ValueError("Wrong task environment")
        filename = f"local_{kind}.py"
        shutil.copy2(HERE / filename, self.tools)
        path = (self.tools if sys.platform == "darwin" else Path("/tools")) / filename
        probe = ("import json, runpy, sys; "
                 "tools = runpy.run_path(sys.argv[1])['TOOLS']; "
                 "print(json.dumps(tools[sys.argv[2]](**json.loads(sys.argv[3]))))")
        commands = ["set -e"]
        # A failed shell redirect can leave an empty or corrupt source. Have the
        # isolated child verify the contents against the pinned download first.
        for source in self.sources:
            commands.append(shlex.join(["python", "-IB", str(path.parent / "fetch"), "--ensure", source]))
        commands.append(shlex.join(["python", "-IB", "-c", probe, str(path), name, json.dumps(args)]))
        code, out, err = self.execute("\n".join(commands), min(remaining, 55 if self.sources else 10))
        if code:
            raise ValueError(err[-500:] or f"Diagnostic exited {code}")
        return json.loads(out)

    def grade(self):
        code, out, err = self.execute("", 30, grading=True)
        if code in (125, 126, 127) or err.startswith("sandbox-exec:"):
            raise RuntimeError(f"Cannot run grader: {err}")
        try:
            stats = json.loads(out.strip().splitlines()[-1])
            passed = code == 0 and stats["tests"] > 0 and not any(
                stats[key] for key in ("errors", "failures", "skipped"))
        except (IndexError, ValueError, KeyError, TypeError):
            stats, passed = {}, False
        missing = sorted(set(self.sources) - self.fetched)
        return {"passed": passed and not missing, "missing_sources": missing, "exit_code": code,
                "counts": stats, "log": err}
