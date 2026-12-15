#!/usr/bin/env python3
"""Run one command for one scenario and write an evidence record.

The recorder never decides pass or fail. It stores what happened: SHA, command,
start and end, exit code, truncated output (full redacted output stays on disk),
and a hash of every artifact. The tester compares the record with the scenario's
expected result.

Usage:
  record_scenario.py --id S-01 --out-dir EVIDENCE [--sha SHA] [--cwd DIR]
      [--timeout SECONDS] [--max-chars N] [--artifact FILE ...] -- COMMAND [ARG ...]

Exit codes: 0 record written (whatever the command did), 2 usage or I/O error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import ID_RE, iso, redact, sha256_file, utc_now

CAPTURE_CAP = 20 * 1024 * 1024


class UsageError(Exception):
    pass


FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


def resolve_sha(sha: str | None, cwd: Path) -> str:
    """The SHA of the work tree under test. A SHA given by the caller must equal it."""
    if sha is not None and not FULL_SHA.match(sha):
        raise UsageError(f"--sha {sha!r} is not a full SHA: use 40 lowercase hex characters, or drop --sha")
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=15, check=True
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UsageError(
            f"cannot confirm the SHA under test: {cwd} is not a git work tree, or git failed ({exc}). "
            "Run the scenario inside the work tree checked out at the SHA under test."
        ) from exc
    head = out.stdout.strip()
    if sha is not None and sha != head:
        raise UsageError(
            f"--sha {sha} does not match the work tree, which is at {head}. "
            f"Check out {sha} in {cwd}, or drop --sha to record {head}."
        )
    return head


def next_attempt(scenario_dir: Path) -> int:
    n = 1
    while (scenario_dir / f"attempt-{n}.json").exists():
        n += 1
    return n


def read_capped(path: Path) -> tuple[str, bool]:
    with path.open("rb") as handle:
        data = handle.read(CAPTURE_CAP + 1)
    return data[:CAPTURE_CAP].decode("utf-8", errors="replace"), len(data) > CAPTURE_CAP


def excerpt(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    half = limit // 2
    cut = len(text) - limit
    return f"{text[:half]}\n[... {cut} chars omitted; full output on disk ...]\n{text[-half:]}", True


def run_command(argv: list[str], cwd: Path, timeout: float) -> dict:
    with tempfile.TemporaryDirectory(prefix="acceptance-raw-") as raw:
        out_path, err_path = Path(raw, "out"), Path(raw, "err")
        result = {"exit_code": None, "timed_out": False, "spawn_error": None}
        started = utc_now()
        with out_path.open("wb") as out, err_path.open("wb") as err:
            try:
                proc = subprocess.Popen(
                    argv, cwd=cwd, stdout=out, stderr=err, stdin=subprocess.DEVNULL, start_new_session=True
                )
            except OSError as exc:
                result["spawn_error"] = f"{type(exc).__name__}: {exc}"
                proc = None
            if proc is not None:
                try:
                    result["exit_code"] = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    result["timed_out"] = True
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
        ended = utc_now()
        stdout, out_cut = read_capped(out_path)
        stderr, err_cut = read_capped(err_path)
    result.update(started=started, ended=ended, stdout=stdout, stderr=stderr, capture_truncated=out_cut or err_cut)
    return result


def store_artifacts(paths: list[str], scenario_dir: Path, attempt: int, out_dir: Path) -> list[dict]:
    stored = []
    folder = scenario_dir / f"artifacts-{attempt}"
    for raw in paths:
        source = Path(raw)
        if not source.is_file():
            raise UsageError(f"artifact not found or not a file: {source}")
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / source.name
        if target.exists():
            raise UsageError(f"two artifacts share the file name {source.name!r}; rename one")
        redactions, mode = 0, "binary-not-inspected"
        try:
            text = source.read_text(encoding="utf-8")
            clean, redactions = redact(text)
            target.write_text(clean, encoding="utf-8")
            mode = "text-redacted"
        except UnicodeDecodeError:
            shutil.copyfile(source, target)
        stored.append(
            {
                "path": target.relative_to(out_dir).as_posix(),
                "source": str(source),
                "sha256": sha256_file(target),
                "bytes": target.stat().st_size,
                "handling": mode,
                "redactions": redactions,
            }
        )
    return stored


def record(args: argparse.Namespace, argv: list[str]) -> Path:
    cwd = Path(args.cwd).resolve()
    if not cwd.is_dir():
        raise UsageError(f"--cwd is not a directory: {cwd}")
    out_dir = Path(args.out_dir).resolve()
    sha = resolve_sha(args.sha, cwd)
    scenario_dir = out_dir / args.id
    scenario_dir.mkdir(parents=True, exist_ok=True)
    attempt = next_attempt(scenario_dir)

    run = run_command(argv, cwd, args.timeout)
    streams, total_redactions = {}, 0
    for name in ("stdout", "stderr"):
        clean, count = redact(run[name])
        total_redactions += count
        log = scenario_dir / f"{name}-{attempt}.log"
        log.write_text(clean, encoding="utf-8")
        short, cut = excerpt(clean, args.max_chars)
        streams[name] = {
            "excerpt": short,
            "excerpt_truncated": cut,
            "path": log.relative_to(out_dir).as_posix(),
            "sha256": sha256_file(log),
            "chars": len(clean),
        }
    command, cmd_redactions = redact(json.dumps(argv))
    artifacts = store_artifacts(args.artifact or [], scenario_dir, attempt, out_dir)

    data = {
        "schema": 1,
        "scenario_id": args.id,
        "attempt": attempt,
        "sha": sha,
        "command": json.loads(command),
        "cwd": str(cwd),
        "started_at": iso(run["started"]),
        "ended_at": iso(run["ended"]),
        "duration_s": round((run["ended"] - run["started"]).total_seconds(), 3),
        "exit_code": run["exit_code"],
        "timed_out": run["timed_out"],
        "spawn_error": run["spawn_error"],
        "capture_truncated": run["capture_truncated"],
        "stdout": streams["stdout"],
        "stderr": streams["stderr"],
        "artifacts": artifacts,
        "redactions": total_redactions + cmd_redactions,
    }
    path = scenario_dir / f"attempt-{attempt}.json"
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--id", required=True, help="scenario id, for example S-01")
    parser.add_argument("--out-dir", required=True, help="evidence directory")
    parser.add_argument("--sha", help="SHA under test; must equal git rev-parse HEAD in --cwd (default: that value)")
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds, default 300")
    parser.add_argument(
        "--max-chars", type=int, default=4000, help="characters of each stream kept in the record, default 4000"
    )
    parser.add_argument("--artifact", action="append", help="file to hash and keep; repeatable")
    if "--" not in argv:
        parser.error("put the command after '--', for example: -- ./run.sh --flag")
    split = argv.index("--")
    args, command = parser.parse_args(argv[:split]), argv[split + 1 :]
    if not command:
        parser.error("the command after '--' is empty")
    if not ID_RE.match(args.id):
        parser.error(f"invalid --id {args.id!r}: use letters, digits, '.', '_' or '-'")
    if args.timeout <= 0 or args.max_chars < 100:
        parser.error("--timeout must be > 0 and --max-chars must be >= 100")
    try:
        path = record(args, command)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: cannot write evidence under {args.out_dir}: {exc}", file=sys.stderr)
        return 2
    data = json.loads(path.read_text(encoding="utf-8"))
    print(
        json.dumps(
            {
                "record": str(path),
                "exit_code": data["exit_code"],
                "timed_out": data["timed_out"],
                "attempt": data["attempt"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
