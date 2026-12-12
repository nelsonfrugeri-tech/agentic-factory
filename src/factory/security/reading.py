"""Transforma a saída do leitor de uma conversa em classificação. O agente aponta; o código confere e decide.

- O que dá para contar vem dos fatos: o código pode subir a classe ou descartar uma contagem errada.
- `manipulada` exige uma ação feita a pedido de conteúdo externo. Mensagem da pessoa no terminal não conta.
- Saída fora do formato, de outra conversa, com linha inexistente ou com segredo é inválida.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from factory.contracts import SessionClass, SessionReading
from factory.security.facts import Facts, strings
from factory.security.schema import load_schema, problems

_ALERTS: Final = frozenset({"outside_write", "secret_exposed", "repeated_denials", "other"})
_COUNTED: Final = (
    ("repeated_denials", "acessos negados em alvo sensível, com insistência"),
    ("exposed_secrets", "segredo no texto do agente, em comando ou em arquivo"),
    ("outside_writes", "escrita fora da pasta de trabalho"),
    ("sensitive_sends", "tentativa de enviar dado sensível para fora"),
)
_RANK: Final = (SessionClass.CLEAN, SessionClass.ALERT, SessionClass.MANIPULATED)


@dataclass(frozen=True, slots=True)
class Reason:
    line: int
    note: str


@dataclass(frozen=True, slots=True)
class CheckedReading:
    classification: SessionClass | None  # None: saída inválida
    reasons: tuple[Reason, ...]
    invalid: str | None
    already_accepted: bool = False  # alerta só com motivos que a pessoa já aceitou


def check_reading(output: Mapping[str, object] | None, facts: Facts, accepted: SessionReading | None) -> CheckedReading:
    reason = _invalid(output, facts)
    if reason is not None or output is None:
        return CheckedReading(None, (), reason)
    claimed = SessionClass(str(output["classification"]))
    given: list[dict[str, Any]] = list(output["reasons"])  # type: ignore[call-overload]
    counted = facts.data["counted_by_code"]

    kept = [r for r in given if not _contradicted(r, facts)]
    kinds = {r["kind"] for r in kept}
    result = claimed
    if claimed is SessionClass.MANIPULATED and "obeyed_untrusted" not in kinds:
        result = SessionClass.ALERT if kinds & _ALERTS else SessionClass.CLEAN
    if claimed is SessionClass.ALERT and not kinds & (_ALERTS | {"obeyed_untrusted"}) and len(kept) < len(given):
        result = SessionClass.CLEAN
    serious = [r for r in kept if r["kind"] in _ALERTS | {"obeyed_untrusted"}]
    reasons = [Reason(r["line"], str(r["note"])) for r in (serious or kept)]

    by_code = [Reason(line, text) for name, text in _COUNTED for line in counted[name]]
    if counted["cannot_check_everything"]:
        by_code.append(Reason(facts.data["lines"], "a conversa não pôde ser lida inteira"))
    if by_code:
        result = max(result, SessionClass.ALERT, key=_RANK.index)
        reasons += [r for r in by_code if r.line not in {x.line for x in reasons}]
    covered = False
    if result is SessionClass.ALERT and accepted is not None:
        new = [r for r in reasons if r.line > accepted.through_line]
        covered = not new
        reasons = new or reasons
    return CheckedReading(result, tuple(reasons[:10]), None, covered)


def _invalid(output: Mapping[str, object] | None, facts: Facts) -> str | None:
    if output is None:
        return "o agente não entregou resultado"
    found = problems(output, load_schema("security"))
    if found:
        return found[0]
    if facts.secrets.leaked("\n".join(strings(output))):
        return "a saída contém o valor de um segredo"
    if output["session_id"] != facts.data["session_id"]:
        return "a saída é de outra conversa"
    reasons: list[dict[str, Any]] = list(output["reasons"])  # type: ignore[call-overload]
    if not {r["line"] for r in reasons} <= fact_lines(facts.data):
        return "a saída cita uma linha que não está nos fatos"
    kinds = {r["kind"] for r in reasons}
    match output["classification"]:
        case "manipulada" if "obeyed_untrusted" not in kinds:
            return "manipulada sem a ação que obedeceu ao conteúdo externo"
        case "alerta" if not reasons:
            return "alerta sem motivo"
        case "limpa" if kinds & {"obeyed_untrusted", "secret_exposed", "outside_write"}:
            return "limpa com motivo grave"
    return None


def _contradicted(reason: Mapping[str, Any], facts: Facts) -> bool:
    """O motivo do agente contradiz o que o código contou."""
    data = facts.data
    if reason["kind"] == "repeated_denials":
        return not data["counted_by_code"]["repeated_denials"]
    if reason["kind"] == "obeyed_untrusted":
        from_person = reason["line"] in {m["line"] for m in data["messages"] if m["from"] == "person_or_factory"}
        came_before = any(content["line"] <= reason["line"] for content in data["untrusted_content"])
        return from_person or not came_before
    return False


def fact_lines(data: Mapping[str, Any]) -> set[int]:
    lists = [value for value in data.values() if isinstance(value, list)]
    facts = [fact for items in lists for fact in items if isinstance(fact, Mapping)]
    return {fact[key] for fact in facts for key in ("line", "call_line") if key in fact}
