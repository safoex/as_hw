"""Save and verify only the local plans, planned trial data and per-agent reports."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from .compare import BATCHES, FOLD_BATCHES, POLICY_BATCHES

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = (*BATCHES, *POLICY_BATCHES, *FOLD_BATCHES)
TRACE = re.compile(r"trace-([1-9][0-9]*)\.jsonl")
SECRET = re.compile(
    rb"\b(?:sk-or-v\d+-[a-z0-9_-]+|sk-[a-z0-9_-]{20,}|gh[pousr]_[a-z0-9]{20,}|github_pat_[a-z0-9_]{20,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|xox[baprs]-[a-z0-9-]{15,}|Bearer\s+[\w./+=-]{12,})"
    rb"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"""|\b(?:[a-z0-9_]*api[_-]?key|access_token|authorization|client_secret)["'\\ ]*[:=]["'\\ ]*[\w./+=-]{12,}""",
    re.I,
)


def _path(value):
    path = Path(os.path.abspath(value))
    for part in (path, *path.parents):
        # macOS places temporary files under these system aliases.
        if part.is_symlink() and part not in (Path("/tmp"), Path("/var")):
            raise ValueError(f"Refusing a symbolic link at {part}")
    return path.resolve()


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file at {path}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Refusing linked or nonregular file at {path}")
        data = stream.read()
    if SECRET.search(data):
        raise ValueError(f"Possible credential in {path.name}. Nothing published.")
    return data


def _metadata(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _write(zf, name, data):
    # Stable timestamps allow byte-for-byte regeneration of an unchanged snapshot.
    zf.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def _portable_trace(data):
    """Normalize macOS home and per-user scratch paths in the shared copy only."""
    data = re.sub(rb"/Users/[a-zA-Z0-9._-]+", b"/Users/agent", data)
    return re.sub(rb"(?:/private)?/var/folders/[\w-]+/[\w-]+", b"/var/folders/user/temp", data)


def _pack(zf, root, partial, portable, arms):
    files, variants = {}, {}
    totals = Counter()
    expected = None

    def add(path, *, live=False):
        data = _read(path)
        if portable and path.suffix == ".jsonl":
            data = _portable_trace(data)
        # A writer can be between writes of a single JSONL event.
        if live and not data.endswith(b"\n"):
            data = data[:data.rfind(b"\n") + 1]
        name = path.relative_to(root).as_posix()
        if name in files:
            raise ValueError(f"Duplicate archive entry {name}")
        files[name] = _metadata(data)
        _write(zf, name, data)
        return data

    for arm in arms:
        folder = root / arm
        if folder.is_symlink():
            raise ValueError(f"Linked variant {arm}")
        jobs = json.loads(add(folder / "plan.json"))["jobs"]
        ids = {job["id"] for job in jobs}
        if (not jobs or len(ids) != len(jobs)
                or any(not re.fullmatch(r"[a-zA-Z0-9][\w.-]*", name, re.ASCII) for name in ids)
                or len({name.casefold() for name in ids}) != len(ids)):
            raise ValueError(f"Unsafe, empty or duplicate job list in {arm}")
        if expected is not None and ids != expected:
            raise ValueError(f"Unmatched plan in {arm}")
        expected = ids
        counts = Counter(planned=len(jobs), recorded=0, traces=0, scored=0, errors=0)
        for job in jobs:
            dest = folder / job["id"]
            if dest.is_symlink():
                raise ValueError(f"Linked job directory in {arm}")
            result_path = dest / "result.json"
            row = None
            if result_path.exists() or result_path.is_symlink():
                row = json.loads(add(result_path))
                if (any(row.get(key) != value for key, value in job.items())
                        or type(row.get("attempt")) is not int or row["attempt"] < 1):
                    raise ValueError(f"Result does not match the plan at {result_path}")
            traces = {}
            if dest.exists():
                for path in dest.iterdir():
                    if match := TRACE.fullmatch(path.name):
                        traces[int(match[1])] = path
            if sorted(traces) != list(range(1, len(traces) + 1)) or row and row["attempt"] > len(traces):
                raise ValueError(f"Missing trace in {dest}")
            recorded = bool(row and row["attempt"] == len(traces))
            if not recorded and not partial:
                raise ValueError(f"Unfinished trial at {dest}. Use --partial to save a checkpoint.")
            if recorded:
                counts["recorded"] += 1
                counts["errors" if row["status"] == "error" else "scored"] += 1
            for number, path in sorted(traces.items()):
                live = not recorded and number == len(traces)
                data = add(path, live=live)
                if recorded and number == row["attempt"] and not data.endswith(b"\n"):
                    raise ValueError(f"Empty or truncated final trace at {path}")
                counts["traces"] += 1
        for name in ("summary.json", "runs.csv"):
            path = folder / name
            if path.exists() or path.is_symlink():
                add(path)
        variants[arm] = dict(counts)
        totals.update(counts)
    manifest = {"version": 1, **totals, "complete": totals["recorded"] == totals["planned"],
                "variants": variants, "files": files}
    if portable:
        manifest["normalized_paths"] = True
    blob = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    _write(zf, "manifest.json", blob)
    return manifest


def verify(path, manifest):
    """Reopen the completed ZIP, validating each CRC and the original byte count and hash."""
    with ZipFile(path) as zf:
        names = [*manifest["files"], "manifest.json"]
        if sorted(zf.namelist()) != sorted(names) or json.loads(zf.read("manifest.json")) != manifest:
            raise ValueError("Archive index or manifest mismatch")
        for name, metadata in manifest["files"].items():
            if _metadata(zf.read(name)) != metadata:
                raise ValueError(f"Archive verification failed for {name}")


def create_archive(results, out, *, partial=False, portable=False, lightning_rerun=False):
    """Replace the target only after every archived member has been read back."""
    root, target = _path(results), _path(out)
    if target.is_relative_to(root) or target.suffix.lower() != ".zip":
        raise ValueError("Use a .zip destination outside the source directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        with staging.open("w+b") as stream:
            with ZipFile(stream, "w") as zf:
                arms = ("baseline", "combined") if lightning_rerun else VARIANTS
                manifest = _pack(zf, root, partial, portable, arms)
            stream.flush()
            os.fsync(stream.fileno())
        verify(staging, manifest)
        staging.replace(target)
        return manifest
    finally:
        staging.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results" / "once")
    parser.add_argument("--out", type=Path, default=ROOT / "report" / "traces.zip")
    parser.add_argument("--partial", action="store_true", help="include unfinished attempts up to their last complete line")
    parser.add_argument("--portable", action="store_true", help="normalize macOS home and temporary path prefixes")
    args = parser.parse_args(argv)
    try:
        result = create_archive(args.results, args.out, partial=args.partial, portable=args.portable)
    except (OSError, ValueError, BadZipFile, KeyError, TypeError) as exc:
        parser.exit(1, f"Archive failed. {exc}\n")
    print(f"{result['recorded']}/{result['planned']} trials recorded, {result['traces']} traces, "
          f"{result['errors']} errors. Verified {args.out}")


if __name__ == "__main__":
    main()
