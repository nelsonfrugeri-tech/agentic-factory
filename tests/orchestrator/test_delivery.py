"""Da conferência à entrega: a branch fica pronta no repositório da pessoa, e nada mais dela muda. Git de verdade."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest

from factory.contracts import PROTECTED_PATHS, DecisionKind, RunState, ShaPair
from tests.git.git_samples import commit, git, picture
from tests.orchestrator.fakes import FEATURE, SECRET, World

Make = Callable[..., World]


def delivery(world: World) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((world.folder / "delivery.json").read_text())
    return found


def tip(world: World, branch: str | None = None) -> str:
    return git(world.repo, "rev-parse", f"refs/heads/{branch or world.run.branch}")


def uat(world: World) -> World:
    """Até o gate do UAT, com os dois gates manuais."""
    world.execute()
    world.decide("aceitar")
    assert world.execute().state is RunState.UAT_GATE
    return world


def question(world: World) -> str:
    assert world.run.state is RunState.WAITING_PERSON
    (found,) = [item for item in world.person.open_decisions(world.run_id) if item.kind is DecisionKind.UNFORESEEN]
    return found.context


# --------------------------------------------------------------------------- a entrega


def test_o_run_termina_em_uma_branch_que_a_pessoa_pode_juntar(make: Make) -> None:
    world = make()
    before = picture(world.repo)
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.shas is not None, run.state_reason
    assert picture(world.repo) == before
    assert world.branches() == [run.branch, "main"] and world.worktrees() == [world.worktree.name]
    assert run.shas == ShaPair(tip(world), tip(world, "main"))
    found = delivery(world)
    assert (found["branch"], found["shas"]["head"]) == (run.branch, run.shas.head)
    assert found["worktree"] == str(world.worktree)

    (world.repo / "specs" / FEATURE).rename(world.disk.root / "copia")  # a conversa a deixou solta
    git(world.repo, "merge", "--quiet", run.branch)
    assert (world.repo / "app.py").read_text().startswith("versão")


def test_a_entrega_diz_o_que_nao_foi_verificado(make: Make) -> None:
    world = make(gates="manual", script={"tester-factory": ["reservations"]})
    uat(world)
    missing = "\n".join(delivery(world)["not_verified"])
    assert "tester-factory: o teste que abre porta local" in missing
    assert "`uv run pytest`" in missing and "`uv run ruff check`" in missing  # ninguém prova isto até o commit 4.3


def test_o_aceite_mostra_onde_testar_antes_de_decidir(make: Make) -> None:
    world = uat(make(gates="manual"))
    (gate,) = world.person.open_decisions(world.run_id)
    for expected in (world.run.branch, str(world.worktree), "`lista ver`", "Não foi verificado", "`uv run pytest`"):
        assert expected in gate.context
    assert not re.search(r"`factory[ `]", gate.context)  # nenhum comando da factory
    assert (world.folder / "delivery.json").is_file()


@pytest.mark.parametrize("kind", ["tester-factory", "security-factory"])
def test_ressalva_obriga_o_aceite_da_pessoa_mesmo_em_auto(make: Make, kind: str) -> None:
    world = make(script={kind: ["reservations"]})
    assert world.execute().state is RunState.UAT_GATE
    (gate,) = world.person.open_decisions(world.run_id)
    assert gate.kind is DecisionKind.UAT_GATE and "automático" in gate.context
    world.decide("aceitar")
    assert world.execute().state is RunState.DELIVERED


def test_ressalva_vale_entre_rodadas_do_mesmo_commit(make: Make) -> None:
    """Como a aprovação: refazer o security-factory não abre o tester-factory de novo."""
    script = {
        "tester-factory": ["reservations"],
        "security-factory": ["inconclusive"],
        "advisor-factory": ["retry_step"],
    }
    world = make(gates="manual", script=script)
    assert world.execute().state is RunState.REVIEW_GATE
    assert (len(world.started("test")), len(world.started("security")), world.run.round_no) == (1, 2, 2)


def test_os_worktrees_dos_verificadores_saem_so_no_fim(make: Make) -> None:
    world = uat(make(gates="manual"))
    assert len(world.worktrees()) == 3 and len(world.branches()) == 4
    world.decide("aceitar")
    assert world.execute().state is RunState.DELIVERED
    assert world.worktrees() == [world.worktree.name] and world.branches() == [world.run.branch, "main"]


@pytest.mark.parametrize("how", ["cancelar", "encerrar"])
def test_desistir_mantem_a_branch_e_tira_so_os_auxiliares(make: Make, how: str) -> None:
    world = make(gates="manual", script={"security-factory": ["needs_person"] if how == "encerrar" else []})
    before = picture(world.repo)
    world.execute()
    assert len(world.worktrees()) == 3
    head = tip(world)
    if how == "cancelar":
        decision = world.person.open_cancel_decision(world.run_id)
        world.answer(decision.decision_id, decision.subject_sha256, decision.options[0])
    else:
        world.decide("encerrar")
    run = world.execute()
    assert run.state is (RunState.CANCELLED if how == "cancelar" else RunState.NOT_DELIVERED)
    assert run.branch in (run.state_reason or "")
    assert tip(world) == head and world.branches() == [run.branch, "main"]
    assert world.worktrees() == [world.worktree.name] and world.disk.read()["terminals"] == {}
    assert picture(world.repo) == before


# --------------------------------------------------------------------------- a base e a branch andam


def test_base_que_anda_refaz_tudo_e_a_aprovacao_antiga_nao_vale(make: Make) -> None:
    world = make(gates="manual")
    old = world.execute().shas
    moved = commit(world.repo, {"outro.py": "y"})
    assert world.execute().state is RunState.REVIEW_GATE
    new = world.run.shas
    assert old is not None and new is not None and (new.base, new.head == old.head) == (moved, False)
    assert git(world.worktree, "show", f"{new.head}:outro.py") == "y"
    assert all(len(world.started(name)) == 2 for name in ("review", "test", "security"))
    assert len(world.started("build")) == 1 and world.run.round_no == 2


def test_base_que_anda_na_hora_do_aceite_nao_entrega(make: Make) -> None:
    world = uat(make(gates="manual"))
    world.decide("aceitar")
    moved = commit(world.repo, {"outro.py": "y"})
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas is not None and run.shas.base == moved
    world.decide("aceitar")
    assert world.execute().state is RunState.UAT_GATE  # o sim antigo foi consumido: pergunta de novo
    world.decide("aceitar")
    assert world.execute().state is RunState.DELIVERED
    assert delivery(world)["shas"]["base"] == moved


def test_o_aceite_nao_confia_na_leitura_de_segundos_atras(make: Make) -> None:
    """O executor está vivo e acabou de ler a base quando ela anda e a pessoa aceita, no mesmo instante."""
    world = uat(make(gates="manual"))
    moved: list[str] = []

    def person() -> None:
        if world.sleeps == 2 and not moved:
            moved.append(commit(world.repo, {"outro.py": "y"}))
            world.decide("aceitar")

    world.before_sleep = person
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas is not None and [run.shas.base] == moved


def test_a_vigia_nao_espera_a_pessoa_responder(make: Make) -> None:
    """Com o executor parado no gate, a mudança é vista em até 30 s."""
    world = uat(make(gates="manual"))
    seen: list[int] = []

    def person() -> None:
        if world.sleeps == 2:
            commit(world.repo, {"outro.py": "y"})
        if world.run.state is not RunState.UAT_GATE:
            seen.append(world.sleeps)

    world.before_sleep = person
    world.execute()
    assert seen and seen[0] <= 2 + 30 // 5


def test_conflito_com_a_base_volta_ao_developer_com_o_comando(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    moved = commit(world.repo, {"app.py": "da pessoa\n"})
    world.disk.change(script={"developer-factory": ["solve"]})
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas is not None and run.shas.base == moved
    assert f"git merge {moved}" in world.started("build")[1]["prompt"]


def test_commit_de_fora_na_branch_e_visto_e_refaz_a_verificacao(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    outside = commit(world.worktree, {"pessoa.py": "x"})
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas is not None and run.shas.head == outside
    assert run.round_no == 2 and len(world.started("build")) == 1
    assert all(len(world.started(name)) == 2 for name in ("review", "test", "security"))


def test_voltar_ao_commit_ja_verificado_nao_refaz_nada(make: Make) -> None:
    world = make(gates="manual")
    head = world.execute().shas
    assert head is not None
    commit(world.worktree, {"pessoa.py": "x"})
    world.execute()
    git(world.worktree, "reset", "--quiet", "--hard", head.head)
    run = world.execute()
    assert run.state is RunState.REVIEW_GATE and run.shas == head
    assert len(world.started("review")) == 2


def test_base_apagada_pergunta_e_volta_quando_ela_existe(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    git(world.repo, "branch", "--move", "main", "principal")
    world.execute()
    assert "`main`" in question(world)
    git(world.repo, "branch", "--move", "principal", "main")
    world.decide("tentar de novo")
    assert world.execute().state is RunState.REVIEW_GATE
    assert len(world.started("review")) == 1


def test_developer_fora_da_branch_do_run_recebe_o_trabalho_de_volta(make: Make) -> None:
    """Com HEAD solto, os commits não estariam na branch que a pessoa recebe."""
    world = make(script={"developer-factory": ["detach", "attach"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.shas is not None
    assert run.branch in world.started("build")[1]["prompt"]
    assert tip(world) == run.shas.head


def test_pasta_do_run_apagada_diz_como_trazer_de_volta(make: Make) -> None:
    world = make(gates="manual")
    world.execute()
    git(world.repo, "worktree", "remove", "--force", str(world.worktree))
    commit(world.repo, {"outro.py": "y"})  # juntar a base nova precisa da pasta
    world.execute()
    assert f"git worktree add {world.worktree} {world.run.branch}" in question(world)
    git(world.repo, "worktree", "add", "--quiet", str(world.worktree), world.run.branch)
    world.decide("tentar de novo")
    assert world.execute().state is RunState.REVIEW_GATE


def test_pasta_do_run_apagada_no_fim_nao_impede_a_entrega(make: Make) -> None:
    world = uat(make(gates="manual"))
    git(world.repo, "worktree", "remove", "--force", str(world.worktree))
    world.decide("aceitar")
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.shas is not None and tip(world) == run.shas.head


# --------------------------------------------------------------------------- o nome da branch


def test_branch_que_ja_existe_nao_e_reescrita(make: Make) -> None:
    world = make()
    git(world.repo, "branch", world.run.branch)
    before = tip(world)
    world.execute()
    assert world.run.branch in question(world)
    assert tip(world) == before and world.started("build") == []
    git(world.repo, "branch", "--move", world.run.branch, "minha")
    world.decide("tentar de novo")
    assert world.execute().state is RunState.DELIVERED


def test_branch_chamada_factory_e_recusada_no_inicio(make: Make) -> None:
    world = make()
    git(world.repo, "branch", "factory")
    world.execute()
    assert "`factory`" in question(world)
    assert world.worktrees() == [] and world.started("build") == []


# --------------------------------------------------------------------------- a conferência antes dos verificadores


def test_segredo_no_commit_nao_chega_aos_verificadores_nem_a_entrega(make: Make) -> None:
    world = make(script={"developer-factory": ["secret", "rewrite"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED
    assert "segredo" in world.started("build")[1]["prompt"]
    assert len(world.started("review")) == 1
    assert SECRET not in git(world.repo, "log", "--patch", run.branch)
    assert SECRET not in (world.disk.home / "factory.db").read_bytes().decode("latin-1")


@pytest.mark.parametrize(
    ("act", "kind"), [("protected", DecisionKind.PROTECTED_PATH), ("lock-bad", DecisionKind.DEPENDENCY)]
)
def test_caminho_protegido_e_dependencia_ruim_param_na_pessoa(make: Make, act: str, kind: DecisionKind) -> None:
    world = make(script={"developer-factory": [act]})
    world.execute()
    assert (world.run.state, world.decisions()) == (RunState.WAITING_PERSON, [kind])
    assert world.started("review") == []
    world.decide("permitir")
    assert world.execute().state is RunState.DELIVERED


def test_os_caminhos_protegidos_sao_da_factory_e_nao_do_projeto(make: Make) -> None:
    """O `factory.yml` deste mundo não protege nada."""
    assert PROTECTED_PATHS == (".github/**", ".specify/**", ".claude/**", ".mcp.json", "AGENTS.md", "CLAUDE.md")
    world = make(script={"developer-factory": ["protected"]})
    world.execute()
    (asked,) = world.person.open_decisions(world.run_id)
    assert asked.context == "Arquivos: AGENTS.md."


def test_o_que_o_git_nao_rastreia_nao_impede_nem_entra_na_entrega(make: Make) -> None:
    world = make(script={"developer-factory": ["generated"]})
    run = world.execute()
    assert run.state is RunState.DELIVERED and run.round_no == 1
    names = git(world.repo, "ls-tree", "-r", "--name-only", run.branch).splitlines()
    assert "uv.lock" in names and ".coverage" not in names
    assert [path.read_text() for path in (world.folder / "work").glob("lock-*/uv.lock")] == ["nova"]
    assert delivery(world)["dependencies"]["status"] == "approved"
