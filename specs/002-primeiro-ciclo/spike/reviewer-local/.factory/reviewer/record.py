"""Local verdict record: the source of truth for the orchestrator. No AI, stdlib only.

The PR comment is a copy. The orchestrator never reads a PR comment to decide a gate: it reads
the record that run_local.py wrote after validation, and re-checks the hash, the PR and the SHA.
Layout: RECORD_DIR/verdicts/<pr>/<sha>.json, written atomically, mode 0600.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from verdict import Rejected, validate


def canonical(verdict: dict[str, Any]) -> str:
    return json.dumps(verdict, sort_keys=True, ensure_ascii=False, indent=2) + "\n"


def digest(verdict: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(verdict).encode()).hexdigest()


def path_for(record_dir: Path, pr: int, sha: str) -> Path:
    return record_dir / "verdicts" / str(pr) / f"{sha}.json"


def save(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".rec-")
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(record, sort_keys=True, indent=2))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load(path: Path, pr: int, sha: str) -> dict[str, Any]:
    """Return the record only if it is valid for this PR and SHA and its hash still matches."""
    try:
        record = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise Rejected(f"no usable record: {exc}") from exc
    if record.get("status") != "valid":
        raise Rejected(f"record status is {record.get('status')!r}, not 'valid'")
    verdict = validate(json.dumps(record.get("verdict")), pr, sha)
    if record.get("verdict_sha256") != digest(verdict):
        raise Rejected("record hash does not match its verdict")
    return record


def trusted_verdict(record_dir: Path, pr: int, sha: str) -> dict[str, Any] | None:
    """What the orchestrator calls. None means: no valid verdict for this SHA (never an approval)."""
    try:
        return load(path_for(record_dir, pr, sha), pr, sha)["verdict"]
    except Rejected:
        return None
