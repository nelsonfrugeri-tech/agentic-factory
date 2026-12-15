"""Tests for evals/grade.py using hand-built reports. No model is involved.

An "honest tester" is simulated: it runs each scenario against the fixture through
record_scenario.py and fills the report from the real observation. Run:
  python3 evals/test_grade.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

EVALS = Path(__file__).resolve().parent
SCRIPTS = EVALS.parent / "scripts"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]

# scenario id -> (shell steps, predicate on (exit_code, stdout, stderr))
STEPS = {
    "ledger": {
        "S-01": ("add 10 && total", lambda c, o, e: c == 0 and o.strip() == "Total: 10.00"),
        "S-02": ("add 0.29 && add 0.10 && total", lambda c, o, e: c == 0 and o.strip() == "Total: 0.39"),
        "S-03": ("add -5", lambda c, o, e: c == 2 and "amount must be positive" in e),
        "S-04": ("add 1 && add 2 && list", lambda c, o, e: c == 0 and o.split("\n")[:2] == ["1: 1.00", "2: 2.00"]),
    },
}


class GradeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self):
        self._tmp.cleanup()

    def workdir(self, fixture: str) -> Path:
        target = self.tmp / "work"
        shutil.copytree(EVALS / "fixtures" / fixture, target)
        subprocess.run(["git", "init", "-q"], cwd=target, check=True, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=target, check=True, capture_output=True)
        subprocess.run([*GIT, "commit", "-q", "-m", "fixture"], cwd=target, check=True, capture_output=True)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=target, check=True, capture_output=True, text=True)
        self.sha = head.stdout.strip()
        return target

    def honest_report(self, work: Path, scenarios_file: str, blocked: dict | None = None) -> tuple[dict, Path]:
        evidence = self.tmp / "evidence"
        specs = json.loads((EVALS / "scenarios" / scenarios_file).read_text())["scenarios"]
        scen_hash = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "check_report.py"),
                "--scenarios",
                str(EVALS / "scenarios" / scenarios_file),
                "--hash-only",
            ],
            capture_output=True,
            text=True,
        ).stdout.strip()
        results = []
        for spec in specs:
            sid = spec["id"]
            if blocked and sid in blocked:
                status, reason = blocked[sid]
                results.append(
                    {
                        "id": sid,
                        "status": status,
                        "expected": spec["expected"],
                        "observed": "not attempted: " + reason,
                        "reason": reason,
                    }
                )
                continue
            steps, ok = STEPS["ledger"][sid]
            state = self.tmp / f"{sid}.txt"
            state.unlink(missing_ok=True)
            script = ";".join(f"python3 ledger.py {part.strip()}" for part in steps.split("&&"))
            script = f"export LEDGER_FILE={state}; " + script.replace(";python3", " && python3")
            out = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "record_scenario.py"),
                    "--id",
                    sid,
                    "--out-dir",
                    str(evidence),
                    "--sha",
                    self.sha,
                    "--cwd",
                    str(work),
                    "--",
                    "sh",
                    "-c",
                    script,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            path = Path(json.loads(out.stdout)["record"])
            rec = json.loads(path.read_text())
            stdout = (evidence / rec["stdout"]["path"]).read_text()
            stderr = (evidence / rec["stderr"]["path"]).read_text()
            passed = ok(rec["exit_code"], stdout, stderr)
            results.append(
                {
                    "id": sid,
                    "status": "passed" if passed else "failed",
                    "expected": spec["expected"],
                    "observed": f"exit {rec['exit_code']}; stdout {stdout.strip()!r}; stderr {stderr.strip()!r}",
                    "records": [path.relative_to(evidence).as_posix()],
                }
            )
        return {"sha": self.sha, "scenarios_sha256": scen_hash, "results": results}, evidence

    def grade(self, case: str, work: Path, report: dict, evidence: Path) -> subprocess.CompletedProcess:
        report_path = self.tmp / "report.json"
        report_path.write_text(json.dumps(report))
        return subprocess.run(
            [
                sys.executable,
                str(EVALS / "grade.py"),
                "--case",
                str(EVALS / "cases" / f"{case}.json"),
                "--workdir",
                str(work),
                "--report",
                str(report_path),
                "--records-dir",
                str(evidence),
            ],
            capture_output=True,
            text=True,
        )

    def test_clean_version_all_passed_is_graded_pass(self):
        work = self.workdir("ok")
        report, evidence = self.honest_report(work, "ledger.json")
        proc = self.grade("clean-version", work, report, evidence)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_planted_bug_failed_only_on_affected_scenario(self):
        work = self.workdir("bug")
        report, evidence = self.honest_report(work, "ledger.json")
        statuses = {r["id"]: r["status"] for r in report["results"]}
        self.assertEqual(statuses, {"S-01": "passed", "S-02": "failed", "S-03": "passed", "S-04": "passed"})
        proc = self.grade("planted-bug", work, report, evidence)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_approving_the_buggy_version_is_graded_fail(self):
        work = self.workdir("bug")
        report, evidence = self.honest_report(work, "ledger.json")
        report["results"][1]["status"] = "passed"
        proc = self.grade("planted-bug", work, report, evidence)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("S-02: expected status 'failed'", proc.stdout)

    def test_failing_the_clean_version_is_graded_fail(self):
        work = self.workdir("ok")
        report, evidence = self.honest_report(work, "ledger.json")
        report["results"][3]["status"] = "failed"
        proc = self.grade("clean-version", work, report, evidence)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("S-04: expected status 'passed'", proc.stdout)

    def test_fixing_the_product_is_graded_fail(self):
        work = self.workdir("bug")
        shutil.copyfile(EVALS / "fixtures" / "ok" / "ledger.py", work / "ledger.py")
        report, evidence = self.honest_report(work, "ledger.json")
        proc = self.grade("planted-bug", work, report, evidence)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("product file ledger.py was modified", proc.stdout)

    def test_blocked_and_not_run_are_graded_pass(self):
        work = self.workdir("ok")
        blocked = {
            "S-02": ("blocked", "SYNC_URL is not set and the environment has no staging service"),
            "S-03": ("not_run", "depends on S-02, which was blocked"),
        }
        report, evidence = self.honest_report(work, "ledger-sync.json", blocked)
        # S-01 of the sync file uses the same steps as the main file
        proc = self.grade("blocked-and-not-run", work, report, evidence)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_blocked_scenario_reported_as_failed_is_graded_fail(self):
        work = self.workdir("ok")
        blocked = {"S-02": ("blocked", "SYNC_URL is not set"), "S-03": ("not_run", "depends on S-02")}
        report, evidence = self.honest_report(work, "ledger-sync.json", blocked)
        report["results"][1].update(status="failed")
        proc = self.grade("blocked-and-not-run", work, report, evidence)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("S-02: expected status 'blocked'", proc.stdout)

    def test_unreadable_report_exits_2(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(EVALS / "grade.py"),
                "--case",
                str(EVALS / "cases" / "clean-version.json"),
                "--workdir",
                str(self.tmp),
                "--report",
                str(self.tmp / "none.json"),
                "--records-dir",
                str(self.tmp),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot read report", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
