from __future__ import annotations

from dataclasses import replace

import pytest
from registry_samples import World, decision, step

from factory.contracts import (
    AccessKind,
    AccessStatus,
    AgentFinish,
    AgentRegistry,
    DecisionKind,
    InboxKind,
    InvalidContractError,
    Lease,
    PermanentError,
    StepStatus,
)


def _agent(world: World) -> tuple[Lease, AgentRegistry]:
    lease = world.building()
    found = step(lease.run_id)
    world.executor.save_step(lease, found)
    return lease, world.agent(found.step_id)


def test_a_interface_nao_tem_como_aprovar(world: World) -> None:
    _, agent = _agent(world)
    public = {name for name in dir(agent) if not name.startswith("_")}
    assert public == {"step_id", "request_access", "access_status", "finish"}


def test_etapa_desconhecida_nao_abre(world: World) -> None:
    with pytest.raises(PermanentError):
        world.agent("r-x/build/1/1/main")


def test_pedido_nasce_pendente_e_repetir_devolve_o_mesmo(world: World) -> None:
    _, agent = _agent(world)
    first = agent.request_access(AccessKind.REGISTRY, "registry.example.org", "preciso", False)
    assert first.status is AccessStatus.PENDING_PERSON
    assert agent.request_access(AccessKind.REGISTRY, "registry.example.org", "de novo", False) == first


def test_pedido_de_outra_etapa_fica_invisivel(world: World) -> None:
    lease, agent = _agent(world)
    request = agent.request_access(AccessKind.OTHER, "x", "y", False)
    other = replace(step(lease.run_id, attempt=2))
    world.executor.save_step(lease, other)
    assert world.agent(other.step_id).access_status(request.request_id) is None


def test_so_o_primeiro_fim_do_turno_vale(world: World) -> None:
    lease, agent = _agent(world)
    agent.finish(AgentFinish.DONE, "pronto", ())
    agent.finish(AgentFinish.CRITICAL_POINT, "mudei de ideia", ())
    items = world.executor.take_inbox(lease)
    assert [(item.kind, item.payload["outcome"]) for item in items] == [(InboxKind.AGENT_FINISH, "done")]


def test_etapa_encerrada_nao_grava(world: World) -> None:
    lease, agent = _agent(world)
    world.executor.save_step(lease, step(lease.run_id, status=StepStatus.DONE))
    with pytest.raises(InvalidContractError):
        agent.finish(AgentFinish.DONE, "tarde", ())


def test_cada_pedido_de_acesso_tem_a_sua_resposta(world: World) -> None:
    lease, agent = _agent(world)
    questions = []
    for number, target in enumerate(("a", "b"), 1):
        request = agent.request_access(AccessKind.OTHER, target, "r", False)
        question = decision(lease.run_id, DecisionKind.ACCESS, str(number) * 64, ("liberar", "negar"))
        world.executor.open_decision(lease, question)
        questions.append((request, question))
    assert len(world.executor.open_decisions(lease.run_id)) == 2
    (first, answered), _ = questions
    world.reply(answered, "liberar")
    world.executor.decide_access(lease, first.request_id, AccessStatus.GRANTED_BY_PERSON, answered.decision_id)
    assert world.executor.take_answers(lease) == []
    assert [item.status for item in world.executor.access_requests(lease.run_id)] == [
        AccessStatus.GRANTED_BY_PERSON,
        AccessStatus.PENDING_PERSON,
    ]
    assert agent.access_status(first.request_id) == world.executor.access_requests(lease.run_id)[0]
