"""As decisões puras: sem disco, sem relógio e sem processo."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from factory.contracts import (
    VERDICT_SCHEMA,
    VERIFICATION_STEPS,
    AdviceOutcome,
    AdvisorAction,
    Decision,
    DecisionKind,
    GateMode,
    Gates,
    Limits,
    PlanSnapshot,
    PullRequest,
    Run,
    RunState,
    ShaPair,
    Step,
    StepName,
    StepStatus,
    TimeKind,
    TimeSegment,
    Verdict,
    VerdictRecord,
    VerdictStatus,
)
from factory.orchestrator import decide
from factory.orchestrator.decide import FOR_DEVELOPER, FOR_VERIFIER, combine, judge_advice, merge_blockers

NOW = datetime(2026, 12, 12, 14, tzinfo=UTC)
SHAS = ShaPair("a" * 40, "b" * 40)
PLAN = PlanSnapshot(1, {}, 2, Gates(GateMode.AUTO, GateMode.AUTO), Limits(5, 510))
RUN = Run(
    "r-1", "p-1", Path("/repo"), "003-x", "objetivo", "main", RunState.MERGING, None, None, PLAN, "factory/r-1", 7,
    SHAS, 5, 5, 0, 0, 0, NOW, NOW,
)  # fmt: skip
PR = PullRequest(7, "", True, False, None, SHAS)


def verdict(kind: StepName, decision: Decision = Decision.APPROVE, shas: ShaPair = SHAS) -> VerdictRecord:
    content = Verdict(VERDICT_SCHEMA, kind, "r-1", 5, 7, shas, decision, "", (), (), (), ())
    return VerdictRecord("s", VerdictStatus.VALID, None, content, "hash", "raw", NOW)


def step(name: StepName, status: StepStatus, attempt: int = 1) -> Step:
    return Step(
        "s", "r-1", name, None, 1, "a" * 40, attempt, "main", status, None, None, None, None, None, False, None, None
    )


APPROVED = {kind: verdict(kind) for kind in VERIFICATION_STEPS}


def test_merge_so_com_tudo_conferido() -> None:
    assert merge_blockers(RUN, PR, APPROVED) == ()


@pytest.mark.parametrize("kind", VERIFICATION_STEPS)
@pytest.mark.parametrize("decision", [d for d in Decision if d is not Decision.APPROVE])
def test_merge_barrado_por_qualquer_outra_decisao(kind: StepName, decision: Decision) -> None:
    assert merge_blockers(RUN, PR, APPROVED | {kind: verdict(kind, decision)})


@pytest.mark.parametrize("kind", VERIFICATION_STEPS)
def test_merge_barrado_por_veredito_ausente_invalido_ou_de_outro_commit(kind: StepName) -> None:
    invalid = replace(verdict(kind), status=VerdictStatus.INVALID)
    other_head = verdict(kind, shas=ShaPair("c" * 40, SHAS.base))
    other_base = verdict(kind, shas=ShaPair(SHAS.head, "c" * 40))
    swapped = verdict(next(item for item in VERIFICATION_STEPS if item is not kind))
    for record in (None, invalid, other_head, other_base, swapped):
        assert merge_blockers(RUN, PR, APPROVED | {kind: record})


@pytest.mark.parametrize(
    "pr",
    [
        replace(PR, open=False),
        replace(PR, merged=True),
        replace(PR, number=8),
        replace(PR, shas=ShaPair("c" * 40, SHAS.base)),
        replace(PR, shas=ShaPair(SHAS.head, "c" * 40)),
    ],
)
def test_merge_barrado_pelo_estado_do_pr(pr: PullRequest) -> None:
    assert merge_blockers(RUN, pr, APPROVED)


def test_merge_fora_da_etapa_de_merge() -> None:
    assert merge_blockers(replace(RUN, state=RunState.UAT_GATE), PR, APPROVED)


def test_precedencia_dos_vereditos() -> None:
    review, test, security = VERIFICATION_STEPS
    stop, reject = verdict(security, Decision.STOP), verdict(review, Decision.REJECT)
    doubt, alert = verdict(test, Decision.INCONCLUSIVE), verdict(security, Decision.NEEDS_PERSON)
    assert combine(APPROVED) is Decision.APPROVE
    assert combine({review: reject, test: doubt, security: stop}) is Decision.STOP
    assert combine({review: reject, test: doubt, security: alert}) is Decision.NEEDS_PERSON
    assert combine(APPROVED | {review: reject, test: doubt}) is Decision.REJECT
    assert combine(APPROVED | {test: None}) is Decision.INCONCLUSIVE
    assert combine({}) is Decision.INCONCLUSIVE


def test_ressalva_perde_para_tudo_o_que_nao_e_aprovacao() -> None:
    review, test, security = VERIFICATION_STEPS
    limit, partial = verdict(test, Decision.LIMIT_SUSPECTED), verdict(security, Decision.RESERVATIONS)
    reject, doubt = verdict(review, Decision.REJECT), verdict(review, Decision.INCONCLUSIVE)
    assert combine(APPROVED | {security: partial}) is Decision.RESERVATIONS
    assert combine(APPROVED | {security: partial, test: None}) is Decision.INCONCLUSIVE
    assert combine({review: doubt, test: limit, security: partial}) is Decision.LIMIT_SUSPECTED
    assert combine({review: reject, test: limit, security: partial}) is Decision.REJECT


def test_limite_so_barra_rodada_nova() -> None:
    assert decide.limit_reached(RUN, new_round=False) is None
    assert decide.limit_reached(RUN, new_round=True) == "rounds"
    assert decide.limit_reached(replace(RUN, extra_rounds=1), new_round=True) is None
    full = replace(RUN, agent_ms=510 * 60_000)
    assert decide.limit_reached(full, new_round=False) == "minutes"
    assert decide.limit_reached(replace(full, extra_agent_minutes=1), new_round=False) is None


def test_rodada_nova_so_depois_de_trabalho_entregue() -> None:
    building = replace(RUN, round_no=1)
    assert decide.needs_round(replace(RUN, round_no=0), [])
    assert not decide.needs_round(building, [])
    assert not decide.needs_round(building, [step(StepName.BUILD, StepStatus.INVALID)])
    assert not decide.needs_round(building, [step(StepName.ADVISE, StepStatus.DONE)])
    assert decide.needs_round(building, [step(StepName.BUILD, StepStatus.DONE)])
    assert decide.needs_round(building, [step(StepName.PUBLISH, StepStatus.DONE)])


def test_tentativas_contam_falhas_e_nao_interrupcoes() -> None:
    failed, stopped = StepStatus.INVALID, StepStatus.INTERRUPTED
    build = StepName.BUILD
    assert decide.next_attempt([], advised=False) == 1
    assert decide.next_attempt([step(build, failed)], advised=False) == 2
    assert decide.next_attempt([step(build, failed), step(build, failed, 2)], advised=False) is None
    assert decide.next_attempt([step(build, failed), step(build, failed, 2)], advised=True) == 3
    assert decide.next_attempt([step(build, stopped), step(build, failed, 2)], advised=False) == 3


ADVICE: dict[str, object] = {"schema_version": 1, "action": "retry_step", "guidance": "Repita.", "evidence": ["l. 1"]}


def test_recomendacao_aceita_proibida_mostrada_e_invalida() -> None:
    accepted = judge_advice(ADVICE, FOR_VERIFIER)
    assert (accepted.outcome, accepted.execute) == (AdviceOutcome.EXECUTED, AdvisorAction.RETRY_STEP)
    for action in ("merge", "rm -rf /", "RETRY_STEP", "retry_step "):
        refused = judge_advice(ADVICE | {"action": action}, FOR_DEVELOPER)
        assert (refused.outcome, refused.execute) == (AdviceOutcome.REFUSED_FORBIDDEN, None)
    for action in ("ask_person", "send_guidance"):
        shown = judge_advice(ADVICE | {"action": action}, FOR_VERIFIER)
        assert (shown.outcome, shown.execute) == (AdviceOutcome.SHOWN_TO_PERSON, None)


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 2}, {"action": ""}, {"action": "x" * 61}, {"action": None}, {"guidance": ""},
        {"guidance": "x" * 1501}, {"evidence": []}, {"evidence": ["x"] * 11}, {"evidence": "texto"}, {"extra": 1},
    ],
)  # fmt: skip
def test_recomendacao_fora_do_formato_nunca_executa(change: dict[str, object]) -> None:
    judged = judge_advice(ADVICE | change, FOR_DEVELOPER)
    assert (judged.outcome, judged.execute) == (AdviceOutcome.INVALID_OUTPUT, None)


def test_recomendacao_ausente_nunca_executa() -> None:
    assert judge_advice(None, FOR_DEVELOPER).outcome is AdviceOutcome.INVALID_OUTPUT


def test_toda_decisao_tem_opcoes_que_levam_a_algum_lugar() -> None:
    for kind, options in decide.OPTIONS.items():
        assert "decidir depois" not in options  # o form reserva este texto
        if kind not in (*decide.GATES, DecisionKind.ACCESS):
            assert decide.destination(kind, decide.END, RunState.BUILDING) is RunState.NOT_DELIVERED
            assert decide.END in options
    to = decide.destination
    assert to(DecisionKind.LIMIT, decide.CONTINUE, RunState.VERIFYING) is RunState.VERIFYING
    assert to(DecisionKind.CRITICAL_POINT, decide.CONTINUE, RunState.BUILDING) is RunState.BUILDING
    assert to(DecisionKind.DEPENDENCY, decide.REFUSE, RunState.PUBLISHING) is RunState.BUILDING
    assert to(DecisionKind.DEPENDENCY, decide.ALLOW, RunState.PUBLISHING) is RunState.PUBLISHING
    assert to(DecisionKind.SAME_FINDING, decide.FIX, RunState.VERIFYING) is RunState.BUILDING
    assert to(DecisionKind.SAME_FINDING, decide.CHANGE_PLAN, RunState.VERIFYING) is RunState.DRAFT


def test_tempo_do_agente_desconta_o_que_ele_nao_podia_usar() -> None:
    def segment(kind: TimeKind, start: int, end: int) -> TimeSegment:
        return TimeSegment("r-1", kind, NOW + timedelta(minutes=start), NOW + timedelta(minutes=end))

    segments = [segment(TimeKind.PAUSED, -5, 10), segment(TimeKind.AGENT, 10, 20), segment(TimeKind.ASLEEP, 20, 50)]
    assert decide.active_ms(NOW, NOW + timedelta(minutes=60), segments) == 20 * 60_000


def test_cada_instante_tem_um_tipo_so() -> None:
    assert decide.time_kind(RunState.VERIFYING, agent_working=True) is TimeKind.AGENT
    assert decide.time_kind(RunState.REVIEW_GATE, agent_working=False) is TimeKind.PERSON
    assert decide.time_kind(RunState.PUBLISHING, agent_working=False) is TimeKind.GITHUB
    assert decide.time_kind(RunState.PAUSED, agent_working=False) is TimeKind.PAUSED
    assert decide.time_kind(RunState.BUILDING, agent_working=False) is TimeKind.FACTORY
