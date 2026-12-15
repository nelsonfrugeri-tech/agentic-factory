from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from registry_samples import AUTO, ROOT, World, plan

from factory.contracts import (
    GateMode,
    Gates,
    InboxKind,
    InvalidContractError,
    Limits,
    RunEvent,
    RunState,
    StaleShaError,
)


def test_rascunho_nasce_sem_plano_e_com_zeros(world: World) -> None:
    run = world.draft()
    assert (run.state, run.plan, run.shas) == (RunState.DRAFT, None, None)
    assert (run.round_no, run.rounds_used, run.agent_ms) == (0, 0, 0)
    assert run.branch == f"factory/{run.run_id}"
    assert world.person.active_run() is None


@pytest.mark.parametrize(
    ("feature", "goal", "base"), [("../x", "g", "main"), ("003-a", " ", "main"), ("003-a", "g", "")]
)
def test_rascunho_fora_do_formato_e_recusado(world: World, feature: str, goal: str, base: str) -> None:
    project = world.person.save_project(Path("/repo"), ROOT)
    with pytest.raises(InvalidContractError):
        world.person.create_draft(project.project_id, project.path, feature, goal, base)


def test_gates_escolhidos_no_form_entram_no_plano(world: World) -> None:
    run = world.draft()
    world.approve(run.run_id, uat_gate="auto")
    saved = world.person.get_run(run.run_id)
    assert saved is not None and saved.plan is not None
    assert saved.plan.gates == Gates(GateMode.MANUAL, GateMode.AUTO)
    assert saved.state is RunState.DRAFT  # só o executor muda o estado


def test_gate_com_valor_invalido_nao_grava_nada(world: World) -> None:
    run = world.draft()
    with pytest.raises(InvalidContractError):
        world.approve(run.run_id, uat_gate="talvez")
    saved = world.person.get_run(run.run_id)
    assert saved is not None and saved.plan is None
    assert len(world.person.open_decisions(run.run_id)) == 1


def test_plano_que_mudou_invalida_o_form_antigo(world: World) -> None:
    run = world.draft()
    old = world.person.open_plan_decision(run.run_id, plan())
    new = world.person.open_plan_decision(run.run_id, replace(plan(), limits=Limits(max_rounds=9)))
    with pytest.raises(StaleShaError):
        world.reply(old, "aprovar")
    world.reply(new, "aprovar")
    saved = world.person.get_run(run.run_id)
    assert saved is not None and saved.plan is not None and saved.plan.limits.max_rounds == 9


def test_subject_trocado_nao_grava(world: World) -> None:
    decision = world.person.open_plan_decision(world.draft().run_id, plan())
    with pytest.raises(StaleShaError):
        world.reply(replace(decision, subject_sha256="f" * 64), "aprovar")


def test_repetir_a_mesma_resposta_e_inocuo_e_trocar_e_erro(world: World) -> None:
    run = world.draft()
    decision = world.person.open_plan_decision(run.run_id, plan())
    world.reply(decision, "aprovar", **AUTO)
    world.reply(decision, "aprovar", **AUTO)
    with pytest.raises(InvalidContractError):
        world.reply(decision, "aprovar", uat_gate="manual")


def test_opcao_fora_da_lista_e_recusada(world: World) -> None:
    decision = world.person.open_plan_decision(world.draft().run_id, plan())
    with pytest.raises(InvalidContractError):
        world.reply(decision, "sim")


def test_so_um_run_ativo(world: World) -> None:
    second = world.draft("004-outra")
    decision = world.person.open_plan_decision(second.run_id, plan())
    world.building()
    with pytest.raises(InvalidContractError, match="já existe um run ativo"):
        world.draft("005-mais-uma")
    with pytest.raises(InvalidContractError, match="já existe um run ativo"):
        world.reply(decision, "aprovar")


def test_plano_aprovado_nao_e_reescrito(world: World) -> None:
    run = world.draft()
    world.approve(run.run_id)
    with pytest.raises(InvalidContractError):
        world.person.open_plan_decision(run.run_id, replace(plan(), limits=Limits(max_rounds=9)))


def test_a_pessoa_nao_encerra_etapa_de_agente(world: World) -> None:
    with pytest.raises(InvalidContractError):
        world.person.post(world.draft().run_id, InboxKind.AGENT_FINISH, {})


def test_cancelar_rascunho_exige_resposta(world: World) -> None:
    run = world.draft()
    decision = world.person.open_cancel_decision(run.run_id)
    assert world.person.open_cancel_decision(run.run_id) == decision
    world.reply(decision, "encerrar")
    lease = world.executor.acquire(run.run_id)
    assert [answer.option for answer in world.executor.take_answers(lease)] == ["encerrar"]
    world.executor.transition(lease, RunState.DRAFT, RunEvent.CANCEL_CONFIRMED, RunState.CANCELLED, None)
    assert world.executor.take_answers(lease) == []


def test_o_objetivo_do_rascunho_pode_mudar_e_so_nele(world: World) -> None:
    run = world.draft()
    world.clock.time += timedelta(minutes=5)
    changed = world.person.set_goal(run.run_id, "  listar os runs por projeto ")
    assert (changed.goal, changed.updated_at) == ("listar os runs por projeto", world.clock.time)
    assert world.person.get_run(run.run_id) == changed
    for goal in ("", "   ", "duas\nlinhas"):
        with pytest.raises(InvalidContractError):
            world.person.set_goal(run.run_id, goal)
    world.approve(run.run_id)
    with pytest.raises(InvalidContractError):
        world.person.set_goal(run.run_id, "outro")
    assert world.person.get_run(run.run_id).goal == "listar os runs por projeto"


def test_o_rascunho_do_projeto_e_o_mais_novo(world: World) -> None:
    first = world.draft("003-a")
    assert world.person.draft_of(first.project_id) == first
    world.clock.time += timedelta(minutes=1)
    second = world.draft("004-b")
    assert world.person.draft_of(first.project_id) == second
    assert world.person.draft_of("p-outro") is None
    world.approve(second.run_id)  # aprovado e ainda não começou: continua o rascunho do projeto, agora com plano
    found = world.person.draft_of(first.project_id)
    assert found is not None and found.run_id == second.run_id and found.plan is not None
