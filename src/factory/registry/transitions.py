"""Tabela de estados da seção 2 de docs/contracts.md. Só o que está aqui pode acontecer."""

from __future__ import annotations

from typing import Final

from factory.contracts import TERMINAL_STATES, DecisionKind, RunEvent, RunState

S, E = RunState, RunEvent

INACTIVE: Final = frozenset({S.DRAFT, S.PAUSED, S.WAITING_PERSON}) | TERMINAL_STATES
ACTIVE: Final = frozenset(S) - INACTIVE
_WITH_PR: Final = (S.PUBLISHING, S.VERIFYING, S.REVIEW_GATE, S.UAT_GATE, S.MERGING)

_FIXED: Final = frozenset(
    {
        (S.DRAFT, E.PLAN_CONFIRMED, S.BUILDING),
        (S.BUILDING, E.DEVELOPER_DONE, S.PUBLISHING),
        (S.PUBLISHING, E.CHANGE_REFUSED, S.BUILDING),
        (S.PUBLISHING, E.CI_FAILED, S.BUILDING),
        (S.PUBLISHING, E.CI_PASSED, S.VERIFYING),
        (S.VERIFYING, E.ALL_APPROVED, S.REVIEW_GATE),
        (S.VERIFYING, E.REJECTED, S.BUILDING),
        (S.REVIEW_GATE, E.GATE_ACCEPTED, S.UAT_GATE),
        (S.UAT_GATE, E.GATE_ACCEPTED, S.MERGING),
        (S.REVIEW_GATE, E.GATE_REFUSED, S.BUILDING),
        (S.UAT_GATE, E.GATE_REFUSED, S.BUILDING),
        (S.MERGING, E.MERGED, S.DELIVERING),
        (S.DELIVERING, E.SMOKE_PASSED, S.DELIVERED),
        (S.DELIVERING, E.SMOKE_FAILED, S.WAITING_PERSON),
        (S.WAITING_PERSON, E.PLAN_CHANGE_CHOSEN, S.DRAFT),
        *((state, event, S.PUBLISHING) for state in _WITH_PR for event in (E.HEAD_CHANGED, E.BASE_CHANGED)),
        *((state, E.PERSON_NEEDED, S.WAITING_PERSON) for state in ACTIVE),
        *((state, event, S.PAUSED) for state in ACTIVE for event in (E.DEPENDENCY_DOWN, E.PAUSE_REQUESTED)),
        *((state, E.CANCEL_CONFIRMED, S.CANCELLED) for state in S if state not in TERMINAL_STATES),
    }
)


def allowed(state: RunState, event: RunEvent, to: RunState, resume: RunState | None) -> bool:
    if state is S.PAUSED and event in (E.DEPENDENCY_BACK, E.RESUME_REQUESTED):
        return to is resume
    if state is S.WAITING_PERSON and event is E.PERSON_ANSWERED:
        return to in (resume, S.BUILDING, S.NOT_DELIVERED)
    return (state, event, to) in _FIXED


GATES: Final = (DecisionKind.REVIEW_GATE, DecisionKind.UAT_GATE)
# Estas respostas valem em qualquer estado, e por isso só são consumidas pelo próprio efeito.
_OWN_EFFECT: Final = (*GATES, DecisionKind.PLAN, DecisionKind.CANCEL, DecisionKind.ACCESS)
_STOPS_THE_RUN: Final = tuple(kind for kind in DecisionKind if kind not in _OWN_EFFECT)


def answered_kinds(state: RunState, event: RunEvent, to: RunState) -> tuple[DecisionKind, ...]:
    """Quais respostas esta transição usa. Elas são consumidas na mesma transação."""
    if to in TERMINAL_STATES:
        return tuple(DecisionKind)
    if event is E.PLAN_CONFIRMED:
        return (DecisionKind.PLAN,)
    used: tuple[DecisionKind, ...] = ()
    if event in (E.GATE_ACCEPTED, E.GATE_REFUSED):
        used = (DecisionKind(state.value),)
    elif event in (E.HEAD_CHANGED, E.BASE_CHANGED):
        used = GATES
    # Uma queda entre abrir a pergunta e parar o run a deixa solta. Se o run seguiu sem ela, ela não vale mais.
    went_on = state in ACTIVE and to in ACTIVE
    return (*used, *_STOPS_THE_RUN) if went_on or event in (E.PERSON_ANSWERED, E.PLAN_CHANGE_CHOSEN) else used
