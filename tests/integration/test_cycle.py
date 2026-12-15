"""O ciclo inteiro com os módulos reais: do sim no form até a entrega, com os três vereditos conferidos."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from factory_agents import GOOD_APP, OPEN_APP, approval
from factory_world import World

from factory.contracts import DecisionKind, RunState, StepName
from tests.git.git_samples import git, picture

LEFTOVERS = ("lista.egg-info/PKG-INFO", "src/__pycache__/lista.cpython-314.pyc", ".coverage", "coverage.json")


def test_run_goes_from_the_plan_form_to_a_branch_the_person_can_merge(world: World) -> None:
    """Sem `gh`, sem remoto e sem rede (a fixture prova), com a pessoa no meio do trabalho dela."""
    assert git(world.repo, "remote") == ""
    world.confirm()
    assert world.work().state is RunState.REVIEW_GATE
    assert world.verdicts() == {kind: [("approve", None)] for kind in ("review", "test", "security")}
    assert world.call("run_status")["data"]["delivery"] is None
    world.decide("aceitar")
    run = world.work()
    assert run.state is RunState.UAT_GATE
    (gate,) = world.person.open_decisions(run.run_id)
    assert str(world.orca.folder / f"{run.run_id}-build") in gate.context and "`python3 bin/lista ver`" in gate.context
    assert "- CMD-test-1: passed, saiu com 0" in gate.context
    world.decide("aceitar")
    run = world.work()
    assert run.state is RunState.DELIVERED and run.shas is not None
    assert list(world.orca.find_terminals("factory/")) == []
    assert world.branches() == [run.branch, "main"]
    assert [path.name for path in world.orca.folder.iterdir()] == [f"{run.run_id}-build"]
    assert picture(world.repo) == world.before  # a pasta, o índice, HEAD, o stash, a main e os hooks, byte a byte

    delivery = world.call("run_status")["data"]["delivery"]
    assert (delivery["branch"], delivery["commit"]) == (run.branch, run.shas.head)
    for expected in (f"`git merge {run.branch}`", f"recusa `git switch {run.branch}`"):
        assert expected in delivery["message"]
    assert "não tem prova" not in delivery["message"]  # o tester-factory provou o comando confirmado (B-19)


def test_the_delivery_message_tells_the_truth(world: World) -> None:
    """Cada afirmação dela, feita no repositório: o `git switch` recusado, o rascunho que atrapalha e o `git merge`."""
    world.confirm(review_gate="auto", uat_gate="auto")
    run = world.work()
    git(world.repo, "stash", "push", "--quiet")  # a pessoa guarda o que estava fazendo
    assert "already used by worktree" in refused(world.repo, "switch", run.branch)
    assert f"specs/{run.feature}/spec.md" in refused(world.repo, "merge", run.branch)
    (world.repo / "specs" / run.feature).rename(world.repo.parent / "rascunho")
    git(world.repo, "merge", "--quiet", run.branch)
    assert (world.repo / "bin" / "lista").read_text(encoding="utf-8") == GOOD_APP
    git(world.repo, "worktree", "remove", "--force", str(world.orca.folder / f"{run.run_id}-build"))
    git(world.repo, "switch", "--quiet", run.branch)


@pytest.mark.parametrize("answered", [False, True], ids=["antes do sim", "depois do sim"])
def test_base_that_moves_at_the_uat_undoes_the_approval(world: World, answered: bool) -> None:
    """B-24: a pessoa aceitou um commit que já não é o que ela vai juntar."""
    world.confirm(review_gate="auto")
    old = world.work().shas
    if answered:
        world.decide("aceitar")
    moved = world.move_base()
    run = world.work()
    assert run.state is RunState.UAT_GATE
    assert run.shas is not None and old is not None
    assert run.shas.base == moved and run.shas.head != old.head
    assert world.verdicts() == {kind: [("approve", None)] * 2 for kind in ("review", "test", "security")}
    assert len([step for step in world.claude.opened if "/build/" in step]) == 1
    world.decide("aceitar")
    assert world.work().state is RunState.DELIVERED
    assert git(world.repo, "merge-base", "main", run.branch) == moved
    assert picture(world.repo) == world.before


def test_giving_up_keeps_the_branch(world: World) -> None:
    world.confirm()
    world.work()
    body = world.call("control_run", {"action": "cancel"}, encerrar=True)
    assert body["ok"], body
    run = world.work()
    assert run.state is RunState.CANCELLED and run.branch in (run.state_reason or "")
    assert world.branches() == [run.branch, "main"] and "branch" in world.forms[-1]
    assert git(world.repo, "show", f"{run.branch}:bin/lista") == GOOD_APP.strip()
    assert picture(world.repo) == world.before


def test_leftovers_of_install_and_tests_keep_the_tester_verdict_valid(world: World) -> None:
    """O projeto deste mundo não tem `.gitignore`: sem a regra do verificador, o veredito seria inválido."""
    world.cast.leftovers = LEFTOVERS
    world.confirm()
    assert world.work().state is RunState.REVIEW_GATE
    worktree = world.worktree_of(StepName.TEST)
    assert set(LEFTOVERS) <= set(_untracked(worktree))
    assert world.verdicts()["test"] == [("approve", None)]


def test_tester_that_changes_the_product_has_no_valid_verdict(world: World) -> None:
    """O outro lado da regra: arquivo novo que não é sobra conhecida continua invalidando."""
    world.cast.leftovers = ("bin/atalho",)
    world.confirm()
    assert world.work().state is RunState.WAITING_PERSON
    assert {decision for decision, _ in world.verdicts()["test"]} == {"invalid"}


def test_rejection_goes_back_to_the_developer_and_the_fix_is_verified_again(world: World) -> None:
    world.cast.apps = [OPEN_APP, GOOD_APP]
    heads: list[str] = []

    def review(sha: str) -> dict[str, Any]:
        heads.append(sha)
        return _rejection(sha) if len(heads) == 1 else approval(sha)

    world.cast.review = review
    world.confirm()
    run = world.work()

    assert run.state is RunState.REVIEW_GATE
    assert (run.round_no, run.rounds_used) == (2, 2)
    assert world.verdicts() == {
        "review": [("reject", None), ("approve", None)],
        "test": [("approve", None), ("approve", None)],
        "security": [("reject", None), ("approve", None)],
    }
    assert run.shas is not None
    assert len(set(heads)) == 2
    assert heads[-1] == run.shas.head
    (fix,) = [text for step, text in world.claude.prompts.items() if "/build/2/" in step]
    assert "Aceita caminho com .." in fix  # o achado do reviewer-factory


def test_developer_is_told_which_security_test_failed(world: World) -> None:
    """Só a segurança reprova. Sem o nome do teste, o developer-factory não tem o que corrigir."""
    world.cast.apps = [OPEN_APP, GOOD_APP]
    world.confirm()
    world.work()
    (fix,) = [text for step, text in world.claude.prompts.items() if "/build/2/" in step]
    assert "S-02" in fix


def test_leftovers_of_install_and_tests_keep_the_security_verdict_valid(world: World) -> None:
    """O agente de segurança também instala e roda o projeto, em um worktree próprio."""
    world.cast.security_leftovers = LEFTOVERS
    world.confirm()
    world.work()
    assert world.verdicts()["security"] == [("approve", None)]


def test_invalid_verdict_never_approves(world: World) -> None:
    """O reviewer-factory diz que aprova e, na mesma resposta, aponta falha grave. Nem com os gates em auto passa."""
    world.cast.review = lambda sha: _rejection(sha) | {"decision": "approve"}
    world.confirm(review_gate="auto", uat_gate="auto")
    run = world.work()

    assert run.state is RunState.WAITING_PERSON
    reviews = world.verdicts()["review"]
    assert len(reviews) == 3  # duas tentativas e mais uma, que o advisor-factory pediu
    assert {decision for decision, _ in reviews} == {"invalid"}
    assert all(reason and "contradiz" in reason for _, reason in reviews)
    assert [item.kind for item in world.person.open_decisions(run.run_id)] == [DecisionKind.UNFORESEEN]

    world.decide("tentar de novo")  # a resposta da pessoa pede outra verificação, e não vale como aprovação
    assert world.work().state is RunState.WAITING_PERSON
    assert {decision for decision, _ in world.verdicts()["review"]} == {"invalid"}


def test_manual_gate_waits_for_the_person(world: World) -> None:
    world.confirm(review_gate="manual", uat_gate="auto")
    before = world.work()
    assert before.state is RunState.REVIEW_GATE
    opened = list(world.claude.opened)

    started = world.clock.now()
    after = world.work(patience=300)
    assert (world.clock.now() - started).total_seconds() == 1500
    assert after.state is RunState.REVIEW_GATE
    assert world.claude.opened == opened
    assert after.agent_ms == before.agent_ms  # a espera pela pessoa não gasta o limite
    (gate,) = world.person.open_decisions(after.run_id)
    assert gate.kind is DecisionKind.REVIEW_GATE

    world.decide("aceitar")  # e o segundo gate, em auto, não pergunta
    assert world.work().state is RunState.DELIVERED


def test_refused_gate_returns_the_comment_to_the_developer(world: World) -> None:
    world.cast.apps = [GOOD_APP, GOOD_APP + "# revisto\n"]
    world.confirm(uat_gate="auto")
    refused = world.work().shas
    world.decide("recusar", comment="troque a mensagem de recusa")
    run = world.work()
    assert run.state is RunState.REVIEW_GATE
    assert run.round_no == 2
    assert refused is not None
    assert run.shas is not None
    assert run.shas.head != refused.head  # o commit recusado não pode voltar ao gate como se fosse o novo
    (fix,) = [text for step, text in world.claude.prompts.items() if "/build/2/" in step]
    assert "troque a mensagem de recusa" in fix


def _rejection(sha: str) -> dict[str, Any]:
    finding = {
        "file": "bin/lista",
        "line": 1,
        "severity": "blocking",
        "criterion": "AC-02",
        "title": "Aceita caminho com ..",
        "body": "Um nome com .. lê fora da pasta de dados.",
    }
    return approval(sha) | {"decision": "reject", "summary": "Há uma falha grave.", "findings": [finding]}


def refused(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    assert done.returncode != 0
    return done.stderr


def _untracked(worktree: Path) -> list[str]:
    argv = ["git", "-C", str(worktree), "ls-files", "--others"]
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout.splitlines()
