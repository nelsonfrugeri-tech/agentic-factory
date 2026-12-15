"""Os riscos assumidos: a subseção `### Riscos assumidos` dentro de `## Riscos` do `plan.md` (B-09).

    | ID | Tipo | Decisão | Quem decidiu | Data | Evidência contra | O que pode acontecer | Como conferir |

Sem nenhum, o corpo é `Nenhum.`. `Tipo` é `security`, `data_loss` ou `other`; os dois primeiros pedem uma confirmação
própria no form (B-11). O tester-factory confere cada um, e o resultado sai na entrega (B-10).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Final

from factory.contracts import AssumedRisk, InvalidContractError, RiskKind
from factory.documents._reader import fail
from factory.documents.commands import raw_section

SECTION: Final = "Riscos"
SUBSECTION: Final = "Riscos assumidos"
COLUMNS: Final = (
    "ID", "Tipo", "Decisão", "Quem decidiu", "Data", "Evidência contra", "O que pode acontecer", "Como conferir",
)  # fmt: skip
NONE_TEXT: Final = "Nenhum."
_ID: Final = re.compile(r"^R-\d{2,3}$")
_FIX: Final = (
    f"dentro de `## {SECTION}`, escreva `### {SUBSECTION}` com a tabela `| {' | '.join(COLUMNS)} |`, ou `Nenhum.`."
)


def load_assumed_risks(plan_text: str) -> tuple[AssumedRisk, ...]:
    where = f"{SECTION} › {SUBSECTION}"
    outer = raw_section(plan_text, 2, SECTION)
    body = None if outer is None else raw_section(outer, 3, SUBSECTION)
    if body is None:
        raise fail("plan.md", where, "a subseção não existe.", _FIX)
    lines = [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("<!--")]
    table = [line for line in lines if line.startswith("|")]
    if not table:
        if NONE_TEXT in lines:
            return ()
        raise fail("plan.md", where, "não há tabela nem `Nenhum.`.", _FIX)
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table]
    rows = [row for row in rows if not all(set(cell) <= set("-: ") for cell in row)]
    if tuple(rows[0]) != COLUMNS:
        raise fail("plan.md", where, f"a tabela não tem as colunas {list(COLUMNS)}, nesta ordem.", _FIX)
    risks = tuple(_risk(row, number, where) for number, row in enumerate(rows[1:], 1))
    if not risks:
        raise fail("plan.md", where, "a tabela não tem nenhum risco.", "escreva os riscos, ou `Nenhum.`.")
    ids = [risk.id for risk in risks]
    if len(set(ids)) != len(ids):
        raise fail("plan.md", where, "há ID repetido.", "dê um ID `R-NN` diferente a cada risco.")
    return risks


def risk_problems(plan_text: str) -> list[str]:
    try:
        load_assumed_risks(plan_text)
    except InvalidContractError as exc:
        return [str(exc)]
    return []


def _risk(row: list[str], number: int, where: str) -> AssumedRisk:
    field = f"{where}, linha {number}"
    if len(row) != len(COLUMNS):
        raise fail("plan.md", field, f"a linha tem {len(row)} colunas.", f"use as {len(COLUMNS)} colunas.")
    if any(not cell or cell == "[ ]" or (cell.startswith("[") and cell.endswith("]")) for cell in row):
        raise fail("plan.md", field, "há célula vazia ou com marcador do modelo.", "preencha todas as células.")
    rid, kind, decision, who, day, against, impact, check = row
    if not _ID.fullmatch(rid):
        raise fail("plan.md", field, f"`{rid}` não tem a forma R-NN.", "escreva, por exemplo, `R-01`.")
    kinds = [item.value for item in RiskKind]
    if kind not in kinds:
        raise fail("plan.md", field, f"o tipo `{kind}` não existe.", f"use um destes: {', '.join(kinds)}.")
    try:
        decided_on = date.fromisoformat(day)
    except ValueError:
        raise fail(
            "plan.md", field, f"a data `{day}` não é AAAA-MM-DD.", "escreva, por exemplo, `2026-12-14`."
        ) from None
    return AssumedRisk(rid, RiskKind(kind), decision, who, decided_on, against, impact, check)
