"""O ciclo inteiro com os módulos reais: do sim no form até a entrega, com os três vereditos conferidos."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from factory_agents import BAD_SMOKE_APP, GOOD_APP, OPEN_APP, approval
from factory_world import World
from github_samples import git

from factory.contracts import DecisionKind, RunState, StepName

LEFTOVERS = ("lista.egg-info/PKG-INFO", "src/__pycache__/lista.cpython-314.pyc", ".coverage", "coverage.json")


def test_run_goes_from_the_plan_form_to_the_delivery(world: World) -> None:
    world.confirm()
    assert world.work().state is RunState.REVIEW_GATE
    assert world.verdicts() == {kind: [("approve", None)] for kind in ("review", "test", "security")}
    world.decide("aceitar")
    assert world.work().state is RunState.UAT_GATE
    assert world.hub.effects("merge") == []
    world.decide("aceitar")
    assert world.work().state is RunState.DELIVERED

    (merge,) = world.hub.effects("merge")
    assert json.loads((world.home / "deliveries" / "dono__projeto.json").read_text())["sha"] == merge["merge_sha"]
    assert (Path.home() / ".local" / "bin" / "lista").read_text(encoding="utf-8") == GOOD_APP
    assert len(world.hub.effects("pr_open")) == 1
    comments = [item["body"] for item in world.hub.effects("comment")]
    assert len(comments) == 2
    assert all("APROVADO" in body for body in comments)
    assert not any("kind=security" in body for body in comments)
    assert list(world.orca.find_terminals("factory/")) == []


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

    def review(pr: int, sha: str) -> dict[str, Any]:
        heads.append(sha)
        return _rejection(pr, sha) if len(heads) == 1 else approval(pr, sha)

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
    assert len(world.hub.effects("pr_open")) == 1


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
    world.cast.review = lambda pr, sha: _rejection(pr, sha) | {"decision": "approve"}
    world.confirm(review_gate="auto", uat_gate="auto")
    run = world.work()

    assert run.state is RunState.WAITING_PERSON
    reviews = world.verdicts()["review"]
    assert len(reviews) == 3  # duas tentativas e mais uma, que o advisor-factory pediu
    assert {decision for decision, _ in reviews} == {"invalid"}
    assert all(reason and "contradiz" in reason for _, reason in reviews)
    assert [item.kind for item in world.person.open_decisions(run.run_id)] == [DecisionKind.UNFORESEEN]
    assert world.hub.effects("merge") == []

    world.decide("tentar de novo")  # a resposta da pessoa pede outra verificação, e não vale como aprovação
    assert world.work().state is RunState.WAITING_PERSON
    assert {decision for decision, _ in world.verdicts()["review"]} == {"invalid"}
    assert world.hub.effects("merge") == []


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
    assert world.hub.effects("merge") == []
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
    assert world.hub.effects("merge") == []


def test_failed_delivery_restores_the_last_good_version_and_asks_the_person(world: World) -> None:
    """Todos aprovam, e só o teste de fumaça, depois do merge, percebe que o programa novo não serve."""
    world.cast.apps = [GOOD_APP, BAD_SMOKE_APP]
    world.confirm(review_gate="auto", uat_gate="auto")
    assert world.work().state is RunState.DELIVERED
    good = world.hub.effects("merge")[0]["merge_sha"]

    world.next_run()
    world.confirm(review_gate="auto", uat_gate="auto")
    run = world.work()
    assert run.state is RunState.WAITING_PERSON
    (question,) = world.person.open_decisions(run.run_id)
    assert question.kind is DecisionKind.DELIVERY_FAILED
    assert "teste de fumaça saiu com código 3" in question.context
    assert f"voltou a versão {good[:12]}" in question.context
    assert "explicação do deployer" in question.context

    assert (Path.home() / ".local" / "bin" / "lista").read_text(encoding="utf-8") == GOOD_APP
    assert json.loads((world.home / "deliveries" / "dono__projeto.json").read_text())["sha"] == good
    _, merged, revert = world.hub.state()["prs"]
    assert merged["merged_at"] is not None
    assert (revert["state"], revert["merged_at"]) == ("open", None)
    assert git(world.hub.remote, "show", f"{revert['head']['ref']}:bin/lista") == GOOD_APP.strip()
    assert git(world.hub.remote, "show", "main:bin/lista") == BAD_SMOKE_APP.strip()  # só a pessoa desfaz no GitHub

    world.decide("encerrar")
    assert world.work().state is RunState.NOT_DELIVERED
    assert len(world.hub.effects("merge")) == 2


def _rejection(pr: int, sha: str) -> dict[str, Any]:
    finding = {
        "file": "bin/lista",
        "line": 1,
        "severity": "blocking",
        "criterion": "AC-02",
        "title": "Aceita caminho com ..",
        "body": "Um nome com .. lê fora da pasta de dados.",
    }
    return approval(pr, sha) | {"decision": "reject", "summary": "Há uma falha grave.", "findings": [finding]}


def _untracked(worktree: Path) -> list[str]:
    argv = ["git", "-C", str(worktree), "ls-files", "--others"]
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout.splitlines()
