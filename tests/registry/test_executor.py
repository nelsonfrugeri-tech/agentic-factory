from __future__ import annotations

import multiprocessing
import sqlite3
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from registry_samples import (
    AUTO,
    BASE,
    HEAD,
    OTHER,
    PR,
    SHAS,
    FakeClock,
    World,
    decision,
    ended,
    finding,
    gate_subject,
    hold_lock,
    measurement,
    outcome,
    step,
    verdict_record,
)

from factory.contracts import (
    VERIFICATION_STEPS,
    ActionKey,
    ActionKind,
    ActionStatus,
    AgentRole,
    Decision,
    DecisionKind,
    Event,
    InboxKind,
    InvalidContractError,
    Lease,
    LeaseBusyError,
    LeaseLostError,
    Run,
    RunEvent,
    RunState,
    ShaPair,
    StaleShaError,
    StepName,
    TimeKind,
    TimeSegment,
    VerdictStatus,
)
from factory.registry import open_executor_registry

KEY_SHA = "d" * 40


def _key(lease: Lease, kind: ActionKind = ActionKind.PUSH) -> ActionKey:
    return ActionKey(lease.run_id, StepName.PUBLISH, 1, KEY_SHA, kind)


# --------------------------------------------------------------------------- trava


def test_segundo_executor_nao_entra(world: World, clock: FakeClock) -> None:
    lease = world.building()
    second = open_executor_registry(world.home, clock)
    with pytest.raises(LeaseBusyError):
        second.acquire(lease.run_id)
    world.executor.release(lease)
    assert second.acquire(lease.run_id).epoch == lease.epoch + 1


def test_toda_escrita_com_epoca_antiga_falha(world: World, clock: FakeClock) -> None:
    lease = world.verifying()
    run_id, registry = lease.run_id, world.executor
    found = step(run_id)
    registry.save_step(lease, found)
    record = verdict_record(step(run_id, StepName.REVIEW), SHAS)
    old = replace(lease, epoch=lease.epoch - 1)
    segment = TimeSegment(run_id, TimeKind.AGENT, clock.now(), clock.now() + timedelta(seconds=1))
    question = decision(run_id, DecisionKind.LIMIT, "1" * 64, ("continue",))
    writes = [
        lambda: registry.transition(old, RunState.VERIFYING, RunEvent.REJECTED, RunState.BUILDING, None),
        lambda: registry.set_shas(old, SHAS, PR),
        lambda: registry.start_round(old),
        lambda: registry.raise_limits(old, 1, 1),
        lambda: registry.begin_action(old, _key(old), "x"),
        lambda: registry.finish_action(old, _key(old), ActionStatus.DONE, None, None),
        lambda: registry.save_step(old, found),
        lambda: registry.save_outcome(old, outcome(found, 1)),
        lambda: registry.save_verdict(old, record),
        lambda: registry.decide_access(old, "acc-0001", "denied_by_rule", None),  # type: ignore[arg-type]
        lambda: registry.open_decision(old, question),
        lambda: registry.auto_gate(old, DecisionKind.REVIEW_GATE, SHAS),
        lambda: registry.take_answers(old),
        lambda: registry.take_inbox(old),
        lambda: registry.add_segment(old, segment),
        lambda: registry.add_event(old, Event("e", run_id, None, "n", {}, clock.now())),
    ]
    before = _everything(world.home)
    for write in writes:
        with pytest.raises(LeaseLostError):
            write()
    assert _everything(world.home) == before


def _everything(home: Path) -> list[str]:
    with sqlite3.connect(home / "factory.db") as connection:
        return list(connection.iterdump())


def test_kill_9_solta_a_trava(world: World) -> None:
    lease = world.building()
    world.executor.release(lease)
    context = multiprocessing.get_context("spawn")
    ready = context.Event()
    process = context.Process(target=hold_lock, args=(world.home, lease.run_id, ready))
    process.start()
    try:
        assert ready.wait(20)
        with pytest.raises(LeaseBusyError):
            world.executor.acquire(lease.run_id)
    finally:
        process.kill()
        process.join(10)
    assert world.executor.acquire(lease.run_id).epoch == lease.epoch + 2


# --------------------------------------------------------------------------- estados


def test_transicao_fora_da_tabela_ou_do_estado_esperado(world: World) -> None:
    lease = world.building()
    with pytest.raises(InvalidContractError, match="fora da tabela"):
        world.executor.transition(lease, RunState.BUILDING, RunEvent.MERGED, RunState.DELIVERING, None)
    with pytest.raises(InvalidContractError, match="e não em"):
        world.executor.transition(lease, RunState.MERGING, RunEvent.MERGED, RunState.DELIVERING, None)


def test_pausa_guarda_para_onde_voltar(world: World) -> None:
    lease = world.building()
    move = world.executor.transition
    run = move(lease, RunState.BUILDING, RunEvent.PAUSE_REQUESTED, RunState.PAUSED, "person")
    assert (run.resume_state, run.state_reason) == (RunState.BUILDING, "person")
    with pytest.raises(InvalidContractError):
        move(lease, RunState.PAUSED, RunEvent.RESUME_REQUESTED, RunState.MERGING, None)
    run = move(lease, RunState.PAUSED, RunEvent.RESUME_REQUESTED, RunState.BUILDING, None)
    assert run.resume_state is None


def test_transicao_e_evento_sao_atomicos(world: World) -> None:
    lease = world.building()
    names = [event.name for event in world.executor.unexported_events(10)]
    assert names == ["plan_confirmed"]
    assert {event.data["project_id"] for event in world.executor.unexported_events(10)} == {world.run(lease).project_id}
    with pytest.raises(InvalidContractError):
        world.executor.transition(lease, RunState.BUILDING, RunEvent.MERGED, RunState.DELIVERING, None)
    assert len(world.executor.unexported_events(10)) == 1


def test_comecar_exige_plano_confirmado(world: World) -> None:
    run = world.draft()
    lease = world.executor.acquire(run.run_id)
    with pytest.raises(InvalidContractError, match="confirmação"):
        world.executor.transition(lease, RunState.DRAFT, RunEvent.PLAN_CONFIRMED, RunState.BUILDING, None)


@pytest.mark.parametrize("missing", VERIFICATION_STEPS)
@pytest.mark.parametrize("other", [None, *[d for d in Decision if d is not Decision.APPROVE]])
def test_so_tres_aprovacoes_levam_ao_gate(world: World, missing: StepName, other: Decision | None) -> None:
    lease = world.verifying()
    for kind in VERIFICATION_STEPS:
        if kind is not missing:
            world.save_verdict(lease, kind)
        elif other is not None:
            world.save_verdict(lease, kind, other)
    with pytest.raises(InvalidContractError, match="faltam vereditos"):
        world.executor.transition(lease, RunState.VERIFYING, RunEvent.ALL_APPROVED, RunState.REVIEW_GATE, None)


def _at_review_gate(world: World, **gates: str) -> Lease:
    lease = world.verifying(**gates)
    for kind in VERIFICATION_STEPS:
        world.save_verdict(lease, kind)
    world.executor.transition(lease, RunState.VERIFYING, RunEvent.ALL_APPROVED, RunState.REVIEW_GATE, None)
    return lease


def _with_reservations(world: World, lease: Lease, *kinds: StepName) -> None:
    for kind in VERIFICATION_STEPS:
        world.save_verdict(lease, kind, Decision.RESERVATIONS if kind in kinds else Decision.APPROVE)


def _reserved(world: World, lease: Lease) -> None:
    event = RunEvent.VERIFIED_WITH_RESERVATIONS
    world.executor.transition(lease, RunState.VERIFYING, event, RunState.REVIEW_GATE, None)


@pytest.mark.parametrize("missing", VERIFICATION_STEPS)
@pytest.mark.parametrize("other", [None, *(d for d in Decision if d not in (Decision.APPROVE, Decision.RESERVATIONS))])
def test_ressalva_nao_esconde_reprovacao_nem_falta(world: World, missing: StepName, other: Decision | None) -> None:
    lease = world.verifying()
    for kind in VERIFICATION_STEPS:
        if kind is not missing:
            world.save_verdict(lease, kind, Decision.RESERVATIONS)
        elif other is not None:
            world.save_verdict(lease, kind, other)
    with pytest.raises(InvalidContractError, match="faltam vereditos"):
        _reserved(world, lease)


def test_seguir_com_ressalva_exige_uma_ressalva(world: World) -> None:
    lease = world.verifying()
    _with_reservations(world, lease)
    with pytest.raises(InvalidContractError, match="faltam vereditos"):
        _reserved(world, lease)


@pytest.mark.parametrize("reserved", VERIFICATION_STEPS)
def test_ressalva_nunca_libera_o_uat_automatico(world: World, reserved: StepName) -> None:
    lease = world.verifying(**AUTO)
    _with_reservations(world, lease, reserved)
    _reserved(world, lease)
    world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, SHAS)  # só o aceite do UAT é da pessoa
    _accept(world, lease)
    with pytest.raises(InvalidContractError, match="ressalva"):
        world.executor.auto_gate(lease, DecisionKind.UAT_GATE, SHAS)
    with pytest.raises(InvalidContractError, match="sem resposta válida"):
        _deliver(world, lease)
    _answer_uat(world, lease)
    assert _deliver(world, lease).state is RunState.DELIVERED


@pytest.mark.parametrize("to", [RunState.DELIVERED, RunState.MERGING])
def test_aceite_automatico_que_ja_estava_gravado_nao_vale_com_ressalva(world: World, to: RunState) -> None:
    lease = _at_review_gate(world, **AUTO)
    world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, SHAS)
    _accept(world, lease)
    world.executor.auto_gate(lease, DecisionKind.UAT_GATE, SHAS)
    world.save_verdict(lease, StepName.TEST, Decision.RESERVATIONS, round_no=2)
    with pytest.raises(InvalidContractError, match="ressalva"):
        world.executor.transition(lease, RunState.UAT_GATE, RunEvent.GATE_ACCEPTED, to, None)


def test_aceite_do_uat_confere_os_vereditos_de_novo(world: World) -> None:
    lease = _at_review_gate(world, review_gate="auto")
    world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, SHAS)
    _accept(world, lease)
    _answer_uat(world, lease)
    with sqlite3.connect(world.home / "factory.db") as connection:
        connection.execute("UPDATE verdicts SET decision = 'reject' WHERE kind = 'security'")
    with pytest.raises(InvalidContractError, match="faltam vereditos"):
        _deliver(world, lease)


def test_conferencia_exige_shas_gravados(world: World) -> None:
    lease = world.building()
    world.executor.transition(lease, RunState.BUILDING, RunEvent.DEVELOPER_DONE, RunState.CHECKING, None)
    with pytest.raises(InvalidContractError, match="SHAs"):
        world.executor.transition(lease, RunState.CHECKING, RunEvent.CHECKED, RunState.VERIFYING, None)
    world.executor.set_shas(lease, SHAS)
    run = world.executor.transition(lease, RunState.CHECKING, RunEvent.CHECKED, RunState.VERIFYING, None)
    assert run.state is RunState.VERIFYING


def _answer_uat(world: World, lease: Lease) -> None:
    subject = gate_subject(DecisionKind.UAT_GATE)
    question = decision(lease.run_id, DecisionKind.UAT_GATE, subject, ("aceitar", "recusar"))
    world.executor.open_decision(lease, question)
    world.reply(question, "aceitar")


def _deliver(world: World, lease: Lease) -> Run:
    return world.executor.transition(lease, RunState.UAT_GATE, RunEvent.GATE_ACCEPTED, RunState.DELIVERED, None)


def _accept(world: World, lease: Lease) -> None:
    world.executor.transition(lease, RunState.REVIEW_GATE, RunEvent.GATE_ACCEPTED, RunState.UAT_GATE, None)


def test_gate_manual_nunca_e_pulado(world: World) -> None:
    lease = _at_review_gate(world, uat_gate="auto")
    with pytest.raises(InvalidContractError, match="sem resposta válida"):
        _accept(world, lease)
    with pytest.raises(InvalidContractError, match="não escolheu auto"):
        world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, SHAS)
    question = decision(
        lease.run_id, DecisionKind.REVIEW_GATE, gate_subject(DecisionKind.REVIEW_GATE), ("aceitar", "recusar")
    )
    world.executor.open_decision(lease, question)
    with pytest.raises(InvalidContractError, match="sem resposta válida"):
        _accept(world, lease)
    world.reply(question, "aceitar")
    _accept(world, lease)


def test_recusa_nao_abre_o_gate(world: World) -> None:
    lease = _at_review_gate(world)
    subject = gate_subject(DecisionKind.REVIEW_GATE)
    question = decision(lease.run_id, DecisionKind.REVIEW_GATE, subject, ("aceitar", "recusar"))
    world.executor.open_decision(lease, question)
    world.reply(question, "recusar", comment="falta um caso")
    with pytest.raises(InvalidContractError):
        _accept(world, lease)


def test_gate_automatico_vale_uma_vez_e_so_no_proprio_gate(world: World) -> None:
    lease = _at_review_gate(world, **AUTO)
    with pytest.raises(InvalidContractError):
        world.executor.auto_gate(lease, DecisionKind.UAT_GATE, SHAS)
    with pytest.raises(StaleShaError):
        world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, ShaPair(OTHER, BASE))
    world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, SHAS)
    world.executor.auto_gate(lease, DecisionKind.REVIEW_GATE, SHAS)
    _accept(world, lease)
    with pytest.raises(InvalidContractError):
        world.executor.transition(lease, RunState.UAT_GATE, RunEvent.GATE_ACCEPTED, RunState.MERGING, None)


def test_sha_novo_derruba_o_gate_aberto(world: World) -> None:
    lease = _at_review_gate(world)
    subject = gate_subject(DecisionKind.REVIEW_GATE)
    question = decision(lease.run_id, DecisionKind.REVIEW_GATE, subject, ("aceitar", "recusar"))
    world.executor.open_decision(lease, question)
    world.executor.set_shas(lease, ShaPair(OTHER, BASE), PR)
    with pytest.raises(StaleShaError):
        world.reply(question, "aceitar")


# --------------------------------------------------------------------------- vereditos


def test_veredito_so_vale_para_o_proprio_par(world: World) -> None:
    lease = world.verifying()
    saved = world.save_verdict(lease, StepName.REVIEW)
    found = world.executor.verdict(lease.run_id, StepName.REVIEW, SHAS)
    assert found is not None and found.verdict == saved.verdict
    for shas in (ShaPair(OTHER, BASE), ShaPair(HEAD, OTHER)):
        assert world.executor.verdict(lease.run_id, StepName.REVIEW, shas) is None
    assert world.executor.verdict(lease.run_id, StepName.TEST, SHAS) is None


@pytest.mark.parametrize(
    "tamper",
    [
        "verdict_json = replace(verdict_json, 'reject', 'approve')",
        "decision = 'approve'",
        "verdict_sha256 = 'x'",
        "round_no = 9",
    ],
)
def test_veredito_adulterado_some(world: World, tamper: str) -> None:
    lease = world.verifying()
    world.save_verdict(lease, StepName.REVIEW, Decision.REJECT, (finding(),))
    with sqlite3.connect(world.home / "factory.db") as connection:
        connection.execute(f"UPDATE verdicts SET {tamper}")  # noqa: S608
    assert world.executor.verdict(lease.run_id, StepName.REVIEW, SHAS) is None


def test_veredito_de_outro_sha_ou_com_hash_errado_nao_entra(world: World) -> None:
    lease = world.verifying()
    found = step(lease.run_id, StepName.REVIEW)
    world.executor.save_step(lease, found)
    with pytest.raises(StaleShaError):
        world.executor.save_verdict(lease, verdict_record(found, ShaPair(OTHER, BASE)))
    with pytest.raises(InvalidContractError, match="hash"):
        world.executor.save_verdict(lease, replace(verdict_record(found, SHAS), verdict_sha256="0" * 64))


def test_veredito_invalido_fica_gravado_e_nunca_aparece(world: World) -> None:
    lease = world.verifying()
    found = step(lease.run_id, StepName.REVIEW)
    world.executor.save_step(lease, found)
    record = replace(
        verdict_record(found, SHAS),
        status=VerdictStatus.INVALID,
        reason="texto solto",
        verdict=None,
        verdict_sha256=None,
    )
    world.executor.save_verdict(lease, record)
    world.executor.save_verdict(lease, record)
    assert world.executor.verdict(lease.run_id, StepName.REVIEW, SHAS) is None
    assert world.run(lease).rounds_used == 0


def test_rodadas_usadas_contam_shas_com_veredito_de_review_ou_teste(world: World) -> None:
    lease = world.verifying()
    world.save_verdict(lease, StepName.SECURITY)
    assert world.run(lease).rounds_used == 0
    world.save_verdict(lease, StepName.REVIEW)
    world.save_verdict(lease, StepName.TEST)
    assert world.run(lease).rounds_used == 1
    world.executor.start_round(lease)
    world.executor.set_shas(lease, ShaPair(OTHER, BASE), PR)
    world.save_verdict(lease, StepName.TEST)
    assert world.run(lease).rounds_used == 2


def test_fingerprints_so_de_bloqueio_e_de_outro_sha(world: World) -> None:
    lease = world.verifying()
    blocking, minor = finding(), finding(location="b.py", blocking=False)
    world.save_verdict(lease, StepName.REVIEW, Decision.REJECT, (blocking, minor))
    assert world.executor.fingerprints(lease.run_id, 2) == []  # mesmo SHA: só repetiu a verificação
    world.executor.set_shas(lease, ShaPair(OTHER, BASE), PR)
    assert world.executor.fingerprints(lease.run_id, 2) == [blocking.fingerprint]
    assert world.executor.fingerprints(lease.run_id, 1) == []


# --------------------------------------------------------------------------- ações


def test_acao_repetida_devolve_a_mesma_e_outro_pedido_e_erro(world: World) -> None:
    lease = world.building()
    first = world.executor.begin_action(lease, _key(lease), "r1")
    assert first.status is ActionStatus.INTENDED
    assert world.executor.begin_action(lease, _key(lease), "r1") == first
    with pytest.raises(InvalidContractError):
        world.executor.begin_action(lease, _key(lease), "r2")
    assert [record.key for record in world.executor.unfinished_actions(lease.run_id)] == [_key(lease)]
    world.executor.finish_action(lease, _key(lease), ActionStatus.DONE, "id", None)
    assert world.executor.unfinished_actions(lease.run_id) == []
    assert world.executor.begin_action(lease, _key(lease), "r1").external_id == "id"
    with pytest.raises(InvalidContractError):
        world.executor.finish_action(lease, _key(lease), ActionStatus.FAILED, None, "tarde")


def test_terminar_acao_que_ninguem_pediu_e_erro(world: World) -> None:
    lease = world.building()
    with pytest.raises(InvalidContractError):
        world.executor.finish_action(lease, _key(lease), ActionStatus.DONE, None, None)


# --------------------------------------------------------------------------- limites, respostas e caixa de entrada


def test_limite_sobe_uma_vez_por_resposta(world: World) -> None:
    lease = world.building()
    with pytest.raises(InvalidContractError):
        world.executor.raise_limits(lease, 2, 60)
    question = decision(lease.run_id, DecisionKind.LIMIT, "1" * 64, ("continue",))
    world.executor.open_decision(lease, question)
    world.executor.transition(lease, RunState.BUILDING, RunEvent.PERSON_NEEDED, RunState.WAITING_PERSON, None)
    world.reply(question, "continue")
    world.executor.raise_limits(lease, 2, 60)
    world.executor.raise_limits(lease, 2, 60)  # o executor caiu antes da transição e repetiu
    assert (world.run(lease).extra_rounds, world.run(lease).extra_agent_minutes) == (2, 60)
    world.executor.transition(lease, RunState.WAITING_PERSON, RunEvent.PERSON_ANSWERED, RunState.BUILDING, None)
    with pytest.raises(InvalidContractError):
        world.executor.raise_limits(lease, 2, 60)


def test_resposta_so_some_quando_o_efeito_e_gravado(world: World) -> None:
    run = world.draft()
    world.approve(run.run_id)
    lease = world.executor.acquire(run.run_id)
    assert len(world.executor.take_answers(lease)) == 1
    assert len(world.executor.take_answers(lease)) == 1
    world.executor.transition(lease, RunState.DRAFT, RunEvent.PLAN_CONFIRMED, RunState.BUILDING, None)
    assert world.executor.take_answers(lease) == []


def test_item_da_caixa_volta_se_o_executor_morrer(world: World, clock: FakeClock) -> None:
    lease = world.building()
    world.person.post(lease.run_id, InboxKind.PAUSE, {})
    assert len(world.executor.take_inbox(lease)) == 1
    world.executor.release(lease)
    second = open_executor_registry(world.home, clock)
    lease = second.acquire(lease.run_id)
    assert [item.kind for item in second.take_inbox(lease)] == [InboxKind.PAUSE]
    assert second.take_inbox(lease) == []


def test_decisao_nova_substitui_a_aberta_do_mesmo_tipo(world: World) -> None:
    lease = world.building()
    first = decision(lease.run_id, DecisionKind.UNFORESEEN, "1" * 64, ("retry",))
    second = decision(lease.run_id, DecisionKind.UNFORESEEN, "2" * 64, ("retry",))
    world.executor.open_decision(lease, first)
    world.executor.open_decision(lease, first)
    world.executor.open_decision(lease, second)
    assert [d.decision_id for d in world.executor.open_decisions(lease.run_id)] == [second.decision_id]


# --------------------------------------------------------------------------- medição


def test_tempo_de_agente_usa_o_medido_e_na_falta_o_relogio(world: World, clock: FakeClock) -> None:
    lease = world.building()
    start = clock.now()
    measured = ended(step(lease.run_id), clock, 100)
    unknown = ended(step(lease.run_id, attempt=2), clock, 100)
    code = ended(step(lease.run_id, StepName.PUBLISH, None), clock, 100)
    for item in (measured, unknown, code):
        world.executor.save_step(lease, item)
    isolation = measurement(measured, 5_000, "isolation_test")
    helper = measurement(measured, 9_000, "architect")
    world.executor.save_outcome(lease, outcome(measured, 60_000, (isolation, helper, helper)))
    world.executor.save_outcome(lease, outcome(unknown, None))
    pause = TimeSegment(lease.run_id, TimeKind.PAUSED, start + timedelta(seconds=10), start + timedelta(seconds=40))
    world.executor.add_segment(lease, pause)
    assert world.run(lease).agent_ms == 60_000 + 5_000 + 70_000
    assert [m.agent_ms for m in world.executor.measurements(lease.run_id)].count(None) == 1


def test_trechos_vizinhos_se_juntam_e_sobreposicao_e_erro(world: World, clock: FakeClock) -> None:
    lease = world.building()
    t = [clock.now() + timedelta(seconds=n) for n in range(4)]
    add = world.executor.add_segment
    add(lease, TimeSegment(lease.run_id, TimeKind.AGENT, t[0], t[1]))
    add(lease, TimeSegment(lease.run_id, TimeKind.AGENT, t[1], t[2]))
    add(lease, TimeSegment(lease.run_id, TimeKind.GITHUB, t[2], t[3]))
    with pytest.raises(InvalidContractError):
        add(lease, TimeSegment(lease.run_id, TimeKind.AGENT, t[1], t[3]))
    segments = world.executor.time_segments(lease.run_id)
    assert [(s.kind, s.started_at, s.ended_at) for s in segments] == [
        (TimeKind.AGENT, t[0], t[2]),
        (TimeKind.GITHUB, t[2], t[3]),
    ]


def test_resultado_volta_igual(world: World) -> None:
    lease = world.building()
    found = step(lease.run_id, role=AgentRole.DEVELOPER)
    world.executor.save_step(lease, found)
    saved = outcome(found, None)
    world.executor.save_outcome(lease, saved)
    assert world.executor.outcomes(lease.run_id, StepName.BUILD, 1, 1) == [saved]
