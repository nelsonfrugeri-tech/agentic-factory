"""Lê a conversa JSONL e o fluxo do Claude Code. Só leitura: o que falta vira None, nunca zero."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from factory.contracts import TokenUsage, TurnEnd

Entry = Mapping[str, object]

_QUOTA: Final = frozenset({"rate_limit", "billing_error"})
_VIOLATIONS: Final = re.compile(r"<sandbox_violations>\n?(.*?)\n?</sandbox_violations>", re.DOTALL)
_MAX_DENIAL: Final = 300
_EXIT: Final = re.compile(r"Exit code \d+(?:\n|$)")  # como o harness começa o resultado de um comando que falhou


@dataclass(frozen=True, slots=True)
class Usage:
    model: str | None
    turns: int | None
    tokens: TokenUsage
    agent_ms: int | None


NO_TOKENS: Final = TokenUsage(None, None, None, None)
NO_USAGE: Final = Usage(None, None, NO_TOKENS, None)


def read_entries(path: Path) -> tuple[list[Entry], int]:
    """(registros, número de linhas completas). A última linha pode estar pela metade: fica para a próxima leitura."""
    entries: list[Entry] = []
    lines = 0
    with path.open("rb") as file:
        for raw in file:
            if not raw.endswith(b"\n"):
                break
            lines += 1
            try:
                value = json.loads(raw)
            except ValueError:
                continue
            if isinstance(value, dict):
                entries.append(value)
    return entries, lines


def as_map(value: object) -> Entry:
    return value if isinstance(value, dict) else {}


def blocks(entry: Entry) -> Iterator[Entry]:
    content = as_map(entry.get("message")).get("content")
    if isinstance(content, str):
        yield {"type": "text", "text": content}
    elif isinstance(content, list):
        yield from (block for block in content if isinstance(block, dict))


def block_text(block: Entry) -> str:
    """Texto de um bloco, inclusive o de um tool_result com partes."""
    value = block.get("text", block.get("content"))
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(part.get("text", "")) for part in value if isinstance(part, dict))
    return ""


def integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def tokens_from(usage: Entry) -> TokenUsage:
    return TokenUsage(
        integer(usage.get("input_tokens")),
        integer(usage.get("cache_creation_input_tokens")),
        integer(usage.get("cache_read_input_tokens")),
        integer(usage.get("output_tokens")),
    )


def _add(values: Sequence[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def is_prompt(entry: Entry) -> bool:
    """Mensagem digitada ou enviada ao agente, e não resultado de ferramenta ou texto do próprio harness."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isCompactSummary") or entry.get("isSidechain"):
        return False
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return False
    return all(block.get("type") != "tool_result" for block in blocks(entry))


def prompt_hashes(entries: Sequence[Entry]) -> tuple[str, ...]:
    texts = ("\n".join(block_text(b) for b in blocks(e) if b.get("type") == "text") for e in entries if is_prompt(e))
    return tuple(hashlib.sha256(text.encode()).hexdigest() for text in texts)


def _at(entry: Entry) -> datetime | None:
    value = entry.get("timestamp")
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def usage(entries: Sequence[Entry]) -> Usage:
    """Soma por mensagem do modelo. Cada bloco de uma resposta repete o mesmo uso, então a chave é o id dela."""
    by_message: dict[str, TokenUsage] = {}
    model = None
    spans: list[tuple[datetime, datetime]] = []
    for entry in entries:
        if entry.get("type") not in ("user", "assistant"):
            continue
        at = _at(entry)
        if at is not None:
            if is_prompt(entry) or not spans:
                spans.append((at, at))
            else:
                spans[-1] = (spans[-1][0], max(at, spans[-1][1]))
        message = as_map(entry.get("message"))
        if entry.get("type") == "assistant" and message.get("model") != "<synthetic>":
            model = str(message["model"]) if message.get("model") else model
            by_message[str(message.get("id"))] = tokens_from(as_map(message.get("usage")))
    if not by_message:
        return NO_USAGE
    parts = list(by_message.values())
    tokens = TokenUsage(
        _add([p.input for p in parts]),
        _add([p.cache_creation for p in parts]),
        _add([p.cache_read for p in parts]),
        _add([p.output for p in parts]),
    )
    agent_ms = sum(round((end - start).total_seconds() * 1000) for start, end in spans) if spans else None
    return Usage(model, len(by_message), tokens, agent_ms)


def error_end(error: object) -> TurnEnd:
    return TurnEnd.QUOTA if error in _QUOTA else TurnEnd.FAILED


def turn_end(entries: Sequence[Entry]) -> TurnEnd:
    """Situação do último turno. Processo morto no meio continua RUNNING aqui: quem sabe é o terminal."""
    for entry in reversed(entries):
        if entry.get("type") not in ("user", "assistant") or entry.get("isSidechain"):
            continue
        if entry.get("isApiErrorMessage"):
            return error_end(entry.get("error"))
        if entry.get("type") == "user":
            return TurnEnd.RUNNING
        reason = as_map(entry.get("message")).get("stop_reason")
        if reason in ("end_turn", "stop_sequence"):
            return TurnEnd.COMPLETED
        return TurnEnd.FAILED if reason in ("max_tokens", "refusal") else TurnEnd.RUNNING
    return TurnEnd.RUNNING


def last_text(entries: Sequence[Entry]) -> str | None:
    for entry in reversed(entries):
        if entry.get("type") == "assistant" and not entry.get("isSidechain"):
            texts = [block_text(block) for block in blocks(entry) if block.get("type") == "text"]
            if texts:
                return "\n".join(texts)
    return None


def denials(entries: Sequence[Entry]) -> tuple[str, ...]:
    """Permissões negadas e avisos da proteção. O bloqueio de rede do terminal só aparece nos avisos."""
    found: dict[str, None] = {}
    names = {
        block.get("id"): block.get("name") for e in entries for block in blocks(e) if block.get("type") == "tool_use"
    }
    for entry in entries:
        for block in blocks(entry):
            if block.get("type") != "tool_result":
                continue
            name, text = names.get(block.get("tool_use_id"), "?"), block_text(block)
            if entry.get("toolDenialKind"):
                found[f"{name}: {text[:_MAX_DENIAL]}"] = None
            if name == "Bash":
                for group in _VIOLATIONS.findall(text):
                    found.update(dict.fromkeys(f"sandbox: {line[:_MAX_DENIAL]}" for line in group.splitlines() if line))
    return tuple(found)


def shell_runs(entries: Sequence[Entry]) -> list[tuple[str, str, bool]]:
    """(comando, saída, falhou) de cada comando que o harness rodou no terminal da conversa principal, na ordem.

    Vale só o par que o harness grava: o pedido de Bash e o resultado com o mesmo id, cada id uma vez. Texto do
    agente, saída de outro comando e resultado sem pedido não viram comando. Pedido negado, recusado antes de rodar
    ou com resultado em formato desconhecido também fica de fora: falta de prova nunca vira prova.
    """
    asked: dict[object, str] = {}
    found: list[tuple[str, str, bool]] = []
    for entry in entries:
        if entry.get("isSidechain"):
            continue
        results = [block for block in blocks(entry) if block.get("type") == "tool_result"]
        if entry.get("type") == "assistant":
            for block in blocks(entry):
                command = as_map(block.get("input")).get("command")
                if block.get("type") == "tool_use" and block.get("name") == "Bash" and isinstance(command, str):
                    asked[block.get("id")] = command
        elif entry.get("type") == "user" and len(results) == 1 and not entry.get("toolDenialKind"):
            run = asked.pop(results[0].get("tool_use_id"), None)
            text, failed = block_text(results[0]), results[0].get("is_error") is True
            report = as_map(entry.get("toolUseResult"))
            ran = bool(_EXIT.match(text)) if failed else isinstance(report.get("stdout"), str)
            if run is not None and ran:
                found.append((run, text, failed or report.get("interrupted") is True))
    return found


def reported_cost(entries: Sequence[Entry]) -> int | None:
    """Custo da sessão inteira informado pelo harness, em milionésimos de dólar."""
    for entry in reversed(entries):
        cost = entry.get("total_cost_usd", entry.get("totalCostUSD"))
        if isinstance(cost, int | float) and not isinstance(cost, bool):
            return round(cost * 1_000_000)
    return None
