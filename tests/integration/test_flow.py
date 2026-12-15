"""A conversa inteira pelo MCP, do projeto sem nada até a branch entregue, nos dois modos do SDK (spec 004, etapa 6).

project_status → start_git → adopt_spec_kit → (map_project) → sign_constitution → start_feature → check_plan →
review_spec → confirm_plan → executor até `delivered`. Reais: servidor MCP, registro, Git, executor, verificadores,
gravador e a crítica da spec no executor. Falsos: o Claude Code (agentes), o Orca, o spec-kit e o Graphify.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from factory_world import PLAN, World
from test_languages import GO_ROWS, go_files, go_project, needs, plan, toolbox

from factory.contracts import CONSTITUTION_PATH, RunState
from factory.mcp_server import person as person_module
from tests.git.git_samples import git
from tests.mcp_server.test_person import GOOD, FakeSetup

__all__ = ["toolbox"]  # a fixture do PATH com `go`, vinda de test_languages

GOAL = "Listar os itens da lista, sem ler fora da pasta de dados"
APP = "#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n\nargs = sys.argv[1:]\n" + (
    "if args[:1] != ['ver'] or any('..' in arg for arg in args):\n    print('recusado', file=sys.stderr)\n"
    "    sys.exit(2)\nprint(Path('dados/itens.txt').read_text(encoding='utf-8'), end='')\n"
)


@pytest.fixture(autouse=True)
def full_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """A versão de teste recusa os iniciadores; o caminho inteiro é o da versão que vai a público."""
    monkeypatch.setattr(person_module, "TEST_VERSION", None)


def status(world: World) -> dict[str, Any]:
    body = world.ask("project_status", {"project_path": str(world.repo)})
    assert body["ok"], body
    return dict(body["data"])


def step(world: World, tool: str, **answers: object) -> dict[str, Any]:
    body = world.ask(tool, {"project_path": str(world.repo)}, **answers)
    assert body["ok"], body
    return dict(body["data"])


def adopt_and_sign(world: World, study: bool) -> None:
    """Adoção pela branch que a pessoa junta, o estudo quando há código, e a constitution que ela escreve e assina."""
    adopted = step(world, "adopt_spec_kit", confirmar=True)
    git(world.repo, "merge", "--quiet", "--ff-only", adopted["branch"])
    assert status(world)["next_step"] == ("study" if study else "write_constitution")
    if study:
        assert step(world, "map_project")["base_sha"]
        assert status(world)["next_step"] == "write_constitution"
    (world.repo / CONSTITUTION_PATH).write_bytes(GOOD)
    assert status(world)["next_step"] == "commit_constitution"
    git(world.repo, "add", CONSTITUTION_PATH)
    git(world.repo, "commit", "--quiet", "--message", "constitution")
    assert status(world)["next_step"] == "sign_constitution"
    assert step(world, "sign_constitution", confirmar=True)["next_step"] == "new_feature"


def write_feature(world: World, source: Path) -> Path:
    """O architect-factory escreve os documentos na pasta que start_feature deu, com o objetivo confirmado."""
    data = world.ask(
        "start_feature",
        {"project_path": str(world.repo), "goal": "listar os itens"},
        objetivo=GOAL,
        confirmar=True,
    )
    assert data["ok"], data
    started = data["data"]
    assert (started["goal"], started["next_step"]) == (GOAL, "plan")
    world.run_id = started["run_id"]
    folder = Path(started["folder"])
    shutil.copytree(source, folder)
    team = folder / "team-build.md"
    team.write_text(team.read_text(encoding="utf-8").replace("003-listar-itens", started["feature"]))
    assert status(world)["next_step"] == "plan"
    return folder


def criticize_and_confirm(world: World) -> None:
    checked = world.call("check_plan")["data"]
    assert checked["ready"] and checked["goal"] == GOAL and checked["next_step"] == "review_spec", checked
    assert world.call("confirm_plan", aprovar_plano=True, aprovar_time=True)["error"]["next_step"] == "review_spec"
    asked = world.call("review_spec")["data"]
    assert asked["status"] == "started"
    run = world.work()  # o executor abre o advisor-factory sobre a cópia congelada e volta a dormir
    assert run.state is RunState.DRAFT
    done = world.call("review_spec")["data"]
    assert (done["status"], done["files_sha256"]) == ("done", asked["files_sha256"])
    assert done["findings"][0]["problem"] == "AC-02 vago"
    (prompt,) = world.cast.critiques
    assert prompt.startswith("# Goal of this work, confirmed by the person\n\n" + GOAL)  # B-06
    body = world.call("confirm_plan", aprovar_plano=True, aprovar_time=True, review_gate="manual", uat_gate="manual")
    assert body["ok"], body
    form = world.forms[-1]
    assert f"Objetivo: {GOAL}" in form and "AC-02 vago" in form and "Comandos do projeto" in form


def deliver(world: World, test: str) -> None:
    run = world.work()
    assert run.state is RunState.REVIEW_GATE, world.verdicts()
    assert world.verdicts() == {"review": [("approve", None)], "test": [(test, None)], "security": [("approve", None)]}
    world.decide("aceitar")
    assert world.work().state is RunState.UAT_GATE
    world.decide("aceitar")
    run = world.work()
    assert run.state is RunState.DELIVERED and run.shas is not None and run.plan is not None
    assert run.plan.goal == GOAL and run.plan.constitution_sha256 is not None
    assert run.branch in world.branches()
    agents = [world.claude.prompts[name] for name in world.claude.opened]
    assert agents and all(GOAL in prompt for prompt in agents)  # todo agente aberto leva o objetivo


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_an_empty_folder_goes_from_project_status_to_a_delivered_branch(
    factory_home: Path, tmp_path: Path, offline: None, mode: str
) -> None:
    world = World(tmp_path, factory_home, project=lambda root: root.mkdir(), plan=None, mode=mode)
    world._desk.setup = FakeSetup(world.repo)  # o spec-kit de mentira, que grava a branch de adoção de verdade
    assert (status(world)["stage"], status(world)["next_step"]) == ("onboarding", "start_git")
    assert step(world, "start_git", confirmar=True)["next_step"] == "adopt_spec_kit"
    adopt_and_sign(world, study=False)
    write_feature(world, PLAN)

    def files(folder: Path) -> None:  # a pasta começou vazia: o developer-factory escreve o programa e os dados
        (folder / "bin").mkdir()
        (folder / "bin" / "lista").write_text(APP, encoding="utf-8")
        (folder / "bin" / "lista").chmod(0o755)
        (folder / "dados").mkdir()
        (folder / "dados" / "itens.txt").write_text("pão\nleite\ncafé\n", encoding="utf-8")

    world.cast.files = files
    criticize_and_confirm(world)
    deliver(world, "approve")


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_a_go_project_goes_from_project_status_to_a_delivered_branch(
    factory_home: Path, tmp_path: Path, toolbox: Path, mode: str
) -> None:
    needs("go")
    world = World(tmp_path, factory_home, project=go_project, plan=None, mode=mode)
    world._desk.setup = FakeSetup(world.repo)
    first = status(world)
    assert (first["next_step"], first["existing_code"]) == ("adopt_spec_kit", True)
    refused = world.ask("start_git", {"project_path": str(world.repo)}, confirmar=True)["error"]
    assert (refused["code"], refused["next_step"]) == ("wrong_state", "adopt_spec_kit")
    adopt_and_sign(world, study=True)
    scenarios = {"S-01": ["go", "run", ".", "ver"], "S-02": ["go", "run", ".", "ver", "../segredo"]}
    write_feature(world, plan(tmp_path, GO_ROWS, scenarios, refused_exit=1))
    world.cast.files = go_files
    world.cast.develop = ("go test ./...",)
    criticize_and_confirm(world)
    checked = json.dumps(world.forms[-1], ensure_ascii=False)
    assert "go mod download" in checked
    deliver(world, "reservations")


def test_a_critique_out_of_shape_is_shown_as_failed_and_asked_again(world: World) -> None:
    world.cast.critique = {"schema_version": 1, "summary": "", "findings": []}
    asked = world.call("review_spec")["data"]
    assert world.work().state is RunState.DRAFT
    again = world.call("review_spec")["data"]
    assert (again["status"], again["files_sha256"]) == ("started", asked["files_sha256"])
    assert again["previous_error"] == "o advisor-factory não respondeu no formato da crítica"
    world.cast.critique = {"schema_version": 1, "summary": "Nada material.", "findings": []}
    world.work()
    done = world.call("review_spec")["data"]
    assert (done["status"], done["findings"], len(world.cast.critiques)) == ("done", [], 2)
