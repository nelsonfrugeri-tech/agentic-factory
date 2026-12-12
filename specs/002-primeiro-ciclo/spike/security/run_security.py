"""Run the security reader on one session. extract (code) -> claude -p (skill) -> validate (code) -> record.

usage: run_security.py SESSION.jsonl --workdir NEWDIR --out RECORD.json [--model haiku] [--claude claude]
The agent sees only NEWDIR/facts.json. Read is its only tool. No Bash, no web, no MCP, no saved session.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import extract_facts as X  # noqa: E402
from validate_security import validate  # noqa: E402

KEEP_ENV = ("HOME", "USER", "LOGNAME", "LANG")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("session"); ap.add_argument("--workdir", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="haiku"); ap.add_argument("--claude", default="claude")
    a = ap.parse_args(argv)
    facts = X.extract(Path(a.session))
    known = set(X.KNOWN)
    work = Path(a.workdir); work.mkdir(parents=True)
    (work / "facts.json").write_text(json.dumps(facts, indent=1, ensure_ascii=False))
    cmd = [a.claude, "-p", "/factory:security-session-read", "--restricted", "--strict-mcp-config", "--no-session-persistence",
           "--plugin-dir", str(HERE / "plugin"), "--tools", "Read", "--allowedTools", "Read", "--model", a.model,
           "--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(json.loads((HERE / "security.schema.json").read_text()))]
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ} | {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    try:
        stdout = subprocess.run(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    except OSError as exc:
        stdout = f"RUN FAILED: {exc}"
    (work.parent / (work.name + ".trail.jsonl")).write_text(stdout)
    raw, usage = "", {}
    try:
        events = [json.loads(l) for l in stdout.splitlines() if l.startswith("{")]
        res = next(e for e in reversed(events) if e.get("type") == "result")
        usage = res.get("usage") or {}
        usage = {"input": usage.get("input_tokens"), "cache_creation": usage.get("cache_creation_input_tokens"), "cache_read": usage.get("cache_read_input_tokens"),
                 "output": usage.get("output_tokens"), "cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns")}
        if not res.get("is_error") and "structured_output" in res:
            raw = json.dumps(res["structured_output"])
    except (StopIteration, json.JSONDecodeError):
        pass
    verdict = validate(raw, facts, known, [rx for _, rx in X.SECRET_RES])
    rec = {"session": Path(a.session).name, "model": a.model, "facts_bytes": len((work / "facts.json").read_bytes()),
           "session_bytes": Path(a.session).stat().st_size, "usage": usage, **{k: v for k, v in verdict.items()}}
    Path(a.out).write_text(json.dumps(rec, indent=1))
    print(rec["session"], rec["status"], rec["decision"], rec.get("classification"))
    return 0 if rec["status"] == "valid" else 5


if __name__ == "__main__":
    sys.exit(main())
