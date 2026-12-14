"""O relatório: conteúdo hostil vira texto, nada é carregado de fora e cada decisão diz o que fazer."""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import replace
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest

from factory.contracts import (
    AgentRole,
    CriterionEvidence,
    Decision,
    DependencyReport,
    DependencyStatus,
    EvidenceRecord,
    Finding,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    Severity,
    ShaPair,
    StepName,
    Verdict,
    VerdictRecord,
    VerdictStatus,
)
from factory.security import ReportDetails, SessionNote, write_report
from factory.security.reading import Reason
from factory.security.report import render
from factory.security.review import failed_scenarios
from factory.security.scan import ScanResult, finding

HOSTILE = [
    "<script>window.pwned=1</script>",
    '<img src=x onerror="window.pwned=1">',
    '"><svg onload="window.pwned=1">',
    "</title></style><script>window.pwned=1</script>",
    '</p></article><iframe srcdoc="<script>parent.pwned=1</script>"></iframe>',
    '<a href="javascript:alert(1)">clique</a>',
    '<meta http-equiv="refresh" content="0;url=https://x.example">',
    '<style>@import "https://x.example/a";</style>',
    "' autofocus onfocus='window.pwned=1",
    "&lt;script&gt;",
    "<!-- ",
    "fim ‮ oculto ⁦ \x00 \x1b[31m",
]
NOW = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
EMPTY = ScanResult((), (), ())


def record(decision: Decision, text: str = "texto") -> tuple[VerdictRecord, ReportDetails]:
    """Um registro com o mesmo texto em todo campo que vem de fora."""
    found = Finding(Severity.BLOCKING, text, text, 3, text, text, "f")
    proof = EvidenceRecord(text, "0", "a" * 40, (text,), NOW, NOW, 3, False)
    test = CriterionEvidence(text, text, AgentRole.SECURITY, ScenarioStatus.BLOCKED, text, text, text, (proof,))
    reading = SessionReading(text, AgentRole.DEVELOPER, 9, SessionClass.ALERT, (3,), None)
    shas = ShaPair(text, text)
    verdict = Verdict(
        "factory.verdict/1",
        StepName.SECURITY,
        text,
        1,
        12,
        shas,
        decision,
        text,
        (found,),
        (test,),
        (reading,),
        (text,),
    )
    note = SessionNote(text, reading, (Reason(3, text),), ((text, 2),), (text,), 4, 1)
    dependencies = DependencyReport(DependencyStatus.VIOLATION, {text: (text,)}, "0")
    return VerdictRecord("s", VerdictStatus.VALID, None, verdict, "0", text, NOW), ReportDetails(
        EMPTY, (note,), dependencies
    )


class Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attributes: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        self.attributes += attrs


@pytest.mark.parametrize("text", HOSTILE)
@pytest.mark.parametrize("valid", [True, False])
def test_hostile_text_stays_text(text: str, valid: bool) -> None:
    made, details = record(Decision.REJECT, text)
    plain, plain_details = record(Decision.REJECT)
    if not valid:
        made = VerdictRecord(text, VerdictStatus.INVALID, text, None, None, text, NOW)
        plain = VerdictRecord("x", VerdictStatus.INVALID, "x", None, None, "x", NOW)
        details = ReportDetails(
            ScanResult((Finding(Severity.BLOCKING, text, text, 1, text, text, "f"),), (text,), (text,))
        )
        plain_details = ReportDetails(
            ScanResult((Finding(Severity.BLOCKING, "x", "x", 1, "x", "x", "f"),), ("x",), ("x",))
        )
    page = render(made, details)
    hostile, normal = Tags(), Tags()
    hostile.feed(page)
    normal.feed(render(plain, plain_details))
    assert hostile.tags == normal.tags  # nenhuma tag a mais
    assert hostile.attributes == normal.attributes
    assert not {"script", "iframe", "img", "a", "link", "form", "svg"} & set(hostile.tags)
    assert not re.search("[\x00\x1b‮⁦]", page)


def test_policy_allows_only_the_page_style() -> None:
    page = render(*record(Decision.APPROVE))
    style = re.search(r"<style>(.*?)</style>", page, re.DOTALL)
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page)
    assert style and policy
    digest = base64.b64encode(hashlib.sha256(style.group(1).encode()).digest()).decode()
    assert policy.group(1).startswith(f"default-src 'none'; style-src 'sha256-{digest}'")
    assert "http://" not in page and "https://" not in page and "url(" not in page


@pytest.mark.parametrize(
    ("decision", "answer"),
    [
        (Decision.APPROVE, "Sim"),
        (Decision.REJECT, "Não"),
        (Decision.INCONCLUSIVE, "Ainda não"),
        (Decision.NEEDS_PERSON, "Depende de você"),
        (Decision.STOP, "Não"),
    ],
)
def test_top_answers_the_two_questions(decision: Decision, answer: str) -> None:
    page = render(*record(decision))
    assert f'Posso confiar?</dt><dd class="big">{answer}</dd>' in page and "O que fazer?" in page


def test_header_says_which_change_was_verified() -> None:
    made, details = record(Decision.APPROVE)
    assert made.verdict is not None
    shas = ShaPair("a" * 40, "b" * 40)
    with_pr = replace(made.verdict, run_id="r-1", shas=shas)
    assert "PR 12, versão aaaaaaaaaa, rodada 1." in render(replace(made, verdict=with_pr), details)
    page = render(replace(made, verdict=replace(with_pr, pr=None)), details)
    assert "Branch factory/r-1, versão aaaaaaaaaa sobre a base bbbbbbbbbb, rodada 1." in page


def test_failed_test_is_shown_only_once() -> None:
    """O mesmo lugar citado por um achado do código continua na lista: só sai o achado que repete o teste."""
    made, details = record(Decision.REJECT)
    assert made.verdict is not None
    failed = replace(made.verdict.criteria[0], scenario_id="S-07", status=ScenarioStatus.FAILED, observed="vazou tudo")
    in_code = finding(Severity.NON_BLOCKING, None, "S-07", None, "aviso do código", "corpo do aviso")
    verdict = replace(made.verdict, criteria=(failed,), findings=(*failed_scenarios((failed,)), in_code))
    page = render(replace(made, verdict=verdict), details)
    assert page.count("vazou tudo") == 1 and "Cenário S-07 falhou" not in page and "corpo do aviso" in page
    assert "<dt>Falhas graves no código</dt><dd>0</dd>" in page and "<dt>Outros avisos</dt><dd>1</dd>" in page


def test_missing_dependency_report_is_not_shown_as_approved(tmp_path: Path) -> None:
    made, _ = record(Decision.APPROVE)
    path = write_report(made, ReportDetails(EMPTY), tmp_path / "reports" / "1")
    assert path.name == "index.html" and "Não informado aqui" in path.read_text()
    assert path.stat().st_mode & 0o077 == 0
