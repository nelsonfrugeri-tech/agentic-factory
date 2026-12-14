"""AC-12: cada ação externa, morta com `kill -9` em cada ponto, em processo real. Depois da retomada, um só efeito."""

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
from tests.orchestrator import fakes
from tests.orchestrator.fakes import World

Make = Callable[..., World]

REPEATABLE = (ActionKind.DEPLOY, ActionKind.ROLLBACK)  # o contrato deixa repetir o comando; vale o que ficou instalado
SCENARIOS: dict[ActionKind, dict[str, object]] = {
    ActionKind.AGENT_MESSAGE: {"script": {"developer-factory": ["silent", "work"]}},
    ActionKind.ROLLBACK: {"bad_deliveries": 1, "answers": {"delivery_failed": [["encerrar", {}]]}},
    ActionKind.REVERT_PR: {"bad_deliveries": 1, "answers": {"delivery_failed": [["encerrar", {}]]}},
}


def spawn(world: World, *crash: str) -> int:
    command = [sys.executable, fakes.__file__, str(world.disk.root), world.run_id, *crash]
    done = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
    assert done.returncode in (0, -signal.SIGKILL), done.stderr
    return done.returncode


@pytest.mark.parametrize("point", list(CrashPoint))
@pytest.mark.parametrize("kind", list(ActionKind))
def test_morrer_em_qualquer_ponto_deixa_um_so_efeito(make: Make, kind: ActionKind, point: CrashPoint) -> None:
    world = make(**SCENARIOS.get(kind, {}))
    assert spawn(world, kind, point) == -signal.SIGKILL
    assert json.loads((world.disk.sim / "crashed").read_text()) == [kind, point]
    assert world.run.state not in (RunState.DELIVERED, RunState.NOT_DELIVERED)
    assert spawn(world, kind, point) == 0

    failed = kind in (ActionKind.ROLLBACK, ActionKind.REVERT_PR)
    assert world.run.state is (RunState.NOT_DELIVERED if failed else RunState.DELIVERED), world.run.state_reason
    effects = world.disk.effects()
    counts = Counter(item["kind"] for item in effects)
    assert counts["merge"] == 1
    assert counts["verdict_comment"] == 2 and len({e["marker"] for e in effects if e["kind"] == "verdict_comment"}) == 2
    assert counts["pr_body"] == 1
    assert Counter(e["branch"] for e in effects if e["kind"] == "pr_open") == _branches(world, failed)
    assert Counter(e["branch"] for e in effects if e["kind"] == "push") == _branches(world, failed)
    opened = Counter((e["title"], e["prompt"]) for e in effects if e["kind"] == "agent_start")
    assert set(opened.values()) == {1}
    assert len(opened) == (5 if failed else 4)  # developer, reviewer, tester, security e, na falha, deployer
    assert counts["agent_message"] == (1 if kind is ActionKind.AGENT_MESSAGE else 0)

    merge_sha = world.disk.read()["prs"][0]["merge_sha"]
    commands = [(e["name"], e["version"]) for e in effects if e["kind"] == "command"]
    expected = [("instalar", merge_sha)] + ([("desinstalar", None)] if failed else [])
    assert list(dict.fromkeys(commands)) == expected
    assert len(commands) <= len(expected) + (1 if kind in REPEATABLE else 0)
    assert world.disk.read()["installed"] == (None if failed else merge_sha)
    assert world.registry.unfinished_actions(world.run_id) == []
    assert world.disk.read()["terminals"] == {}
    _one_record_per_action(world)


def _branches(world: World, failed: bool) -> dict[str, int]:
    branch = f"factory/{world.run_id}"
    return {branch: 1} | ({f"{branch}-revert": 1} if failed else {})


def _one_record_per_action(world: World) -> None:
    with sqlite3.connect(world.disk.home / "factory.db") as database:
        rows = database.execute("SELECT step, kind, item, status FROM actions").fetchall()
    assert rows and all(row[3] == ActionStatus.DONE for row in rows), rows


@pytest.mark.parametrize("step", ["review", "test", "security", "deliver"])
@pytest.mark.parametrize("point", list(CrashPoint))
def test_abrir_qualquer_agente_sobrevive_a_queda(make: Make, step: str, point: CrashPoint) -> None:
    failed = step == "deliver"
    world = make(**SCENARIOS[ActionKind.ROLLBACK] if failed else {})
    assert spawn(world, f"{ActionKind.AGENT_START}@{step}", point) == -signal.SIGKILL
    assert spawn(world) == 0
    assert world.run.state is (RunState.NOT_DELIVERED if failed else RunState.DELIVERED)
    opened = Counter(e["title"] for e in world.disk.effects("agent_start"))
    assert set(opened.values()) == {1} and len(opened) == (5 if failed else 4)


@pytest.mark.parametrize("calls", [40, 53, 67, 91])
def test_morrer_em_pontos_arbitrarios_ate_terminar(make: Make, calls: int) -> None:
    """Toda vida do executor acaba depois de poucas chamadas ao registro, em um lugar diferente do fluxo."""
    world = make(bad_deliveries=1, answers={"delivery_failed": [["encerrar", {}]]})
    lives = 1
    while spawn(world, "every", str(calls)) != 0:
        lives += 1
        assert lives < 60, (world.run.state, world.run.state_reason)
    assert world.run.state is RunState.NOT_DELIVERED and lives > 2
    counts = Counter(item["kind"] for item in world.disk.effects())
    assert (counts["push"], counts["pr_open"], counts["pr_body"]) == (2, 2, 1)
    assert (counts["merge"], counts["verdict_comment"]) == (1, 2)
    opened = Counter((e["title"], e["prompt"]) for e in world.disk.effects("agent_start"))
    assert set(opened.values()) == {1} and len(opened) == 5


@pytest.mark.parametrize("fixed", [True, False])
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("write", ["open_decision", "person_needed", "person_answered"])
def test_queda_na_pergunta_sobre_check_de_fora(make: Make, write: str, when: str, fixed: bool) -> None:
    """Resolvida a falha, o run segue; sem isso, a pergunta volta. Nunca há duas abertas nem correção pedida."""
    done_outside = {"ci_now": "passed"} if fixed else {}
    world = make(ci_script=["external"], answers={"unforeseen": [["tentar de novo", {}, done_outside]]})
    crash = ("asking", write, when)
    assert spawn(world, *crash) == -signal.SIGKILL
    assert spawn(world, *crash) == 0
    if fixed:
        assert world.run.state is RunState.DELIVERED, world.run.state_reason
        assert world.decisions() == []
    else:
        assert (world.run.state, world.decisions()) == (RunState.WAITING_PERSON, [DecisionKind.UNFORESEEN])
        assert world.disk.effects("merge") == []
    counts = Counter(item["kind"] for item in world.disk.effects())
    assert (counts["push"], counts["pr_open"], counts["pr_body"]) == (1, 1, 1)
    assert len(world.started("build")) == 1 and world.run.round_no == 1


def test_falha_resolvida_antes_da_retomada_nao_deixa_pergunta_velha(make: Make) -> None:
    """A decisão foi gravada, e o executor morreu antes de parar o run. Na volta, o check já está verde."""
    world = make(gates="manual", ci_script=["external"])
    assert spawn(world, "asking", "open_decision", "after") == -signal.SIGKILL
    assert (world.run.state, world.decisions()) == (RunState.PUBLISHING, [DecisionKind.UNFORESEEN])
    world.disk.change(ci_now="passed")
    assert world.execute().state is RunState.REVIEW_GATE
    assert world.decisions() == [DecisionKind.REVIEW_GATE]


@pytest.mark.parametrize("calls", [71, 97])
def test_contadores_e_rodadas_sobrevivem_a_muitas_quedas(make: Make, calls: int) -> None:
    script = {"reviewer-factory": ["reject"], "developer-factory": ["work", "noop", "work"]}
    world = make(max_rounds=2, script=script)
    used = 0
    while spawn(world, "every", str(calls)) != 0:
        assert world.run.rounds_used >= used
        used = world.run.rounds_used
    run = world.run
    assert run.state is RunState.DELIVERED, run.state_reason
    assert (run.round_no, run.rounds_used, run.extra_rounds) == (2, 2, 0)
    counts = Counter(item["kind"] for item in world.disk.effects())
    assert (counts["push"], counts["pr_open"], counts["merge"], counts["verdict_comment"]) == (2, 1, 1, 4)
    assert counts["agent_start"] == 3 + 6


def test_dois_executores_so_um_escreve(make: Make) -> None:
    world = make()
    command = [sys.executable, fakes.__file__, str(world.disk.root), world.run_id]
    both = [subprocess.Popen(command) for _ in range(2)]
    assert [process.wait(60) for process in both] == [0, 0]
    assert world.run.state is RunState.DELIVERED
    counts = Counter(item["kind"] for item in world.disk.effects())
    assert (counts["agent_start"], counts["push"], counts["pr_open"], counts["merge"]) == (4, 1, 1, 1)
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
    assert world.sleeps < 6 and world.disk.effects("push") == []


def test_mortes_seguidas_em_acoes_diferentes(make: Make) -> None:
    """Uma queda por ação, no pior momento de cada uma: o efeito saiu e ainda não foi registrado."""
    world = make()
    kinds = (ActionKind.AGENT_START, ActionKind.PUSH, ActionKind.PR_OPEN, ActionKind.VERDICT_COMMENT, ActionKind.MERGE)
    for kind in kinds:
        assert spawn(world, kind, CrashPoint.AFTER_EFFECT) == -signal.SIGKILL
        (world.disk.sim / "crashed").unlink()
    assert spawn(world) == 0
    assert world.run.state is RunState.DELIVERED
    counts = Counter(item["kind"] for item in world.disk.effects())
    assert (counts["push"], counts["pr_open"], counts["verdict_comment"], counts["merge"]) == (1, 1, 2, 1)
    assert counts["agent_start"] == 4


def test_agente_que_morreu_com_o_executor_retoma_a_mesma_conversa(make: Make, tmp_path: Path) -> None:
    world = make(script={"developer-factory": ["die", "work"]})
    assert spawn(world, ActionKind.AGENT_START, CrashPoint.AFTER_EFFECT) == -signal.SIGKILL
    assert spawn(world) == 0
    assert world.run.state is RunState.DELIVERED
    first, second = (e for e in world.disk.effects("agent_start") if "/build/" in e["title"])
    assert first["session"] == second["session"]
    assert (first["resume"], second["resume"]) == (False, True)
