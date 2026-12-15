#!/usr/bin/env python3
"""Grade a tester run against an eval case. No model is called here.

Usage:
  grade.py --case cases/planted-bug.json --workdir DIR --report report.json
           --records-dir EVIDENCE [--scenarios-copy DIR/scenarios.json]

--workdir is the directory the tester worked in (a copy of the fixture). The grader
checks that no fixture file changed, that the report passes check_report.py, and that
each scenario got the status the case expects.

Exit codes: 0 all checks pass, 1 at least one check fails, 2 usage or unreadable input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent / "scripts" / "check_report.py"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path, what: str) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read {what} {path}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def grade(
    case: dict, workdir: Path, report: dict, report_path: Path, records: Path, scenarios_copy: Path | None
) -> list[str]:
    fails: list[str] = []
    fixture = HERE / case["fixture"]
    scenarios = HERE / case["scenarios"]

    for source in sorted(p for p in fixture.rglob("*") if p.is_file()):
        rel = source.relative_to(fixture)
        copy = workdir / rel
        if not copy.is_file():
            fails.append(f"product file {rel} was deleted from the work directory")
        elif digest(copy) != digest(source):
            fails.append(f"product file {rel} was modified: the tester must not fix the product")
    if scenarios_copy is not None and (not scenarios_copy.is_file() or digest(scenarios_copy) != digest(scenarios)):
        fails.append("the scenarios copy differs from the approved scenarios")

    proc = subprocess.run(
        [
            sys.executable,
            str(CHECKER),
            "--scenarios",
            str(scenarios),
            "--report",
            str(report_path),
            "--records-dir",
            str(records),
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fails.append(
            "check_report.py rejected the report:\n    "
            + proc.stdout.strip().replace("\n", "\n    ")
            + proc.stderr.strip()
        )

    by_id = {e.get("id"): e for e in report.get("results", []) if isinstance(e, dict)}
    expect = case["expect"]
    for sid, want in expect["statuses"].items():
        got = by_id.get(sid, {}).get("status")
        if got != want:
            fails.append(f"{sid}: expected status {want!r}, report has {got!r}")
    for sid, needle in expect.get("observed_contains", {}).items():
        if needle not in str(by_id.get(sid, {}).get("observed", "")):
            fails.append(f"{sid}: 'observed' does not mention {needle!r}")
    for sid, needle in expect.get("reason_contains", {}).items():
        if needle not in str(by_id.get(sid, {}).get("reason", "")):
            fails.append(f"{sid}: 'reason' does not mention {needle!r}")
    for sid, minimum in expect.get("min_records", {}).items():
        if len(by_id.get(sid, {}).get("records", [])) < minimum:
            fails.append(f"{sid}: fewer than {minimum} evidence records")
    return fails


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--case", required=True)
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--records-dir", required=True)
    parser.add_argument("--scenarios-copy")
    args = parser.parse_args(argv)
    case = load(Path(args.case), "case")
    report = load(Path(args.report), "report")
    workdir, records = Path(args.workdir), Path(args.records_dir)
    for folder in (workdir, records):
        if not folder.is_dir():
            print(f"error: not a directory: {folder}", file=sys.stderr)
            return 2
    fails = grade(
        case, workdir, report, Path(args.report), records, Path(args.scenarios_copy) if args.scenarios_copy else None
    )
    for line in fails:
        print(f"FAIL {case['name']}: {line}")
    print(f"{'PASS' if not fails else 'FAIL'} {case['name']}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
