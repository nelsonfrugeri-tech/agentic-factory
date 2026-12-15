"""Os riscos assumidos são lidos do plan.md (B-09), com cada campo conferido. Sem eles, `Nenhum.`."""

from __future__ import annotations

from datetime import date

import pytest

from factory.contracts import InvalidContractError, RiskKind
from factory.documents import load_assumed_risks

HEADER = (
    "| ID | Tipo | Decisão | Quem decidiu | Data | Evidência contra | O que pode acontecer | Como conferir |\n"
    "|---|---|---|---|---|---|---|---|\n"
)
ROW = "| R-01 | data_loss | seguir sem backup | Ana | 2026-12-10 | o disco já falhou | perder itens | ler o arquivo |"


def plan(body: str, after: str = "## Segurança\n\nnada\n") -> str:
    return (
        f"# Plano\n\n## Riscos\n\n| Risco | Resposta |\n|---|---|\n| a | b |\n\n### Riscos assumidos\n\n{body}\n{after}"
    )


def test_a_risk_is_read_with_every_field() -> None:
    (risk,) = load_assumed_risks(plan(HEADER + ROW + "\n"))
    assert (risk.id, risk.kind, risk.decided_by, risk.decided_on) == (
        "R-01",
        RiskKind.DATA_LOSS,
        "Ana",
        date(2026, 12, 10),
    )
    assert (risk.evidence_against, risk.impact, risk.how_to_check) == (
        "o disco já falhou",
        "perder itens",
        "ler o arquivo",
    )


def test_none_is_no_risk() -> None:
    assert load_assumed_risks(plan("Nenhum.\n")) == ()


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("", "não há tabela"),
        (HEADER, "nenhum risco"),
        (HEADER + ROW.replace("R-01", "R1") + "\n", "R-NN"),
        (HEADER + ROW.replace("data_loss", "money") + "\n", "o tipo `money` não existe"),
        (HEADER + ROW.replace("2026-12-10", "10/12/2026") + "\n", "AAAA-MM-DD"),
        (HEADER + ROW.replace("Ana", "[quem]") + "\n", "célula vazia"),
        (HEADER + ROW + "\n" + ROW + "\n", "ID repetido"),
        (HEADER.replace("| Data ", "| Dia ") + ROW + "\n", "colunas"),
    ],
)
def test_a_risk_out_of_format_is_explained(body: str, said: str) -> None:
    with pytest.raises(InvalidContractError, match=said):
        load_assumed_risks(plan(body))


def test_the_subsection_must_be_inside_the_risks_section() -> None:
    text = "# Plano\n\n## Riscos\n\nnada\n\n## Outra\n\n### Riscos assumidos\n\nNenhum.\n"
    with pytest.raises(InvalidContractError, match="a subseção não existe"):
        load_assumed_risks(text)
