"""`kill -9` em processo real, em cada ação do fluxo. Depois da retomada, há um só commit, uma branch e uma entrega."""

import json
import signal
import sqlite3
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import ActionKind, ActionStatus, CrashPoint, DecisionKind, RunState
from tests.git.git_samples import commit, git, picture
from tests.orchestrator import fakes
from tests.orchestrator.fakes import World

Make = Callable[..., World]

SCENARIOS: dict[ActionKind, dict[str, object]] = {
    ActionKind.AGENT_MESSAGE: {"script": {"developer-factory": ["silent", "work"]}},
}
# Cada ação do código entre o plano aprovado e a entrega, na ordem em que acontece.
ACTIONS = [
    "orca.ensure_worktree@-build",
    "workspace.commit_frozen_spec",
    "registry.transition@developer_done",
    "workspace.merge_base_into",
    "registry.save_step@'check'",
    "registry.set_shas",
    "registry.transition@checked",
    "workspace.snapshot",
    "orca.ensure_worktree@-test-",
    "orca.ensure_worktree@-security-",
    "registry.save_verdict",
    "registry.transition@all_approved",
    "registry.auto_gate@review_gate",
    "registry.transition@uat_gate",
    "registry.auto_gate@uat_gate",
    "workspace.discard_worktree@-test-",
    "workspace.discard_worktree@-security-",
    "registry.transition@delivered",
]


def spawn(world: World, *crash: str) -> int:
    command = [sys.executable, fakes.__file__, str(world.disk.root), world.run_id, *crash]
    done = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
    assert done.returncode in (0, -signal.SIGKILL), done.stderr
    return done.returncode


def _delivered_once(world: World, work: int = 1) -> None:
    """O commit da spec, os do developer-factory e nada mais, em uma branch só."""
    run = world.run
    assert run.state is RunState.DELIVERED and run.shas is not None, run.state_reason
    assert world.branches() == [run.branch, "main"] and world.worktrees() == [world.worktree.name]
    assert git(world.repo, "rev-parse", run.branch) == run.shas.head
    made = git(world.repo, "log", "--format=%s", f"main..{run.branch}").splitlines()
    assert Counter(made) == {"docs: freeze the approved spec": 1, "mudança": work}
    assert json.loads((world.folder / "delivery.json").read_text())["shas"]["head"] == run.shas.head
    assert len(world.rows("SELECT 1 FROM events WHERE name = 'gate_accepted'")) == 2
    assert world.registry.unfinished_actions(world.run_id) == []
    assert world.disk.read()["terminals"] == {} and world.decisions() == []


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("action", ACTIONS)
def test_morrer_em_cada_acao_do_codigo_nao_repete_nada(make: Make, action: str, when: str) -> None:
    world = make()
    before = picture(world.repo)
    assert spawn(world, "at", action, when) == -signal.SIGKILL
    spawn(world, "at", action, when)
    assert picture(world.repo) == before
    _delivered_once(world)
    opened = Counter(e["title"] for e in world.disk.effects("agent_start"))
    assert set(opened.values()) == {1} and len(opened) == 4


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize(
    "action",
    [
        "registry.transition@base_changed",
        "registry.start_round",
        "workspace.merge_base_into",
        "registry.set_shas",
        "registry.transition@checked",
    ],
)
def test_morrer_ao_juntar_a_base_nova(make: Make, action: str, when: str) -> None:
    world = make(gates="manual")
    world.execute()
    moved = commit(world.repo, {"outro.py": "y"})
    assert spawn(world, "at", action, when) == -signal.SIGKILL
    assert spawn(world, "at", action, when) == 0
    run = world.run
    assert run.state is RunState.REVIEW_GATE and run.shas is not None
    assert run.shas.base == moved and git(world.worktree, "rev-parse", "HEAD") == run.shas.head
    merges = git(world.repo, "rev-list", "--merges", f"main..{run.branch}").splitlines()
    assert merges == [run.shas.head]
    assert all(len(world.started(name)) == 2 for name in ("review", "test", "security"))


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("action", ["workspace.discard_worktree@-test-", "registry.transition@cancelled"])
def test_morrer_ao_desistir_ainda_limpa_os_auxiliares(make: Make, action: str, when: str) -> None:
    """Antes da transição, o run ainda está ativo, e a conversa religa o executor."""
    world = make(gates="manual")
    world.execute()
    decision = world.person.open_cancel_decision(world.run_id)
    world.answer(decision.decision_id, decision.subject_sha256, decision.options[0])
    assert spawn(world, "at", action, when) == -signal.SIGKILL
    if world.run.state is not RunState.CANCELLED:
        assert spawn(world, "at", action, when) == 0
    assert world.run.state is RunState.CANCELLED
    assert world.branches() == [world.run.branch, "main"] and world.worktrees() == [world.worktree.name]


def test_desistir_depois_da_queda_apaga_o_worktree_que_ninguem_anotou(make: Make) -> None:
    """O Orca criou a branch do verificador, e o executor morreu antes de saber o caminho."""
    world = make()
    assert spawn(world, "at", "orca.ensure_worktree@-test-", "after") == -signal.SIGKILL
    assert len(world.branches()) == 3
    decision = world.person.open_cancel_decision(world.run_id)
    world.answer(decision.decision_id, decision.subject_sha256, decision.options[0])
    assert spawn(world) == 0
    assert world.run.state is RunState.CANCELLED
    assert world.branches() == [world.run.branch, "main"] and world.worktrees() == [world.worktree.name]


@pytest.mark.parametrize("point", list(CrashPoint))
@pytest.mark.parametrize("kind", list(ActionKind))
def test_morrer_em_qualquer_ponto_deixa_um_so_efeito(make: Make, kind: ActionKind, point: CrashPoint) -> None:
    world = make(**SCENARIOS.get(kind, {}))
    assert spawn(world, kind, point) == -signal.SIGKILL
    assert json.loads((world.disk.sim / "crashed").read_text()) == [kind, point]
    assert world.run.state is not RunState.DELIVERED
    assert spawn(world, kind, point) == 0
    _delivered_once(world)
    effects = world.disk.effects()
    opened = Counter((e["title"], e["prompt"]) for e in effects if e["kind"] == "agent_start")
    assert set(opened.values()) == {1} and len(opened) == 4  # developer, reviewer, tester e security
    assert len(world.disk.effects("agent_message")) == (1 if kind is ActionKind.AGENT_MESSAGE else 0)
    _one_record_per_action(world)


def _one_record_per_action(world: World) -> None:
    with sqlite3.connect(world.disk.home / "factory.db") as database:
        rows = database.execute("SELECT step, kind, item, status FROM actions").fetchall()
    assert rows and all(row[3] == ActionStatus.DONE for row in rows), rows


@pytest.mark.parametrize("step", ["review", "test", "security"])
@pytest.mark.parametrize("point", list(CrashPoint))
def test_abrir_qualquer_agente_sobrevive_a_queda(make: Make, step: str, point: CrashPoint) -> None:
    world = make()
    assert spawn(world, f"{ActionKind.AGENT_START}@{step}", point) == -signal.SIGKILL
    assert spawn(world) == 0
    _delivered_once(world)
    opened = Counter(e["title"] for e in world.disk.effects("agent_start"))
    assert set(opened.values()) == {1} and len(opened) == 4


@pytest.mark.parametrize("calls", [40, 53, 67, 91])
def test_morrer_em_pontos_arbitrarios_ate_terminar(make: Make, calls: int) -> None:
    """Toda vida do executor acaba depois de poucas chamadas ao registro, em um lugar diferente do fluxo."""
    world = make()
    lives = 1
    while spawn(world, "every", str(calls)) != 0:
        lives += 1
        assert lives < 60, (world.run.state, world.run.state_reason)
    assert lives > 2
    _delivered_once(world)
    opened = Counter((e["title"], e["prompt"]) for e in world.disk.effects("agent_start"))
    assert set(opened.values()) == {1} and len(opened) == 4


@pytest.mark.parametrize("fixed", [True, False])
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("write", ["open_decision", "transition@person_needed", "transition@person_answered"])
def test_queda_na_pergunta_sobre_a_branch(make: Make, write: str, when: str, fixed: bool) -> None:
    """Resolvido o problema, o run segue; sem isso, a pergunta volta. Nunca há duas abertas."""
    world = make(answers={} if write != "transition@person_answered" else {"unforeseen": [["tentar de novo", {}]]})
    git(world.repo, "branch", "factory")
    crash = ("at", f"registry.{write}", when)
    assert spawn(world, *crash) == -signal.SIGKILL
    if fixed:
        git(world.repo, "branch", "--delete", "factory")
        world.disk.change(answers={"unforeseen": [["tentar de novo", {}]]})
    assert spawn(world, *crash) == 0
    if fixed:
        _delivered_once(world)
    else:
        assert (world.run.state, world.decisions()) == (RunState.WAITING_PERSON, [DecisionKind.UNFORESEEN])
        assert world.started("build") == []


@pytest.mark.parametrize("calls", [71, 97])
def test_contadores_e_rodadas_sobrevivem_a_muitas_quedas(make: Make, calls: int) -> None:
    script = {"reviewer-factory": ["reject"], "developer-factory": ["work", "noop", "work"]}
    world = make(max_rounds=2, script=script)
    used = 0
    while spawn(world, "every", str(calls)) != 0:
        assert world.run.rounds_used >= used
        used = world.run.rounds_used
    run = world.run
    _delivered_once(world, work=2)
    assert (run.round_no, run.rounds_used, run.extra_rounds) == (2, 2, 0)
    assert len(world.disk.effects("agent_start")) == 3 + 6


def test_dois_executores_so_um_escreve(make: Make) -> None:
    world = make()
    command = [sys.executable, fakes.__file__, str(world.disk.root), world.run_id]
    both = [subprocess.Popen(command) for _ in range(2)]
    assert [process.wait(60) for process in both] == [0, 0]
    _delivered_once(world)
    assert len(world.disk.effects("agent_start")) == 4
    assert world.rows("SELECT executor_epoch FROM runs")[0][0] in (1, 2)


def test_com_a_trava_tomada_o_segundo_sai_sem_fazer_nada(make: Make) -> None:
    world = make()
    other = fakes.World(world.disk.root)
    lease = other.registry.acquire(world.run_id)
    assert world.execute().state is RunState.DRAFT
    assert world.disk.effects() == []
    other.registry.release(lease)
    assert world.execute().state is RunState.DELIVERED


def test_executor_que_perdeu_a_trava_para_sem_escrever(make: Make) -> None:
    """A época muda por baixo dele, como se outro tivesse assumido: a próxima escrita é recusada, e ele sai."""
    world = make(script={"developer-factory": ["hang"]})

    def steal() -> None:
        if world.sleeps == 3:
            world.rows("UPDATE runs SET executor_epoch = executor_epoch + 1")

    world.before_sleep = steal
    assert world.execute().state is RunState.BUILDING
    assert world.sleeps < 6 and not (world.folder / "delivery.json").exists()


def test_mortes_seguidas_em_acoes_diferentes(make: Make) -> None:
    """Uma queda por ação, no pior momento de cada uma: o efeito saiu e ainda não foi registrado."""
    world = make()
    actions = (
        "orca.ensure_worktree@-build",
        "workspace.merge_base_into",
        "orca.ensure_worktree@-test-",
        "workspace.discard_worktree",
    )
    for action in actions:
        assert spawn(world, "at", action, "after") == -signal.SIGKILL
        (world.disk.sim / "crashed").unlink()
    assert spawn(world) == 0
    _delivered_once(world)
    assert len(world.disk.effects("agent_start")) == 4


def test_agente_que_morreu_com_o_executor_retoma_a_mesma_conversa(make: Make, tmp_path: Path) -> None:
    world = make(script={"developer-factory": ["die", "work"]})
    assert spawn(world, ActionKind.AGENT_START, CrashPoint.AFTER_EFFECT) == -signal.SIGKILL
    assert spawn(world) == 0
    assert world.run.state is RunState.DELIVERED
    first, second = (e for e in world.disk.effects("agent_start") if "/build/" in e["title"])
    assert first["session"] == second["session"]
    assert (first["resume"], second["resume"]) == (False, True)
