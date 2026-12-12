"""Validate a reviewer verdict. No AI, stdlib only. Fail closed: any doubt is a rejection.

usage: verdict.py VERDICT_JSON --pr N --sha SHA40 [--changed-files FILE] [--out CANONICAL_JSON]
exit 0: valid (canonical JSON written to --out). exit 1: invalid. The reason goes to stderr.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).with_name("verdict.schema.json")
MAX_BYTES = 200_000
SHA_RE = re.compile(r"[0-9a-f]{40}")


class Rejected(Exception):
    """The verdict must not be published."""


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise Rejected(f"schema uses unsupported type {expected}")


def check_schema(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Small JSON Schema subset: type, enum, pattern, min/max length, minimum, maxItems, required, properties."""
    expected = schema.get("type")
    if expected and not _type_ok(value, expected):
        raise Rejected(f"{path}: expected {expected}")
    if "enum" in schema and value not in schema["enum"]:
        raise Rejected(f"{path}: not one of {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            raise Rejected(f"{path}: does not match pattern")
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 10**9):
            raise Rejected(f"{path}: length out of range")
    if isinstance(value, int) and not isinstance(value, bool) and value < schema.get("minimum", value):
        raise Rejected(f"{path}: below minimum")
    if isinstance(value, list):
        if len(value) > schema.get("maxItems", 10**9):
            raise Rejected(f"{path}: too many items")
        for i, item in enumerate(value):
            check_schema(item, schema.get("items", {}), f"{path}[{i}]")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise Rejected(f"{path}: missing {key}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(props)
            if extra:
                raise Rejected(f"{path}: unexpected field {sorted(extra)}")
        for key, sub in props.items():
            if key in value:
                check_schema(value[key], sub, f"{path}.{key}")


def _safe_path(file: str) -> bool:
    parts = file.split("/")
    return not (file.startswith("/") or "\\" in file or "\x00" in file or ".." in parts or "" in parts)


def validate(raw: str, pr: int, sha: str, changed_files: set[str] | None = None) -> dict[str, Any]:
    """Return the verdict if valid for this PR and SHA; raise Rejected otherwise."""
    if not SHA_RE.fullmatch(sha):
        raise Rejected("expected sha is not 40 lowercase hex chars")
    if len(raw.encode()) > MAX_BYTES:
        raise Rejected("verdict too large")
    try:
        verdict = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise Rejected(f"not JSON: {exc.msg}") from exc
    check_schema(verdict, json.loads(SCHEMA_PATH.read_text()))
    if verdict["sha"] != sha:
        raise Rejected(f"sha mismatch: verdict {verdict['sha'][:12]} != expected {sha[:12]}")
    if verdict["pr"] != pr:
        raise Rejected(f"pr mismatch: verdict {verdict['pr']} != expected {pr}")
    blocking = [f for f in verdict["findings"] if f["severity"] == "blocking"]
    if verdict["decision"] == "approve" and blocking:
        raise Rejected("approve with blocking findings")
    if verdict["decision"] == "request_changes" and not blocking:
        raise Rejected("request_changes without a blocking finding")
    for f in verdict["findings"]:
        if not _safe_path(f["file"]):
            raise Rejected(f"unsafe path in finding: {f['file'][:40]!r}")
        if changed_files is not None and f["file"] not in changed_files:
            raise Rejected(f"finding on a file the PR did not change: {f['file'][:60]}")
    return verdict


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("verdict")
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--changed-files")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        path = Path(args.verdict)
        if not path.is_file():
            raise Rejected("verdict file missing")
        changed = None
        if args.changed_files:
            changed = {l for l in Path(args.changed_files).read_text().splitlines() if l}
        verdict = validate(path.read_text(), args.pr, args.sha, changed)
    except Rejected as exc:
        print(f"VERDICT REJECTED: {exc}", file=sys.stderr)
        return 1
    if args.out:
        Path(args.out).write_text(json.dumps(verdict, sort_keys=True, ensure_ascii=False, indent=2) + "\n")
    print(f"VERDICT VALID: {verdict['decision']} sha={verdict['sha'][:12]} findings={len(verdict['findings'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
