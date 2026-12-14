"""Os textos que a factory manda ao developer-factory."""

from dataclasses import replace
from datetime import UTC, datetime

from factory.contracts import (
    VERDICT_SCHEMA,
    Decision,
    ScenarioStatus,
    ShaPair,
    StepName,
    Verdict,
    VerdictRecord,
    VerdictStatus,
)
from factory.orchestrator import texts
from tests.orchestrator.fakes import evidence, finding

VERDICT = Verdict(
    VERDICT_SCHEMA, StepName.REVIEW, "r-1", 1, ShaPair("a" * 40, "b" * 40), Decision.REJECT, "reprovado",
    (finding("app.py"),), (), (), (),
)  # fmt: skip


def test_pedido_de_correcao_diz_qual_cenario_falhou() -> None:
    failed = replace(
        evidence(),
        criterion="AC-02",
        scenario_id="S-02",
        status=ScenarioStatus.FAILED,
        expected="recusa",
        observed="leu",
    )
    security = replace(VERDICT, kind=StepName.SECURITY, findings=(), criteria=(failed,))
    approved = replace(VERDICT, kind=StepName.TEST, decision=Decision.APPROVE, summary="passou tudo")
    partial = replace(approved, decision=Decision.RESERVATIONS, summary="passou com ressalva")
    now = datetime(2026, 12, 12, tzinfo=UTC)
    records = [VerdictRecord("s", VerdictStatus.VALID, None, v, "h", "raw", now) for v in (security, approved, partial)]
    text = texts.rejection(records)
    assert "AC-02, S-02: esperado recusa; observado leu" in text
    assert "passou tudo" not in text and "ressalva" not in text
