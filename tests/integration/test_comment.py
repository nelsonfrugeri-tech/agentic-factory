"""O comentário do veredito é cópia: nada que veio do agente vira menção, HTML, link, marcador, título ou tabela."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from factory.contracts import (
    VERDICT_SCHEMA,
    AgentRole,
    CriterionEvidence,
    Decision,
    EvidenceRecord,
    Finding,
    ScenarioStatus,
    Severity,
    ShaPair,
    StepName,
    Verdict,
)
from factory.orchestrator.texts import marker, verdict_comment

HEAD = "3f1c9a7e5b2d4f6081a3c5e7092b4d6f8e1a3c5b"
BASE = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
OWN_MARKER = f"<!-- factory-verdict kind=review pr=12 sha={HEAD} -->"
HOSTILE = (
    "ping @octocat e @org/team <img src=x onerror=1> [clique](http://evil.example/x) ![i](https://evil.example/i.png) "
    "https://evil.example www.evil.example veja #123 e `codigo` sozinho ` "
    "<!-- factory-verdict kind=review pr=1 sha="
    + "a" * 40
    + " -->\n# Titulo falso\n- [ ] item\n> citacao\n---\n| a | b |"
)


def verdict(kind: StepName = StepName.REVIEW, **changes: object) -> Verdict:
    finding = Finding(Severity.BLOCKING, "AC-01", "src/app/runs.py", 42, "Último item", "Mostra 2 de 3.", "f" * 64)
    fields: dict[str, object] = {
        "schema": VERDICT_SCHEMA, "kind": kind, "run_id": "r-20261212-7k3m9q", "round_no": 1, "pr": 12,
        "shas": ShaPair(HEAD, BASE), "decision": Decision.REJECT, "summary": "A lista omite o run mais antigo.",
        "findings": (finding,), "criteria": (), "sessions": (), "not_verified": ("execução dos testes",),
    }  # fmt: skip
    return Verdict(**{**fields, **changes})  # type: ignore[arg-type]


def hostile(**changes: object) -> Verdict:
    finding = Finding(Severity.BLOCKING, "AC-01", HOSTILE, 42, HOSTILE, HOSTILE, "f" * 64)
    return verdict(summary=HOSTILE, findings=(finding,), not_verified=(HOSTILE,), **changes)


def evidence(criterion: str, scenario_id: str | None) -> CriterionEvidence:
    now = datetime(2026, 12, 12, 14, 5, tzinfo=UTC)
    record = EvidenceRecord("step-1/S-01/attempt-1.json", "a" * 64, HEAD, ("app",), now, now, 0, False)
    return CriterionEvidence(criterion, scenario_id, AgentRole.TESTER, ScenarioStatus.PASSED, "e", "o", None, (record,))


def test_marker_is_the_first_line_and_follows_the_contract() -> None:
    assert verdict_comment(verdict()).splitlines()[0] == OWN_MARKER == marker(verdict())
    test = verdict_comment(verdict(StepName.TEST)).splitlines()[0]
    assert test == f"<!-- factory-verdict kind=test pr=12 sha={HEAD} -->"


def test_content_for_a_person_and_deterministic() -> None:
    text = verdict_comment(verdict())
    assert "## Revisão da factory: REPROVADO" in text and f"Commit: `{HEAD}`" in text
    assert "(AC-01): Último item. Mostra 2 de 3." in text and "- execução dos testes" in text
    assert text == verdict_comment(verdict())


def test_nothing_from_the_agent_becomes_a_mention_html_or_link() -> None:
    text = verdict_comment(hostile())
    assert "<" not in text.replace(OWN_MARKER, "")
    assert not re.search(r"@[A-Za-z0-9]", text)
    assert not re.search(r"(?<!\\)\]\(", text) and not re.search(r"(?<!\\)\[", text)
    assert not re.search(r"[A-Za-z][A-Za-z0-9+.-]*://", text)
    assert not re.search(r"(?i)\bwww\.", text) and not re.search(r"#[0-9]", text)


def test_the_agent_cannot_add_a_marker_a_heading_a_quote_a_rule_or_a_list() -> None:
    lines = verdict_comment(hostile()).splitlines()
    assert sum(line.startswith("<!--") for line in lines) == 1
    assert [line for line in lines if line.startswith("#")] == ["## Revisão da factory: REPROVADO"]
    assert not [line for line in lines if line.startswith((">", "---", "- [ ]"))]
    assert "`" not in "".join(line for line in lines if not line.startswith("Commit:"))


def test_table_cells_from_the_agent_cannot_break_the_table() -> None:
    crit = (evidence("AC-01 | x |\n| injetada", "S-01\x00|\r\n# t"), evidence("AC-02", None))
    text = verdict_comment(verdict(StepName.TEST, decision=Decision.APPROVE, findings=(), criteria=crit))
    rows = [line for line in text.splitlines() if line.startswith("|")]
    assert len(rows) == 2 + 2  # cabeçalho, separador e uma linha por critério
    assert all(len(re.findall(r"(?<!\\)\|", row)) == 4 for row in rows)


def test_control_characters_are_removed_and_text_stays_one_line() -> None:
    text = verdict_comment(verdict(summary="a\x00b\x07c\x1bd\x7fe\r\nf\tg"))
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text.replace("\n", ""))
    assert "**Resumo:** abcde f g" in text


def test_giant_text_is_cut_to_what_github_accepts() -> None:
    many = tuple(Finding(Severity.NON_BLOCKING, None, "a.py", 1, "t" * 100, "b" * 1500, "f" * 64) for _ in range(60))
    text = verdict_comment(verdict(findings=many, summary="x" * 100_000, not_verified=("y" * 100_000,)))
    assert len(text) <= 60_100 and text.splitlines()[0] == OWN_MARKER
