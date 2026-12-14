"""A tabela de estados inteira, escrita aqui de novo. Só o que está nela pode acontecer."""

from __future__ import annotations

from itertools import product

import pytest

from factory.contracts import DecisionKind, RunEvent, RunState
from factory.registry.transitions import allowed, answered_kinds

S, E = RunState, RunEvent
FINAL = (S.DELIVERED, S.NOT_DELIVERED, S.CANCELLED)
STILL = (S.DRAFT, S.PAUSED, S.WAITING_PERSON, *FINAL)
ACTIVE = tuple(state for state in S if state not in STILL)

# specs/004-builder-e-architect/contracts.md, seção 2.
LOCAL = {
    (S.DRAFT, E.PLAN_CONFIRMED, S.BUILDING),
    (S.BUILDING, E.DEVELOPER_DONE, S.CHECKING),
    (S.CHECKING, E.CHANGE_REFUSED, S.BUILDING),
    (S.CHECKING, E.CHECKED, S.VERIFYING),
    (S.VERIFYING, E.ALL_APPROVED, S.REVIEW_GATE),
    (S.VERIFYING, E.VERIFIED_WITH_RESERVATIONS, S.REVIEW_GATE),
    (S.VERIFYING, E.REJECTED, S.BUILDING),
    (S.REVIEW_GATE, E.GATE_ACCEPTED, S.UAT_GATE),
    (S.UAT_GATE, E.GATE_ACCEPTED, S.DELIVERED),
    (S.REVIEW_GATE, E.GATE_REFUSED, S.BUILDING),
    (S.UAT_GATE, E.GATE_REFUSED, S.BUILDING),
    (S.WAITING_PERSON, E.PLAN_CHANGE_CHOSEN, S.DRAFT),
    *product((S.VERIFYING, S.REVIEW_GATE, S.UAT_GATE), (E.HEAD_CHANGED, E.BASE_CHANGED), (S.CHECKING,)),
    *product(ACTIVE, (E.PERSON_NEEDED,), (S.WAITING_PERSON,)),
    *product(ACTIVE, (E.DEPENDENCY_DOWN, E.PAUSE_REQUESTED), (S.PAUSED,)),
    *product((state for state in S if state not in FINAL), (E.CANCEL_CONFIRMED,), (S.CANCELLED,)),
}
# O fluxo com GitHub, que sai no commit 3.5.
WITH_GITHUB = {
    (S.BUILDING, E.DEVELOPER_DONE, S.PUBLISHING),
    (S.PUBLISHING, E.CHANGE_REFUSED, S.BUILDING),
    (S.PUBLISHING, E.CI_FAILED, S.BUILDING),
    (S.PUBLISHING, E.CI_PASSED, S.VERIFYING),
    (S.UAT_GATE, E.GATE_ACCEPTED, S.MERGING),
    (S.MERGING, E.MERGED, S.DELIVERING),
    (S.DELIVERING, E.SMOKE_PASSED, S.DELIVERED),
    (S.DELIVERING, E.SMOKE_FAILED, S.WAITING_PERSON),
    *product(
        (S.PUBLISHING, S.VERIFYING, S.REVIEW_GATE, S.UAT_GATE, S.MERGING),
        (E.HEAD_CHANGED, E.BASE_CHANGED),
        (S.PUBLISHING,),
    ),
}


def test_so_a_tabela_pode_acontecer() -> None:
    """Todas as combinações de estado, evento e destino, sem nenhum estado a que voltar."""
    found = {(state, event, to) for state, event, to in product(S, E, S) if allowed(state, event, to, None)}
    back = set(product((S.WAITING_PERSON,), (E.PERSON_ANSWERED,), (S.BUILDING, S.NOT_DELIVERED)))
    assert found == LOCAL | WITH_GITHUB | back


@pytest.mark.parametrize("resume", ACTIVE)
def test_volta_so_para_onde_parou(resume: RunState) -> None:
    for event in (E.DEPENDENCY_BACK, E.RESUME_REQUESTED):
        assert [to for to in S if allowed(S.PAUSED, event, to, resume)] == [resume]
    answered = {to for to in S if allowed(S.WAITING_PERSON, E.PERSON_ANSWERED, to, resume)}
    assert answered == {resume, S.BUILDING, S.NOT_DELIVERED}


def test_sha_novo_consome_as_respostas_de_gate() -> None:
    for state, event in product((S.VERIFYING, S.REVIEW_GATE, S.UAT_GATE), (E.HEAD_CHANGED, E.BASE_CHANGED)):
        assert {DecisionKind.REVIEW_GATE, DecisionKind.UAT_GATE} <= set(answered_kinds(state, event, S.CHECKING))


def test_limite_do_ambiente_para_o_run_e_so_vale_uma_vez() -> None:
    assert DecisionKind.ENVIRONMENT_LIMIT in answered_kinds(S.WAITING_PERSON, E.PERSON_ANSWERED, S.BUILDING)
    assert DecisionKind.ENVIRONMENT_LIMIT not in answered_kinds(S.VERIFYING, E.PERSON_NEEDED, S.WAITING_PERSON)
