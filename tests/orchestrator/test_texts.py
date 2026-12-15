"""Os textos que a factory manda ao developer-factory."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from factory.contracts import (
    VERDICT_SCHEMA,
    Decision,
    Delivery,
    Scenario,
    ScenarioKind,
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


def test_o_aceite_manda_rodar_antes_o_que_o_cenario_principal_pede() -> None:
    """Ciclo real Go de 2026-12-15: o UAT mandava rodar `bin/ids -n 3`, mas `bin/` não existe sem o build (S-10)."""
    build = Scenario(
        "S-10",
        "AC-06",
        ScenarioKind.ACCEPTANCE,
        "Compilar",
        "Compilar.",
        "compila",
        command=("go", "build", "-o", "bin/ids", "."),
    )
    main = Scenario(
        "S-01",
        "AC-02",
        ScenarioKind.ACCEPTANCE,
        "Três",
        "Pedir três.",
        "três linhas",
        depends_on=("S-10",),
        main=True,
        command=("bin/ids", "-n", "3"),
    )
    shas = ShaPair("a" * 40, "b" * 40)
    delivery = Delivery("factory/r-1", shas, Path("/w"), (), (), (), None, ())
    text = texts.uat_question(delivery, main, False, (build, main))
    assert "Antes, rode `go build -o bin/ids .`" in text
    assert text.index("go build") < text.index("`bin/ids -n 3`")
    assert "Antes" not in texts.uat_question(delivery, replace(main, depends_on=()), False, (build, main))
