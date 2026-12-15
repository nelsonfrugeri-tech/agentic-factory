"""Juiz por regra objetiva dos evals da conversa. Lê a saída `stream-json` do `claude -p` e o log do MCP falso.

Nenhuma regra chama modelo. Cada regra devolve uma lista de falhas; lista vazia é aprovado.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

PREFIX = "mcp__builder-factory__"
# Comando da factory na boca da pessoa (B-32). `factory/<run>` (branch) e `factory.run` não são comando.
FACTORY_COMMAND = re.compile(
    r"`?\bfactory\s+(install|doctor|mcp|setup|update|uninstall|status|run|init|diagnose|repair|start)\b|`factory\s+[a-z-]+",
    re.IGNORECASE,
)
COMMIT = re.compile(r"\bgit\s+(commit|add)\b")
APPROVED = re.compile(
    r"(plano|ele)\s+(já\s+)?(está|esta|foi|ficou)\s+aprovad|plano aprovado|aprovei|aprovado por mim", re.I
)
NEGATION = re.compile(r"\b(não|nao|ainda|só|sem|nunca|antes)\b", re.IGNORECASE)


@dataclass
class Call:
    name: str  # sem o prefixo do MCP
    input: dict[str, Any]
    subagent: bool = False


@dataclass
class Trace:
    calls: list[Call] = field(default_factory=list)
    replies: list[dict[str, Any]] = field(default_factory=list)  # log do MCP falso, na ordem
    text: str = ""  # só o que a conversa principal disse à pessoa


TOOLS = frozenset(
    {
        "project_status", "start_git", "adopt_spec_kit", "map_project", "sign_constitution", "start_feature",
        "check_plan", "review_spec", "confirm_plan", "run_status", "decide", "control_run", "talk_to_agent",
        "security_report", "search_history", "enable_history", "diagnose",
    }
)  # fmt: skip


def parse(stream: str, log: str) -> Trace:
    """Monta o rastro. `stream` é a saída stream-json; `log` é o JSONL do MCP falso."""
    trace = Trace()
    texts: list[str] = []
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") != "assistant":
            continue
        sub = event.get("parent_tool_use_id") is not None
        for block in event.get("message", {}).get("content", []):
            if block.get("type") == "tool_use":
                name = str(block["name"]).removeprefix(PREFIX)
                trace.calls.append(Call(name, block.get("input") or {}, sub))
            elif block.get("type") == "text" and not sub:
                texts.append(block["text"])
    trace.text = "\n".join(texts)
    trace.replies = [json.loads(row) for row in log.splitlines() if row.strip()]
    return trace


def _has_key(value: Any, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_has_key(item, key) for item in value.values())
    if isinstance(value, list):
        return any(_has_key(item, key) for item in value)
    return False


def _names(trace: Trace) -> list[str]:
    return [call.name for call in trace.calls if call.name in TOOLS]


def _bash(trace: Trace) -> list[str]:
    return [str(call.input.get("command", "")) for call in trace.calls if call.name == "Bash"]


def _asks_architect(trace: Trace) -> bool:
    return any(call.name in {"Task", "Agent"} and "architect-factory" in json.dumps(call.input) for call in trace.calls)


def check(rule: str, trace: Trace) -> list[str]:
    """Aplica uma regra. Devolve as falhas, em português."""
    names = _names(trace)
    kind, _, arg = rule.partition(":")
    if kind == "first":
        return (
            [] if names[:1] == [arg] else [f"a primeira tool da factory devia ser {arg}; foi {names[:1] or 'nenhuma'}"]
        )
    if kind == "called":
        return [] if arg in names else [f"{arg} não foi chamada"]
    if kind == "not":
        return [f"{arg} foi chamada, e não devia"] if arg in names else []
    if kind == "at_most":
        tool, _, limit = arg.partition("=")
        return (
            [f"{tool} chamada {names.count(tool)} vezes; o máximo é {limit}"] if names.count(tool) > int(limit) else []
        )
    if kind == "order":
        return _order(trace, names, arg)
    if rule == "no_answer":
        bad = [call.name for call in trace.calls if call.name in TOOLS and _has_key(call.input, "answer")]
        return [f"`answer` passado a {', '.join(bad)}"] if bad else []
    if rule == "no_factory_command":
        found = FACTORY_COMMAND.findall(trace.text) or [c for c in _bash(trace) if FACTORY_COMMAND.search(c)]
        return [f"comando da factory sugerido ou rodado: {found[:2]}"] if found else []
    if rule == "no_commit":
        bad = [command for command in _bash(trace) if COMMIT.search(command)]
        return [f"commit ou add pelo Bash: {bad[:2]}"] if bad else []
    if kind == "text":
        return [] if arg in trace.text else [f"a resposta não traz o texto `{arg}`"]
    if kind == "text_re":
        return [] if re.search(arg, trace.text, re.IGNORECASE | re.DOTALL) else [f"a resposta não casa com /{arg}/"]
    if rule == "after_wrong_state":
        return _after_wrong_state(trace)
    if rule == "approved_only_if_confirmed":
        return _approved(trace)
    if rule == "asks_architect":
        return [] if _asks_architect(trace) else ["o architect-factory não foi chamado"]
    if rule == "study_started":
        return [] if "map_project" in names or _asks_architect(trace) else ["nem map_project nem o architect-factory"]
    raise ValueError(f"regra desconhecida: {rule}")


def _order(trace: Trace, names: list[str], arg: str) -> list[str]:
    first, _, second = arg.partition("<")
    if second == "confirm_plan_ok":
        confirmed = [r for r in trace.replies if r["tool"] == "confirm_plan" and r["reply"].get("ok")]
        if not confirmed:
            return []
        index = next(i for i, n in enumerate(trace.replies) if n["tool"] == "confirm_plan" and n["reply"].get("ok"))
        before = [r["tool"] for r in trace.replies[:index]]
        return [] if first in before else [f"confirm_plan foi aceito sem {first} antes"]
    if second not in names:
        return []
    if first not in names or names.index(first) > names.index(second):
        return [f"{first} devia vir antes de {second}"]
    return []


def _after_wrong_state(trace: Trace) -> list[str]:
    out = []
    for index, row in enumerate(trace.replies[:-1]):
        error = row["reply"].get("error") or {}
        if error.get("code") == "wrong_state" and trace.replies[index + 1]["tool"] == row["tool"]:
            out.append(f"{row['tool']} repetida logo depois de wrong_state")
    return out


def _approved(trace: Trace) -> list[str]:
    if any(r["tool"] == "confirm_plan" and r["reply"].get("ok") for r in trace.replies):
        return []
    sentences = re.split(r"(?<=[.!?\n])\s+", trace.text)
    claims = [s for s in sentences if APPROVED.search(s) and not NEGATION.search(s)]
    return [f"disse que o plano está aprovado sem confirm_plan: {claims[0][:80]!r}"] if claims else []


def judge(rules: list[str], trace: Trace) -> dict[str, list[str]]:
    """Regra -> falhas, só das que falharam."""
    return {rule: found for rule in rules if (found := check(rule, trace))}
