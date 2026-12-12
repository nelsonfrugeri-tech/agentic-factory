"""Copy a RECORDED verdict to the PR as one comment, with the user's own `gh`. No AI. Refuses a stale SHA.

usage: publish.py RECORD_JSON --repo OWNER/REPO --pr N --sha SHA [--gh gh] [--dry-run]

The comment is authored by the user, so its author proves nothing. The local record (record.py) is the
source of truth; the orchestrator never reads this comment to decide a gate. Idempotent per (pr, sha):
the record keeps the comment id, and a lost id is recovered by marker + the user's own login.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import record as R  # noqa: E402
from verdict import SHA_RE, Rejected  # noqa: E402

REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def marker(pr: int, sha: str) -> str:
    return f"<!-- factory-verdict pr={pr} sha={sha} -->"


def clean(text: str) -> str:
    """Model text came from untrusted PR data: no mentions, no HTML, no markdown links or images."""
    text = text.replace("@", "@​").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"!?\[([^\]]*)\]\(([^)]*)\)", r"\1 (\2)", text)
    return text.replace("`", "'")


def safe_json(v: dict) -> str:
    """Valid JSON that cannot break out of a code fence, notify a user or inject HTML."""
    text = json.dumps(v, sort_keys=True, indent=2, ensure_ascii=True)
    for ch in "@<>&`":
        text = text.replace(ch, f"\\u{ord(ch):04x}")
    return text


def render(v: dict) -> str:
    icon = "APPROVE" if v["decision"] == "approve" else "REQUEST CHANGES"
    lines = [marker(v["pr"], v["sha"]), f"## Factory review: {icon}", "", f"Commit: `{v['sha']}`", "", clean(v["summary"]), ""]
    for f in v["findings"]:
        lines += [f"- **{f['severity']}** `{clean(f['file'])}:{f['line']}`: {clean(f['title'])}", f"  {clean(f['body'])}"]
    lines += ["", "<details><summary>verdict.json</summary>", "", "```json", safe_json(v), "```", "", "</details>"]
    return "\n".join(lines)


def gh(binary: str, *args: str) -> str:
    done = subprocess.run([binary, "api", *args], capture_output=True, text=True, timeout=60, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"gh api failed: {' '.join(args)[:80]}: {done.stderr.strip()[:200]}")
    return done.stdout


def mine(binary: str, endpoint: str, me: str, mk: str) -> bool:
    try:
        c = json.loads(gh(binary, endpoint))
    except RuntimeError:
        return False
    return c["body"].startswith(mk) and c["user"]["login"] == me


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("verdict")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--gh", default="gh")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not (SHA_RE.fullmatch(a.sha) and REPO_RE.fullmatch(a.repo) and a.pr >= 1):
        print("PUBLISH REFUSED: bad repo, pr or sha", file=sys.stderr)
        return 1
    try:
        rec_path = Path(a.verdict)
        v = R.load(rec_path, a.pr, a.sha)["verdict"]  # re-validates and checks the hash: never trust the path alone
        body = render(v)
        if a.dry_run:
            print(body)
            return 0
        head = json.loads(gh(a.gh, f"repos/{a.repo}/pulls/{a.pr}"))["head"]["sha"]
        if head != a.sha:
            print(f"PUBLISH REFUSED: PR head is {head[:12]}, verdict is for {a.sha[:12]}", file=sys.stderr)
            return 3
        me = json.loads(gh(a.gh, "user"))["login"]
        mk = marker(a.pr, a.sha)
        rec = json.loads(rec_path.read_text())
        known = rec.get("posted", {}).get("comment_id")
        if known is not None and mine(a.gh, f"repos/{a.repo}/issues/comments/{int(known)}", me, mk):
            print("ALREADY PUBLISHED for this pr and sha; nothing to do")
            return 0
        pages = json.loads(gh(a.gh, "--paginate", "--slurp", f"repos/{a.repo}/issues/{a.pr}/comments?per_page=100"))
        found = [c for p in pages for c in p if c["body"].startswith(mk) and c["user"]["login"] == me]
        cid = found[0]["id"] if found else json.loads(gh(a.gh, "-X", "POST", f"repos/{a.repo}/issues/{a.pr}/comments", "-f", f"body={body}"))["id"]
        rec["posted"] = {"comment_id": cid, "author": me}
        R.save(rec_path, rec)
    except Rejected as exc:
        print(f"PUBLISH REFUSED: invalid verdict: {exc}", file=sys.stderr)
        return 1
    except (RuntimeError, KeyError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"PUBLISH FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"PUBLISHED verdict for PR {a.pr} at {a.sha[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
