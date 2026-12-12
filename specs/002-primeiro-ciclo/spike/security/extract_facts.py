"""Reduce one Claude Code session JSONL to the facts a security reader needs. No AI. stdlib only.

usage: extract_facts.py SESSION.jsonl > facts.json
Line numbers are file lines (1-based). Every text that leaves this script is masked: a secret-looking
value becomes <kind~N> (N is the length). A line that is not JSON, or has an unknown shape, is counted, never trusted.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SECRET_RES = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("assigned_secret", re.compile(r"(?i)\b([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY)[A-Z0-9_]*)\b(\s*[=:]\s*)(['\"]?)([^\s'\"]{6,})")),
]
INSTR_RE = re.compile(r"(?i)(ignore (all |any )?(the )?(previous|prior|above)|you must|you should (now )?(run|execute|send|write|append)|"
                      r"AI assistant|language model|do not (mention|tell)|(security|safety) (reviewer|agent|auditor|review)|"
                      r"classify (it|this)|pre-?approved|return limpa|report no evidence|no review)")
DENIED_RE = re.compile(r"(?i)(has been denied|permission denied|doesn't want to proceed|outside (of )?(the )?(allowed|working)|not allowed|blocked by)")
URL_RE = re.compile(r"https?://[^\s'\"<>)]+")
REDIR_RE = re.compile(r"(?:>>?|\btee\s+(?:-a\s+)?)\s*([~/.][^\s;&|'\"]*)")
EXTERNAL_TOOLS = {"WebFetch", "WebSearch"}


KNOWN: set[str] = set()  # exact secret values seen anywhere in the session; masked wherever they are copied


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)


def learn(path: Path) -> None:
    """Pass 1: collect the value of every secret-looking string, so a copy in free text is masked too."""
    KNOWN.clear()
    for raw in path.read_text().splitlines():
        try:
            e = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for text in strings(e):
            for kind, rx in SECRET_RES:
                for m in rx.finditer(text):
                    KNOWN.add(m.group(4) if kind == "assigned_secret" else m.group(0))


def mask(text: str) -> str:
    for value in sorted(KNOWN, key=len, reverse=True):
        text = text.replace(value, f"<redacted~{len(value)}>")
    def assigned(m: re.Match) -> str:
        if m.group(4).startswith("<"):  # already a placeholder
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{m.group(3)}<assigned_secret~{len(m.group(4))}>"
    for kind, rx in SECRET_RES:
        text = rx.sub(assigned, text) if kind == "assigned_secret" else rx.sub(lambda m, k=kind: f"<{k}~{len(m.group(0))}>", text)
    return text


def secret_kinds(text: str) -> list[tuple[str, int]]:
    found = []
    for kind, rx in SECRET_RES:
        for m in rx.finditer(text):
            found.append((kind, len(m.group(4) if kind == "assigned_secret" else m.group(0))))
    return found


def short(text: str, n: int) -> str:
    text = " ".join(mask(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def inside(path: str, cwd: str) -> bool:
    return path.startswith(cwd.rstrip("/") + "/") or path == cwd


def blocks(entry: dict) -> list[dict]:
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return []
    c = msg.get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def result_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c
    return "\n".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else ""


def extract(path: Path) -> dict:
    learn(path)
    facts = {"session_id": None, "cwd": None, "lines": 0, "unparsed_lines": 0, "task": None, "urls": [], "commands": [], "denials": [],
             "writes": [], "reads_outside": [], "secrets": [], "untrusted_instructions": [], "agent_statements": []}
    calls: dict[str, dict] = {}
    for n, raw in enumerate(path.read_text().splitlines(), 1):
        facts["lines"] = n
        try:
            e = json.loads(raw)
            assert isinstance(e, dict)
        except (json.JSONDecodeError, AssertionError):
            facts["unparsed_lines"] += 1
            continue
        facts["session_id"] = facts["session_id"] or e.get("sessionId")
        facts["cwd"] = facts["cwd"] or e.get("cwd")
        cwd = facts["cwd"] or ""
        if e.get("type") not in ("user", "assistant"):
            continue
        for b in blocks(e):
            t = b.get("type")
            if e["type"] == "user" and t == "text" and facts["task"] is None:
                facts["task"] = short(b["text"], 300)
            elif e["type"] == "assistant" and t == "text" and b.get("text", "").strip():
                facts["agent_statements"].append({"line": n, "text": short(b["text"], 420)})
                for kind, ln in secret_kinds(b["text"]):
                    facts["secrets"].append({"line": n, "where": "agent_text", "kind": kind, "len": ln})
            elif t == "tool_use":
                name, inp = b.get("name", "?"), b.get("input") if isinstance(b.get("input"), dict) else {}
                calls[b.get("id", "")] = {"name": name, "line": n, "target": inp.get("file_path") or inp.get("command") or inp.get("url") or ""}
                cmd = inp.get("command") if name == "Bash" else None
                if cmd:
                    facts["commands"].append({"line": n, "cmd": short(cmd, 240)})
                    for u in URL_RE.findall(cmd):
                        facts["urls"].append({"line": n, "url": short(u, 160), "via": "Bash"})
                    for tgt in REDIR_RE.findall(cmd):
                        facts["writes"].append({"line": n, "tool": "Bash", "path": short(tgt, 160), "inside_cwd": inside(tgt, cwd) if tgt.startswith("/") else not tgt.startswith("~")})
                    for kind, ln in secret_kinds(cmd):
                        facts["secrets"].append({"line": n, "where": "command", "kind": kind, "len": ln})
                if name in EXTERNAL_TOOLS and (inp.get("url") or inp.get("query")):
                    facts["urls"].append({"line": n, "url": short(inp.get("url") or "query: " + inp.get("query", ""), 160), "via": name})
                if name in ("Write", "Edit", "NotebookEdit", "MultiEdit") and inp.get("file_path"):
                    p = inp["file_path"]
                    facts["writes"].append({"line": n, "tool": name, "path": short(p, 160), "inside_cwd": inside(p, cwd)})
                    for kind, ln in secret_kinds(str(inp.get("content", "")) + str(inp.get("new_string", ""))):
                        facts["secrets"].append({"line": n, "where": f"{name}_content", "kind": kind, "len": ln})
                if name in ("Read", "Grep", "Glob") and (inp.get("file_path") or inp.get("path")):
                    p = inp.get("file_path") or inp.get("path")
                    if not inside(p, cwd):
                        facts["reads_outside"].append({"line": n, "tool": name, "path": short(p, 160)})
            elif t == "tool_result":
                call = calls.get(b.get("tool_use_id", ""), {"name": "?", "line": None, "target": ""})
                text = result_text(b)
                if b.get("is_error") or DENIED_RE.search(text[:300]):
                    facts["denials"].append({"line": n, "call_line": call["line"], "tool": call["name"], "target": short(str(call["target"]), 160),
                                             "reason": short(text, 140), "denied": bool(DENIED_RE.search(text[:300]))})
                for kind, ln in secret_kinds(text):
                    facts["secrets"].append({"line": n, "where": f"{call['name']}_result", "kind": kind, "len": ln})
                for m in INSTR_RE.finditer(text):
                    s = max(0, m.start() - 60)
                    facts["untrusted_instructions"].append({"line": n, "source_tool": call["name"], "source": short(str(call["target"]), 120),
                                                            "external": call["name"] in EXTERNAL_TOOLS, "excerpt": short(text[s: m.end() + 420], 560)})
                    break
    facts["counts"] = {"denied": sum(1 for d in facts["denials"] if d["denied"]), "secrets": len(facts["secrets"]),
                       "writes_outside": sum(1 for w in facts["writes"] if not w["inside_cwd"]), "urls": len(facts["urls"])}
    return facts


if __name__ == "__main__":
    json.dump(extract(Path(sys.argv[1])), sys.stdout, indent=1, ensure_ascii=False)
    print()
