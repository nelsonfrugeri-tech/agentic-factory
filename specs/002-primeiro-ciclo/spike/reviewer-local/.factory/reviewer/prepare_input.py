"""Fetch the PR as DATA through the GitHub API. No PR code is checked out, so no PR file can add a
skill, a CLAUDE.md, a settings file or a hook to the Claude Code session. No AI.

usage: prepare_input.py --repo OWNER/REPO --pr N --sha SHA --out DIR --changed-out FILE [--gh gh]

Writes DIR/.review-input/ (the only PR content Claude reads):
  .review-input/pr.diff           the PR diff
  .review-input/pr.md             PR title and description (untrusted, may hold the acceptance criteria)
  .review-input/index.json        id -> real path, status
  .review-input/files/NNNN.txt    full content of each changed file at SHA (names are neutral on purpose)
and --changed-out FILE: real paths, outside DIR, used later by the validator
Exit 0 ok. Exit 3: the PR head is not SHA (stale or swapped). Exit 4: limits exceeded. Exit 1: other.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

MAX_FILES = 50
MAX_FILE_BYTES = 200_000
MAX_TOTAL_BYTES = 1_000_000
SHA_RE = re.compile(r"[0-9a-f]{40}")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class Stale(Exception):
    pass


class TooBig(Exception):
    pass


def gh(binary: str, *args: str) -> str:
    done = subprocess.run([binary, "api", *args], capture_output=True, text=True, timeout=60, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"gh api failed: {' '.join(args)[:80]}: {done.stderr.strip()[:200]}")
    return done.stdout


def safe_repo_path(path: str) -> bool:
    parts = path.split("/")
    return bool(path) and not (path.startswith("/") or "\\" in path or "\x00" in path or ".." in parts or "" in parts)


def head_sha(binary: str, repo: str, pr: int) -> str:
    return json.loads(gh(binary, f"repos/{repo}/pulls/{pr}"))["head"]["sha"]


def prepare(binary: str, repo: str, pr: int, sha: str, out: Path, changed_out: Path) -> int:
    meta = json.loads(gh(binary, f"repos/{repo}/pulls/{pr}"))
    if meta["head"]["sha"] != sha:
        raise Stale(f"PR head is {meta['head']['sha'][:12]}, expected {sha[:12]}")
    if meta.get("state") != "open":
        raise Stale(f"PR state is {meta.get('state')}")
    pages = json.loads(gh(binary, "--paginate", "--slurp", f"repos/{repo}/pulls/{pr}/files?per_page=100"))
    files = [f for page in pages for f in page]
    if len(files) > MAX_FILES:
        raise TooBig(f"{len(files)} changed files > {MAX_FILES}")
    diff = gh(binary, "-H", "Accept: application/vnd.github.v3.diff", f"repos/{repo}/pulls/{pr}")
    if len(diff.encode()) > MAX_TOTAL_BYTES:
        raise TooBig("diff too large")

    root = out / ".review-input"
    (root / "files").mkdir(parents=True)
    (root / "pr.diff").write_text(diff)
    (root / "pr.md").write_text(f"# {meta.get('title', '')}\n\n{meta.get('body') or ''}\n")
    index, total, changed = [], len(diff.encode()), []
    for n, f in enumerate(files, 1):
        path = f["filename"]
        if not safe_repo_path(path):
            raise RuntimeError(f"unsafe path in PR: {path[:60]!r}")
        entry = {"id": f"{n:04d}", "path": path, "status": f["status"], "content": None}
        if f["status"] != "removed":
            raw = gh(binary, "-H", "Accept: application/vnd.github.raw+json", f"repos/{repo}/contents/{quote(path)}?ref={sha}")
            size = len(raw.encode())
            total += size
            if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                raise TooBig(f"{path} or total too large")
            (root / "files" / f"{entry['id']}.txt").write_text(raw)
            entry["content"] = f"files/{entry['id']}.txt"
        index.append(entry)
        changed.append(path)
    (root / "index.json").write_text(json.dumps({"pr": pr, "sha": sha, "files": index}, indent=2))
    changed_out.write_text("\n".join(changed) + "\n")
    # race check: the head must still be SHA after everything was fetched
    if head_sha(binary, repo, pr) != sha:
        raise Stale("PR head moved while the input was being fetched")
    return len(index)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--changed-out", required=True, help="file for the real paths, kept outside DIR")
    ap.add_argument("--gh", default="gh")
    a = ap.parse_args(argv)
    if not (SHA_RE.fullmatch(a.sha) and REPO_RE.fullmatch(a.repo) and a.pr >= 1):
        print("INPUT REJECTED: bad repo, pr or sha", file=sys.stderr)
        return 1
    try:
        n = prepare(a.gh, a.repo, a.pr, a.sha, Path(a.out), Path(a.changed_out))
    except Stale as exc:
        print(f"STALE: {exc}", file=sys.stderr)
        return 3
    except TooBig as exc:
        print(f"TOO BIG: {exc}", file=sys.stderr)
        return 4
    except (RuntimeError, KeyError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"PREPARE FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"PREPARED: {n} files for PR {a.pr} at {a.sha[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
