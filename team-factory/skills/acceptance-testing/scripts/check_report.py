#!/usr/bin/env python3
"""Check that an acceptance report covers every approved scenario, with evidence.

Usage:
  check_report.py --scenarios scenarios.json --report report.json --records-dir EVIDENCE
  check_report.py --scenarios scenarios.json --hash-only

scenarios.json: {"scenarios": [{"id", "title", "expected", "expect_exit" (default 0),
                                "depends_on" (optional list of ids)}]}
report.json:    {"sha", "scenarios_sha256", "contract_gaps" (optional),
                 "results": [{"id", "status", "expected", "observed", "reason", "records"}]}
status is one of: passed, failed, blocked, not_run.

Exit codes: 0 report valid, 1 report violates a rule (each violation printed),
2 usage or unreadable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import ID_RE, STATUSES, redact, sha256_file

ATTEMPT_RE = re.compile(r"^attempt-\d+\.json$")


class InputError(Exception):
    pass


def load_json(path: Path, what: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise InputError(f"cannot read {what} {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"{what} {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise InputError(f"{what} {path} must be a JSON object")
    return data


def load_scenarios(path: Path) -> dict[str, dict]:
    items = load_json(path, "scenarios file").get("scenarios")
    if not isinstance(items, list) or not items:
        raise InputError(f"{path}: 'scenarios' must be a non-empty list")
    out: dict[str, dict] = {}
    for item in items:
        sid = item.get("id") if isinstance(item, dict) else None
        if not isinstance(sid, str) or not ID_RE.match(sid):
            raise InputError(f"{path}: every scenario needs a valid string 'id', got {sid!r}")
        if sid in out:
            raise InputError(f"{path}: duplicate scenario id {sid}")
        if not isinstance(item.get("expected"), str) or not item["expected"].strip():
            raise InputError(f"{path}: scenario {sid} has no 'expected' text")
        out[sid] = item
    return out


def inside(root: Path, rel: str) -> Path | None:
    target = (root / rel).resolve()
    return target if target == root or root in target.parents else None


def check_record(root: Path, rel: str, sid: str, sha: str, out: list[str], warn: list[str]) -> dict | None:
    where = f"{sid}: record {rel}"
    path = inside(root, rel) if isinstance(rel, str) else None
    if path is None:
        out.append(f"{where} is outside the evidence directory or not a string")
        return None
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        out.append(f"{where} cannot be read as JSON ({exc})")
        return None
    if rec.get("scenario_id") != sid:
        out.append(f"{where} belongs to scenario {rec.get('scenario_id')!r}, not {sid}")
    if rec.get("sha") != sha:
        out.append(f"{where} was recorded at SHA {rec.get('sha')!r}, report says {sha!r}")
    for stream in ("stdout", "stderr"):
        info = rec.get(stream) or {}
        log = inside(root, info.get("path", ""))
        if log is None or not log.is_file():
            out.append(f"{where}: {stream} log {info.get('path')!r} is missing")
        elif sha256_file(log) != info.get("sha256"):
            out.append(f"{where}: {stream} log changed after recording (hash mismatch)")
        elif redact(log.read_text(encoding="utf-8", errors="replace"))[0] != log.read_text(
            encoding="utf-8", errors="replace"
        ):
            out.append(f"{where}: {stream} log still contains a secret or personal datum")
    for art in rec.get("artifacts", []):
        file = inside(root, art.get("path", ""))
        if file is None or not file.is_file():
            out.append(f"{where}: artifact {art.get('path')!r} is missing")
            continue
        if sha256_file(file) != art.get("sha256"):
            out.append(f"{where}: artifact {art['path']} changed after recording (hash mismatch)")
        if art.get("handling") == "binary-not-inspected":
            warn.append(
                f"{where}: binary artifact {art['path']} was not scanned; "
                "a person or the tester must inspect it for personal data"
            )
    return rec


def omitted_attempts(root: Path, sid: str, listed: list[str]) -> list[str]:
    """Attempt files on disk for this scenario that the report does not list."""
    folder = root / sid
    if not folder.is_dir():
        return []
    named = {inside(root, rel) for rel in listed if isinstance(rel, str)}
    return sorted(
        path.name
        for path in folder.glob("attempt-*.json")
        if ATTEMPT_RE.match(path.name) and path.resolve() not in named
    )


# The same closed shape the factory enforces when it reads the report (src/factory/verify/evidence.py).
REPORT_KEYS = frozenset({"sha", "scenarios_sha256", "contract_gaps", "results"})
RESULT_KEYS = frozenset({"id", "status", "expected", "observed", "reason", "records"})


def check(scenarios: dict[str, dict], scen_hash: str, report: dict, root: Path) -> tuple[list[str], list[str]]:
    bad: list[str] = []
    warn: list[str] = []
    if extra := sorted(set(report) - REPORT_KEYS):
        bad.append(f"report has a field outside the shape: {', '.join(extra)}; put notes in contract_gaps")
    sha = report.get("sha")
    if not isinstance(sha, str) or not sha.strip():
        bad.append("report has no 'sha' (the revision under test)")
        sha = ""
    if report.get("scenarios_sha256") != scen_hash:
        bad.append(
            "report 'scenarios_sha256' does not match the approved scenarios file "
            f"(expected {scen_hash}); the scenarios were changed or the field is missing"
        )
    results = report.get("results")
    if not isinstance(results, list):
        bad.append("report 'results' must be a list")
        return bad, warn

    seen: dict[str, dict] = {}
    for entry in results:
        sid = entry.get("id") if isinstance(entry, dict) else None
        if sid not in scenarios:
            bad.append(f"report lists unknown scenario {sid!r}; the tester cannot add scenarios")
        elif sid in seen:
            bad.append(f"{sid}: appears more than once in the report")
        else:
            seen[sid] = entry
        if isinstance(entry, dict) and (extra := sorted(set(entry) - RESULT_KEYS)):
            bad.append(f"{sid}: field outside the shape: {', '.join(extra)}")
    for sid in scenarios:
        if sid not in seen:
            bad.append(
                f"{sid}: approved scenario is missing from the report "
                "(a scenario not executed must still be listed as not_run)"
            )

    for sid, entry in seen.items():
        spec, status = scenarios[sid], entry.get("status")
        if status not in STATUSES:
            bad.append(f"{sid}: status {status!r} is not one of {', '.join(STATUSES)}")
            continue
        if entry.get("expected") != spec["expected"]:
            bad.append(f"{sid}: 'expected' differs from the approved scenario text")
        for field in ("observed",) + (("reason",) if status in ("blocked", "not_run") else ()):
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                bad.append(f"{sid}: status {status} needs a non-empty '{field}'")
        for field in ("observed", "reason"):
            text = entry.get(field)
            if isinstance(text, str) and redact(text)[0] != text:
                bad.append(f"{sid}: '{field}' contains a secret or personal datum; redact it")
        records = entry.get("records") or []
        if status in ("passed", "failed") and not records:
            bad.append(f"{sid}: status {status} needs at least one evidence record")
        if status == "not_run" and records:
            bad.append(f"{sid}: status not_run cannot have records (something was run)")
        for name in omitted_attempts(root, sid, records):
            bad.append(
                f"{sid}: {name} is recorded on disk but is not listed in the report; "
                "list every attempt, a hidden one may be a failure"
            )
        loaded = [check_record(root, r, sid, sha, bad, warn) for r in records]
        expect_exit = spec.get("expect_exit", 0)
        if status == "passed":
            for rec in filter(None, loaded):
                if rec.get("timed_out") or rec.get("exit_code") != expect_exit:
                    bad.append(
                        f"{sid}: marked passed but record attempt-{rec.get('attempt')} "
                        f"has exit_code {rec.get('exit_code')!r} (expected {expect_exit}) "
                        f"or timed out"
                    )
            for dep in spec.get("depends_on", []):
                if seen.get(dep, {}).get("status") != "passed":
                    bad.append(f"{sid}: marked passed but depends on {dep}, which did not pass")

    counts = {s: sum(1 for e in seen.values() if e.get("status") == s) for s in STATUSES}
    if not bad and sum(counts.values()) != len(scenarios):
        bad.append("status counts do not add up to the number of approved scenarios")
    report_counts = ", ".join(f"{k}={v}" for k, v in counts.items())
    print(f"scenarios approved={len(scenarios)} reported={len(seen)} {report_counts}")
    return bad, warn


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--scenarios", required=True)
    parser.add_argument("--report")
    parser.add_argument("--records-dir")
    parser.add_argument("--hash-only", action="store_true", help="print the sha256 of the scenarios file and exit")
    args = parser.parse_args(argv)
    try:
        scen_path = Path(args.scenarios)
        scenarios = load_scenarios(scen_path)
        scen_hash = sha256_file(scen_path)
        if args.hash_only:
            print(scen_hash)
            return 0
        if not args.report or not args.records_dir:
            parser.error("--report and --records-dir are required unless --hash-only is set")
        report = load_json(Path(args.report), "report")
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    root = Path(args.records_dir).resolve()
    if not root.is_dir():
        print(f"error: --records-dir is not a directory: {root}", file=sys.stderr)
        return 2
    bad, warn = check(scenarios, scen_hash, report, root)
    for line in warn:
        print(f"warning: {line}")
    for line in bad:
        print(f"violation: {line}")
    print("REPORT VALID" if not bad else f"REPORT INVALID ({len(bad)} violations)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
