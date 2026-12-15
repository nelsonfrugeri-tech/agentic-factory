from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from registry_samples import OTHER, ROOT, FakeClock, World, plan

from factory.contracts import (
    AssumedRisk,
    InvalidContractError,
    LimitKind,
    ProjectCommand,
    ProjectCommands,
    RiskKind,
    Run,
    RunEvent,
    RunState,
)
from factory.registry import open_person_registry

HASH = "e" * 64
COMMANDS = ProjectCommands(
    install=ProjectCommand(("go", "mod", "download")),
    test=(ProjectCommand(("go", "test", "./..."), (LimitKind.LOCAL_PORT,)),),
    checks=(),
    programs=("go",),
)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "Projeto"
    path.mkdir()
    return path


def _start(world: World, project_id: str, folder: Path) -> Run:
    return world.person.create_draft(project_id, folder, "003-x", "listar os runs", "main")


# --------------------------------------------------------------------------- achar


def test_o_mesmo_caminho_e_o_mesmo_projeto(world: World, clock: FakeClock, folder: Path) -> None:
    assert world.person.find_project(folder, ROOT) is None
    first = world.person.save_project(folder, ROOT)
    assert first.project_id.startswith("p-") and (first.path, first.root_commit) == (folder, ROOT)
    assert (first.constitution_sha256, first.constitution_approved_at) == (None, None)
    again = open_person_registry(world.home, clock)
    assert again.save_project(folder, ROOT) == first == again.find_project(folder, ROOT)
    assert again.save_project(Path(str(folder).lower()), ROOT).project_id == first.project_id  # disco do Mac
    assert again.save_project(folder, OTHER) == replace(first, root_commit=OTHER)  # ganhou commits ou mudou a história


def test_pasta_movida_continua_o_mesmo_projeto(world: World, folder: Path, tmp_path: Path) -> None:
    first = world.person.save_project(folder, ROOT)
    world.person.approve_constitution(first.project_id, HASH, "cliente")
    moved = folder.rename(tmp_path / "outro nome")
    seen = world.person.find_project(moved, ROOT)
    assert seen is not None and seen.path == folder  # quem pergunta vê de onde ela saiu, e pode avisar
    found = world.person.save_project(moved, ROOT)
    assert (found.project_id, found.path, found.constitution_sha256) == (first.project_id, moved, HASH)


def test_copia_com_o_original_no_lugar_e_projeto_novo(world: World, folder: Path, tmp_path: Path) -> None:
    first = world.person.save_project(folder, ROOT)
    copy = Path(shutil.copytree(folder, tmp_path / "copia"))
    assert world.person.save_project(copy, ROOT).project_id != first.project_id


def test_pasta_movida_com_dois_candidatos_e_projeto_novo(world: World, folder: Path, tmp_path: Path) -> None:
    copy = Path(shutil.copytree(folder, tmp_path / "copia"))
    known = {world.person.save_project(path, ROOT).project_id for path in (folder, copy)}
    folder.rename(tmp_path / "sumiu")
    copy.rename(tmp_path / "movida")
    assert world.person.save_project(tmp_path / "movida", ROOT).project_id not in known


def test_projeto_sem_commit_nunca_e_confundido_com_outro(world: World, folder: Path, tmp_path: Path) -> None:
    first = world.person.save_project(folder, "")
    folder.rename(tmp_path / "sumiu")
    other = tmp_path / "outro"
    other.mkdir()
    assert world.person.save_project(other, "").project_id != first.project_id


def _approved(world: World, run: Run) -> None:
    world.approve(run.run_id)


def _building(world: World, run: Run) -> None:
    world.approve(run.run_id)
    lease = world.executor.acquire(run.run_id)
    world.executor.transition(lease, RunState.DRAFT, RunEvent.PLAN_CONFIRMED, RunState.BUILDING, None)


@pytest.mark.parametrize("advance", [_approved, _building])
def test_pasta_movida_com_run_ativo_pede_a_pasta_de_volta(
    world: World, folder: Path, tmp_path: Path, advance: Callable[[World, Run], None]
) -> None:
    project = world.person.save_project(folder, ROOT)
    advance(world, _start(world, project.project_id, folder))
    moved = folder.rename(tmp_path / "movida")
    with pytest.raises(InvalidContractError, match="devolva a pasta") as refused:
        world.person.save_project(moved, ROOT)
    assert str(folder) in str(refused.value)
    moved.rename(folder)
    assert world.person.save_project(folder, ROOT) == project


@pytest.mark.parametrize(("path", "root"), [("relativo", ROOT), ("/repo", "abc"), ("/repo", "HEAD")])
def test_projeto_fora_do_formato_e_recusado(world: World, path: str, root: str) -> None:
    with pytest.raises(InvalidContractError):
        world.person.save_project(Path(path), root)


# --------------------------------------------------------------------------- constitution


def test_aprovacao_da_constitution_guarda_o_hash_e_a_hora(world: World, clock: FakeClock, folder: Path) -> None:
    project = world.person.save_project(folder, ROOT)
    approved = world.person.approve_constitution(project.project_id, HASH, "claude-code")
    assert approved == replace(project, constitution_sha256=HASH, constitution_approved_at=clock.now())
    assert world.person.find_project(folder, ROOT) == approved
    clock.sleep(60)
    changed = world.person.approve_constitution(project.project_id, "f" * 64, "claude-code")
    assert (changed.constitution_sha256, changed.constitution_approved_at) == ("f" * 64, clock.now())


@pytest.mark.parametrize("sha256", ["", "abc", "E" * 64])
def test_constitution_sem_hash_valido_nao_e_aprovada(world: World, folder: Path, sha256: str) -> None:
    project = world.person.save_project(folder, ROOT)
    with pytest.raises(InvalidContractError):
        world.person.approve_constitution(project.project_id, sha256, "claude-code")
    assert world.person.find_project(folder, ROOT) == project


def test_constitution_de_projeto_desconhecido_e_erro(world: World) -> None:
    with pytest.raises(InvalidContractError, match="desconhecido"):
        world.person.approve_constitution("p-nada", HASH, "claude-code")


# --------------------------------------------------------------------------- rascunho e comandos


def test_rascunho_guarda_o_objetivo_a_base_e_a_pasta_da_conversa(world: World, folder: Path) -> None:
    project = world.person.save_project(folder, ROOT)
    run = _start(world, project.project_id, Path("/worktree/da/pessoa"))
    assert (run.project_id, run.repo_path) == (project.project_id, Path("/worktree/da/pessoa"))
    assert (run.goal, run.base_branch) == ("listar os runs", "main")


def test_comandos_vem_do_ultimo_plano_aprovado_do_projeto(world: World, clock: FakeClock, folder: Path) -> None:
    project = world.person.save_project(folder, ROOT).project_id
    other = world.person.save_project(folder / "outro", OTHER).project_id
    risk = AssumedRisk("R-01", RiskKind.SECURITY, "seguir", "ana", date(2026, 12, 14), "teste", "vaza", "ler o log")
    first = replace(plan(), commands=COMMANDS, risks=(risk,), goal="listar", base_branch="main")
    last = replace(plan(), commands=replace(COMMANDS, install=None))

    def open_plan(project_id: str, commands: object) -> tuple[Run, object]:
        run = _start(world, project_id, folder)
        return run, world.person.open_plan_decision(run.run_id, commands)  # type: ignore[arg-type]

    assert world.person.last_commands(project) is None
    _, only_shown = open_plan(project, last)
    assert only_shown and world.person.last_commands(project) is None  # mostrado, mas não aprovado
    for wanted in (first, last):
        run, question = open_plan(project, wanted)
        clock.sleep(1)
        if wanted.risks:  # B-11: sem a caixa do risco de segurança, o registro recusa, e nada é aprovado
            with pytest.raises(InvalidContractError, match="R-01"):
                world.reply(question, "aprovar")  # type: ignore[arg-type]
            assert world.person.last_commands(project) is None
        world.reply(question, "aprovar", **{"risk:R-01": "assumido"})  # type: ignore[arg-type]
        saved = world.person.get_run(run.run_id)
        assert saved is not None and saved.plan == wanted
        assert world.person.last_commands(project) == wanted.commands
        lease = world.executor.acquire(run.run_id)
        world.executor.transition(lease, RunState.DRAFT, RunEvent.PLAN_CONFIRMED, RunState.BUILDING, None)
        world.reply(world.person.open_cancel_decision(run.run_id), "encerrar")
        world.executor.transition(lease, RunState.BUILDING, RunEvent.CANCEL_CONFIRMED, RunState.CANCELLED, None)
    assert world.person.last_commands(other) is None
