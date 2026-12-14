"""O executor com git e espelho de verdade. Só o servidor do GitHub, o Orca e os agentes são falsos."""

import signal
from collections import Counter
from pathlib import Path

import pytest

from factory.contracts import ActionKind, CrashPoint, RunState
from tests.github.github_samples import GREEN, git
from tests.orchestrator.real_git import create_real
from tests.orchestrator.test_kill import SCENARIOS, spawn


def test_ciclo_completo_com_git_real(tmp_path: Path) -> None:
    world = create_real(tmp_path / "mundo", script={"reviewer-factory": ["reject"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED, run.state_reason
    assert run.rounds_used == 2 and run.shas is not None
    counts = Counter(item["kind"] for item in world.hub.effects())
    assert counts == {"pr_open": 1, "pr_body": 2, "comment": 4, "merge": 1}
    assert git(world.hub.remote, "show", "main:app.py").startswith("versão")
    assert git(world.hub.remote, "show", "main:specs/003-listar-itens/spec.md")


def test_arquivo_gerado_e_solto_nao_impede_a_entrega(tmp_path: Path) -> None:
    """Vale o lockfile do commit. O que o git não rastreia não vai no push e não é motivo de recusa."""
    world = create_real(tmp_path / "mundo", script={"developer-factory": ["generated"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED, run.state_reason
    assert run.round_no == 1 and len(world.started("build")) == 1
    assert [path.read_text() for path in world.lock_seen()] == ["trava nova\n"]
    names = git(world.hub.remote, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert "uv.lock" in names and ".coverage" not in names


def test_mudanca_rastreada_sem_commit_volta_com_o_nome(tmp_path: Path) -> None:
    world = create_real(tmp_path / "mundo", script={"developer-factory": ["loose-lock", "commit-lock"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED, run.state_reason
    _, second = world.started("build")
    assert "sem commit em: uv.lock" in second["prompt"]
    assert git(world.hub.remote, "show", "main:uv.lock") == "mudou e ficou sem commit"


@pytest.mark.parametrize("kind", [ActionKind.PUSH, ActionKind.PR_OPEN, ActionKind.PR_BODY, ActionKind.VERDICT_COMMENT])
@pytest.mark.parametrize("point", [CrashPoint.AFTER_INTENT, CrashPoint.AFTER_EFFECT])
def test_queda_no_github_com_git_real(tmp_path: Path, kind: ActionKind, point: CrashPoint) -> None:
    world = create_real(tmp_path / "mundo")
    assert spawn(world, kind, point) == -signal.SIGKILL
    assert spawn(world) == 0
    assert world.run.state is RunState.DELIVERED
    counts = Counter(item["kind"] for item in world.hub.effects())
    assert counts == {"pr_open": 1, "pr_body": 1, "comment": 2, "merge": 1}


def test_merge_e_reversao_com_git_real_depois_de_quedas(tmp_path: Path) -> None:
    world = create_real(tmp_path / "mundo", **SCENARIOS[ActionKind.REVERT_PR])
    for kind in (ActionKind.MERGE, ActionKind.REVERT_PR):
        assert spawn(world, kind, CrashPoint.AFTER_EFFECT) == -signal.SIGKILL
        (world.disk.sim / "crashed").unlink()
    assert spawn(world) == 0
    assert world.run.state is RunState.NOT_DELIVERED
    assert len(world.hub.state()["prs"]) == 2
    branch = f"{world.run.branch}-revert"
    assert git(world.hub.remote, "show", f"{branch}:app.py") == "um"
    assert git(world.hub.remote, "show", "main:app.py").startswith("versão")
    assert int(git(world.hub.remote, "rev-list", "--count", f"main..{branch}")) == 1


def test_so_a_outra_ferramenta_respondeu_e_o_run_espera_o_check_da_factory(tmp_path: Path) -> None:
    """Com o `GhCli` de verdade: a ferramenta de fora conclui antes de o workflow aparecer."""
    world = create_real(tmp_path / "mundo")
    outside = {"id": 5, "name": "GitGuardian Security Checks", "status": "completed", "app": {"slug": "gitguardian"}}
    link = "https://github.com/dono/projeto/runs/5"
    good = {**outside, "conclusion": "success", "html_url": link}
    world.hub.change(checks={"*": [good]})
    states: list[RunState] = []

    def workflow_starts() -> None:
        if world.run.state is RunState.PUBLISHING:
            states.append(world.run.state)
            if len(states) == 20:
                assert world.disk.effects("agent_start")[-1]["title"].split("/")[2] == "build"
                world.hub.change(checks={"*": [{**good, "conclusion": "failure"}, *GREEN]})

    world.before_sleep = workflow_starts
    assert world.execute().state is RunState.WAITING_PERSON
    assert len(states) >= 20
    (question,) = world.person.open_decisions(world.run_id)
    assert "GitGuardian Security Checks" in question.context and link in question.context
    world.hub.change(checks={"*": [good, *GREEN]})
    world.decide("tentar de novo")
    assert world.execute().state is RunState.DELIVERED
