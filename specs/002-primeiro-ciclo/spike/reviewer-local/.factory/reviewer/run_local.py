"""Run the reviewer locally with Claude Code and write the verdict record. The AI step is one subprocess.

usage: run_local.py --repo OWNER/REPO --pr N --sha SHA --workdir NEWDIR --record-dir DIR [--gh gh]
                    [--model sonnet] [--claude claude]
Exit 0: valid verdict recorded (approve or request_changes). Exit 3: stale. Exit 5: no valid verdict (the
record says "rejected"; that is never an approval). Exit 1: other failure.

What the session can reach: only NEWDIR (new, empty, outside any developer worktree). Tools: Read, Grep,
Glob. No Bash, no WebFetch, no MCP, no user/project settings, no session saved. The environment is rebuilt
from scratch, so no token of the user is inherited.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import record as R  # noqa: E402
from verdict import SHA_RE, Rejected, validate  # noqa: E402

PLUGIN = HERE.parent.parent / "plugin"
SCHEMA = HERE / "verdict.schema.json"
KEEP_ENV = ("HOME", "USER", "LOGNAME", "LANG")  # HOME and USER: the harness login lives there. Nothing else.


def clean_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def claude_cmd(claude: str, model: str, pr: int, sha: str) -> list[str]:
    return [
        claude, "-p", f"/factory:factory-review {pr} {sha}",
        "--restricted", "--strict-mcp-config", "--no-session-persistence",
        "--plugin-dir", str(PLUGIN), "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob",
        "--model", model, "--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(json.loads(SCHEMA.read_text())),
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--record-dir", required=True)
    ap.add_argument("--gh", default="gh")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--claude", default="claude")
    a = ap.parse_args(argv)
    if not SHA_RE.fullmatch(a.sha) or a.pr < 1:
        print("RUN REFUSED: bad pr or sha", file=sys.stderr)
        return 1
    work, rec_dir = Path(a.workdir), Path(a.record_dir)
    work.mkdir(parents=True)  # must be new: a reused folder could hold files from another run
    changed = rec_dir / "tmp" / f"changed-{a.pr}-{a.sha}.txt"
    changed.parent.mkdir(parents=True, exist_ok=True)
    prep = subprocess.run([sys.executable, "-I", str(HERE / "prepare_input.py"), "--repo", a.repo, "--pr", str(a.pr),
                           "--sha", a.sha, "--out", str(work), "--changed-out", str(changed), "--gh", a.gh])
    if prep.returncode != 0:
        return prep.returncode
    try:
        stdout = subprocess.run(claude_cmd(a.claude, a.model, a.pr, a.sha), cwd=work, env=clean_env(), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, check=False).stdout
    except OSError as exc:  # claude missing or not executable: a rejected record, never an approval
        stdout = f"RUN FAILED: {exc}"
    (rec_dir / "tmp" / f"trail-{a.pr}-{a.sha}.jsonl").write_text(stdout)  # audit trail: every tool call
    status, verdict, reason, usage = "rejected", None, "", {}
    try:
        events = [json.loads(l) for l in stdout.splitlines() if l.startswith("{")]
        out = next(e for e in reversed(events) if e.get("type") == "result")
        usage = {"usage": out.get("usage"), "total_cost_usd": out.get("total_cost_usd"), "denials": out.get("permission_denials")}
        if out.get("is_error") or "structured_output" not in out:
            raise Rejected("no structured_output (is_error or missing)")
        verdict = validate(json.dumps(out["structured_output"]), a.pr, a.sha, {l for l in changed.read_text().splitlines() if l})
        status = "valid"
    except (Rejected, json.JSONDecodeError, TypeError, StopIteration) as exc:
        reason = str(exc)[:200]
    record = {"status": status, "pr": a.pr, "sha": a.sha, "reason": reason, "meter": usage,
              "at": datetime.now(timezone.utc).isoformat(), "verdict": verdict,
              "verdict_sha256": R.digest(verdict) if verdict else None}
    R.save(R.path_for(rec_dir, a.pr, a.sha), record)
    print(f"RECORD {status}: {verdict['decision'] if verdict else reason}")
    return 0 if status == "valid" else 5


if __name__ == "__main__":
    sys.exit(main())
