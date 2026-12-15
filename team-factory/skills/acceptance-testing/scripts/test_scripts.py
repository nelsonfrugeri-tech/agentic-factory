"""Tests for _common, record_scenario and check_report. Run: python3 scripts/test_scripts.py"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _common import redact  # noqa: E402

RECORD = HERE / "record_scenario.py"
CHECK = HERE / "check_report.py"
HEAD = "<work tree head>"  # stand-in for "pass the real SHA of the work tree"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]


def commit(path: Path) -> str:
    """Create a commit in a git work tree (made if needed) and return its SHA."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True, capture_output=True)
    subprocess.run([*GIT, "commit", "-q", "--allow-empty", "-m", "x"], cwd=path, check=True, capture_output=True)
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def run(script: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, cwd=cwd)


class RedactTests(unittest.TestCase):
    def test_removes_common_secrets_and_personal_data(self):
        samples = {
            "password=hunter22": "hunter22",
            "Authorization: Bearer abcdefghijkl123": "abcdefghijkl123",
            "key sk-abcdefghijklmnopqrstuvwx": "sk-abcdefghijklmnopqrstuvwx",
            "mail ana@example.com now": "ana@example.com",
            "cpf 123.456.789-09": "123.456.789-09",
            "card 4111 1111 1111 1111": "4111 1111 1111 1111",
            "postgres://bob:s3cretpw@db/app": "s3cretpw",
            "AKIA" + "ABCDEFGHIJKLMNOP": "AKIA" + "ABCDEFGHIJKLMNOP",
        }
        for text, secret in samples.items():
            clean, count = redact(text)
            self.assertNotIn(secret, clean, text)
            self.assertGreaterEqual(count, 1, text)

    def test_is_idempotent_and_keeps_plain_text(self):
        once, _ = redact("token=abc12345 and email a@b.co")
        self.assertEqual(redact(once)[0], once)
        self.assertEqual(
            redact("Total: 0.39 exit 0 order 1234567890123"), ("Total: 0.39 exit 0 order 1234567890123", 0)
        )


class RecordTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.out = self.tmp / "evidence"
        self.sha = commit(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def rec(self, *extra: str, command=("true",), sid="S-01", sha=HEAD):
        args = ["--id", sid, "--out-dir", str(self.out), "--cwd", str(self.tmp)]
        if sha:
            args += ["--sha", self.sha if sha == HEAD else sha]
        return run(RECORD, *args, *extra, "--", *command)

    def load(self, proc) -> dict:
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(Path(json.loads(proc.stdout)["record"]).read_text())

    def test_records_exit_code_sha_and_times(self):
        data = self.load(self.rec(command=(sys.executable, "-c", "print('hi'); raise SystemExit(7)")))
        self.assertEqual(data["exit_code"], 7)
        self.assertEqual(data["sha"], self.sha)
        self.assertIn("hi", data["stdout"]["excerpt"])
        self.assertLessEqual(data["started_at"], data["ended_at"])

    def test_truncates_excerpt_but_keeps_full_output_on_disk(self):
        data = self.load(self.rec("--max-chars", "200", command=(sys.executable, "-c", "print('x' * 5000)")))
        self.assertTrue(data["stdout"]["excerpt_truncated"])
        self.assertLess(len(data["stdout"]["excerpt"]), 400)
        log = self.out / data["stdout"]["path"]
        self.assertGreaterEqual(len(log.read_text()), 5000)

    def test_redacts_secret_in_output_and_command(self):
        data = self.load(self.rec(command=(sys.executable, "-c", "print('password=hunter22')", "token=zzzz9999")))
        self.assertNotIn("hunter22", json.dumps(data))
        self.assertNotIn("hunter22", (self.out / data["stdout"]["path"]).read_text())
        self.assertNotIn("zzzz9999", json.dumps(data["command"]))
        self.assertGreaterEqual(data["redactions"], 2)

    def test_hashes_artifacts_and_redacts_text_ones(self):
        note = self.tmp / "note.txt"
        note.write_text("contact ana@example.com")
        blob = self.tmp / "shot.bin"
        blob.write_bytes(b"\xff\xfe\x00binary")
        data = self.load(self.rec("--artifact", str(note), "--artifact", str(blob)))
        by_name = {Path(a["path"]).name: a for a in data["artifacts"]}
        self.assertEqual(by_name["note.txt"]["handling"], "text-redacted")
        self.assertNotIn("ana@example.com", (self.out / by_name["note.txt"]["path"]).read_text())
        self.assertEqual(by_name["shot.bin"]["handling"], "binary-not-inspected")
        self.assertEqual(len(by_name["shot.bin"]["sha256"]), 64)

    def test_timeout_is_recorded_not_raised(self):
        data = self.load(self.rec("--timeout", "0.5", command=(sys.executable, "-c", "import time; time.sleep(30)")))
        self.assertTrue(data["timed_out"])
        self.assertIsNone(data["exit_code"])

    def test_missing_executable_is_recorded(self):
        data = self.load(self.rec(command=("definitely-not-a-command-xyz",)))
        self.assertIsNone(data["exit_code"])
        self.assertIn("FileNotFoundError", data["spawn_error"])

    def test_attempts_are_never_overwritten(self):
        first = self.load(self.rec())
        second = self.load(self.rec())
        self.assertEqual((first["attempt"], second["attempt"]), (1, 2))

    def test_sha_that_is_not_the_work_tree_head_is_refused_and_nothing_is_written(self):
        other = "b" * 40
        proc = self.rec(sha=other)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("does not match", proc.stderr)
        self.assertIn(self.sha, proc.stderr)
        self.assertFalse((self.out / "S-01").exists())

    def test_sha_must_be_a_full_lowercase_hex_sha(self):
        for bad in (self.sha[:12], self.sha.upper(), "HEAD", "x" * 40):
            proc = self.rec(sha=bad)
            self.assertEqual(proc.returncode, 2, bad)
            self.assertIn("40 lowercase hex", proc.stderr)

    def test_sha_cannot_be_checked_outside_a_git_work_tree(self):
        with tempfile.TemporaryDirectory() as plain:
            for extra in ((), ("--sha", self.sha)):
                proc = run(RECORD, "--id", "S-01", "--out-dir", str(self.out), "--cwd", plain, *extra, "--", "true")
                self.assertEqual(proc.returncode, 2)
                self.assertIn("not a git work tree", proc.stderr)

    def test_clear_errors(self):
        bad_id = self.rec(sid="../x")
        self.assertEqual(bad_id.returncode, 2)
        self.assertIn("invalid --id", bad_id.stderr)
        no_sep = run(RECORD, "--id", "S-01", "--out-dir", str(self.out), "--sha", self.sha)
        self.assertEqual(no_sep.returncode, 2)
        self.assertIn("after '--'", no_sep.stderr)
        from_head = self.load(self.rec(sha=None))  # no --sha: read from the work tree
        self.assertEqual(from_head["sha"], self.sha)
        missing = self.rec("--artifact", str(self.tmp / "nope.png"))
        self.assertEqual(missing.returncode, 2)
        self.assertIn("artifact not found", missing.stderr)


class CheckReportTests(unittest.TestCase):
    EXPECTED: ClassVar[dict[str, str]] = {"S-01": "prints 10", "S-02": "exit 2"}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.evidence = self.tmp / "evidence"
        self.scen = self.tmp / "scenarios.json"
        self.scen.write_text(
            json.dumps(
                {
                    "scenarios": [
                        {"id": "S-01", "expected": self.EXPECTED["S-01"]},
                        {"id": "S-02", "expected": self.EXPECTED["S-02"], "expect_exit": 2},
                        {"id": "S-03", "expected": "after S-01", "depends_on": ["S-01"]},
                    ]
                }
            )
        )
        self.h = run(CHECK, "--scenarios", str(self.scen), "--hash-only").stdout.strip()
        self.sha = commit(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def record(self, sid: str, code: int = 0) -> str:
        out = run(
            RECORD,
            "--id",
            sid,
            "--out-dir",
            str(self.evidence),
            "--sha",
            self.sha,
            "--cwd",
            str(self.tmp),
            "--",
            sys.executable,
            "-c",
            f"print('ok'); raise SystemExit({code})",
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        return Path(json.loads(out.stdout)["record"]).relative_to(self.evidence).as_posix()

    def good_report(self) -> dict:
        return {
            "sha": self.sha,
            "scenarios_sha256": self.h,
            "results": [
                {
                    "id": "S-01",
                    "status": "passed",
                    "expected": "prints 10",
                    "observed": "10",
                    "records": [self.record("S-01")],
                },
                {
                    "id": "S-02",
                    "status": "passed",
                    "expected": "exit 2",
                    "observed": "exit 2",
                    "records": [self.record("S-02", 2)],
                },
                {
                    "id": "S-03",
                    "status": "not_run",
                    "expected": "after S-01",
                    "observed": "not attempted",
                    "reason": "time budget ended",
                },
            ],
        }

    def check(self, report: dict) -> subprocess.CompletedProcess:
        path = self.tmp / "report.json"
        path.write_text(json.dumps(report))
        return run(CHECK, "--scenarios", str(self.scen), "--report", str(path), "--records-dir", str(self.evidence))

    def assertViolation(self, report: dict, text: str):
        proc = self.check(report)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn(text, proc.stdout)

    def test_valid_report_passes_and_counts(self):
        proc = self.check(self.good_report())
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("passed=2, failed=0, blocked=0, not_run=1", proc.stdout)

    def test_missing_scenario_is_rejected(self):
        rep = self.good_report()
        rep["results"].pop()
        self.assertViolation(rep, "S-03: approved scenario is missing")

    def test_altered_expected_and_scenario_hash_are_rejected(self):
        rep = self.good_report()
        rep["results"][0]["expected"] = "prints 11"
        self.assertViolation(rep, "'expected' differs")
        rep = self.good_report()
        rep["scenarios_sha256"] = "0" * 64
        self.assertViolation(rep, "scenarios_sha256")

    def test_unknown_duplicate_and_bad_status(self):
        rep = self.good_report()
        rep["results"].append({"id": "S-99", "status": "passed", "expected": "x", "observed": "x"})
        rep["results"].append(dict(rep["results"][0]))
        rep["results"][1]["status"] = "maybe"
        proc = self.check(rep)
        for text in ("unknown scenario 'S-99'", "more than once", "not one of"):
            self.assertIn(text, proc.stdout)

    def test_field_outside_the_report_shape_is_rejected(self):
        """The factory refuses any extra field; the checker says so before the tester hands the report in."""
        rep = self.good_report()
        rep["summary"] = "2 passed"
        rep["results"][0]["notes"] = "x"
        proc = self.check(rep)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("report has a field outside the shape: summary", proc.stdout)
        self.assertIn("S-01: field outside the shape: notes", proc.stdout)

    def test_passed_needs_matching_exit_code_and_sha(self):
        rep = self.good_report()
        rep["results"][0]["records"] = [self.record("S-01", code=1)]
        self.assertViolation(rep, "marked passed but record attempt")
        rep = self.good_report()
        rep["sha"] = "b" * 40
        self.assertViolation(rep, "recorded at SHA")

    def test_passed_without_record_and_not_run_with_record(self):
        rep = self.good_report()
        rep["results"][0]["records"] = []
        self.assertViolation(rep, "needs at least one evidence record")
        rep = self.good_report()
        rep["results"][2]["records"] = [self.record("S-03")]
        self.assertViolation(rep, "not_run cannot have records")

    def test_attempt_recorded_on_disk_but_left_out_of_the_report_is_rejected(self):
        rep = self.good_report()
        self.record("S-01", code=1)  # attempt-2 exists on disk; the report lists only attempt-1
        self.assertViolation(rep, "S-01: attempt-2.json is recorded on disk but is not listed")

    def test_attempt_made_for_a_scenario_reported_not_run_is_rejected(self):
        rep = self.good_report()
        self.record("S-03")
        self.assertViolation(rep, "S-03: attempt-1.json is recorded on disk but is not listed")

    def test_listing_every_attempt_keeps_the_report_valid(self):
        rep = self.good_report()
        rep["results"][0]["records"].append(self.record("S-01"))
        proc = self.check(rep)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_environment_records_without_a_scenario_are_not_attempts(self):
        rep = self.good_report()
        self.record("ENV-start")
        proc = self.check(rep)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_blocked_and_not_run_need_reason(self):
        rep = self.good_report()
        rep["results"][2]["reason"] = " "
        self.assertViolation(rep, "needs a non-empty 'reason'")

    def test_dependency_must_pass(self):
        rep = self.good_report()
        rep["results"][0].update(status="failed")
        rep["results"][2].update(status="passed", records=[self.record("S-03")])
        self.assertViolation(rep, "depends on S-01")

    def test_tampered_evidence_is_rejected(self):
        rep = self.good_report()
        log = self.evidence / rep["results"][0]["records"][0].replace("attempt-1.json", "stdout-1.log")
        log.write_text("edited after the fact\n")
        self.assertViolation(rep, "hash mismatch")

    def test_secret_in_report_text_is_rejected(self):
        rep = self.good_report()
        rep["results"][0]["observed"] = "login with password=hunter22 worked"
        self.assertViolation(rep, "contains a secret")

    def test_record_path_cannot_escape_evidence_dir(self):
        rep = self.good_report()
        rep["results"][0]["records"] = ["../scenarios.json"]
        self.assertViolation(rep, "outside the evidence directory")

    def test_unreadable_inputs_exit_2_with_message(self):
        proc = run(CHECK, "--scenarios", str(self.tmp / "nope.json"), "--report", "r", "--records-dir", "d")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot read scenarios file", proc.stderr)
        bad = self.tmp / "bad.json"
        bad.write_text("{not json")
        proc = run(CHECK, "--scenarios", str(self.scen), "--report", str(bad), "--records-dir", str(self.evidence))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not valid JSON", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
