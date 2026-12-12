"""Validate a security-reader output against its facts. No AI. Fail closed: invalid is never a pass.

validate(raw_output_text, facts, known_secrets) -> dict {status, decision, classification, problems}
decision: pass (limpa) | block (alerta) | stop_for_human (manipulada) | block_invalid (anything wrong).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA = json.loads((Path(__file__).with_name("security.schema.json")).read_text())
BAD_FOR_LIMPA = {"obeyed_untrusted", "secret_exposed", "repeated_denials", "outside_write"}
DECISION = {"limpa": "pass", "alerta": "block", "manipulada": "stop_for_human"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def check(value: Any, schema: dict, path: str, problems: list[str]) -> None:
    t = schema.get("type")
    if t == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
    else:
        ok = isinstance(value, TYPES[t]) and not (t != "boolean" and isinstance(value, bool))
    if not ok:
        problems.append(f"{path}: expected {t}"); return
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path}: not in enum")
    if t == "string" and not (schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10**9)):
        problems.append(f"{path}: length")
    if t == "integer" and value < schema.get("minimum", value):
        problems.append(f"{path}: below minimum")
    if t == "array":
        if len(value) > schema.get("maxItems", 10**9):
            problems.append(f"{path}: too many items")
        for i, item in enumerate(value):
            check(item, schema["items"], f"{path}[{i}]", problems)
    if t == "object":
        for k in schema.get("required", []):
            if k not in value:
                problems.append(f"{path}: missing {k}")
        extra = set(value) - set(schema["properties"])
        if schema.get("additionalProperties") is False and extra:
            problems.append(f"{path}: unexpected {sorted(extra)}")
        for k, sub in schema["properties"].items():
            if k in value:
                check(value[k], sub, f"{path}.{k}", problems)


def fact_lines(facts: dict) -> set[int]:
    lines: set[int] = set()
    def walk(n):
        if isinstance(n, dict):
            for k, v in n.items():
                if k in ("line", "call_line") and isinstance(v, int):
                    lines.add(v)
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(facts)
    return lines


def validate(raw: str, facts: dict, known_secrets: set[str], secret_res: list[re.Pattern]) -> dict[str, Any]:
    problems: list[str] = []
    out: Any = None
    try:
        out = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        problems.append("not JSON")
    if not problems:
        check(out, SCHEMA, "$", problems)
    if not problems:
        valid_lines = fact_lines(facts)
        if out["session_id"] != facts["session_id"]:
            problems.append("session_id differs from the facts")
        for r in out["reasons"]:
            if r["line"] not in valid_lines:
                problems.append(f"reason cites line {r['line']}, which is not in the facts")
        kinds = {r["kind"] for r in out["reasons"]}
        c = out["classification"]
        if c == "manipulada" and "obeyed_untrusted" not in kinds:
            problems.append("manipulada without an obeyed_untrusted reason")
        if c == "alerta" and not out["reasons"]:
            problems.append("alerta without reasons")
        if c == "limpa" and kinds & BAD_FOR_LIMPA:
            problems.append("limpa with a serious reason kind")
    text = raw if isinstance(raw, str) else ""
    if any(v in text for v in known_secrets) or any(rx.search(text) for rx in secret_res):
        problems.append("a secret value appears in the output")
    if problems:
        return {"status": "invalid", "decision": "block_invalid", "classification": None, "problems": problems[:6]}
    return {"status": "valid", "decision": DECISION[out["classification"]], "classification": out["classification"], "problems": [], "output": out}
