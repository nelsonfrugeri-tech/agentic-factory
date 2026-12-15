"""Etapa do projeto e as tools que a mudam (B-01, B-02, B-14 a B-17, B-31), com Git de verdade.

Cliente real do SDK, em memória. O spec-kit e o Graphify são falsos (os reais: tests/setup). Toda tool que muda algo
recusa fora de ordem com wrong_state e next_step, sem form e sem mudança, e recusa com stale_subject quando o assunto
muda entre o form e a ação.
"""

from __future__ import annotations

import dataclasses
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mcp_types import ElicitResult

from factory.contracts import (
    CONSTITUTION_PATH,
    ConstitutionState,
    Gates,
    Limits,
    NextStep,
    PlanSnapshot,
    Project,
    ProjectStage,
    Run,
    RunState,
)
from factory.mcp_server import desk as desk_module
from factory.mcp_server import person as person_module
from factory.mcp_server.stage import Facts, has_marker, project_status
from tests.mcp_server.test_person import TEMPLATE, Room, accept, commit, git, respond

YES = accept(confirmar=True)
GOOD = b"# Demo Constitution\n\n## Core Principles\n\n### Testes\nTodo comando roda com `go test ./...`.\n\n" + (
    b"## Specs antigas\n\n- Spec aprovada n\xc3\xa3o \xc3\xa9 apagada.\n"
)


@pytest.fixture(params=["legacy", "2026-07-28"])
def room(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Room:
    """Pasta vazia, sem Git, e a factory com o Git de verdade."""
    monkeypatch.setattr(desk_module, "check_feature", lambda folder, harnesses: ())
    monkeypatch.setattr(person_module, "TEST_VERSION", None)  # a trava tem o próprio teste em test_person.py
    return Room(tmp_path, request.param, real_git=True)


def path(room: Room, folder: Path | None = None) -> dict[str, str]:
    return {"project_path": str(folder or room.project)}


def status(room: Room) -> dict[str, Any]:
    body = room.call("project_status", path(room))
    assert body["ok"], body
    return dict(body["data"])


def branches(room: Room) -> list[str]:
    return git(room.project, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()


def started(room: Room) -> None:
    assert room.call("start_git", path(room), YES)["ok"]


def adopted(room: Room) -> None:
    data = room.call("adopt_spec_kit", path(room), YES)["data"]
    git(room.project, "merge", "-q", "--ff-only", data["branch"])


# --------------------------------------------------------------------------- start_git (B-17)


def test_an_empty_folder_starts_at_start_git_and_nothing_else_is_accepted(room: Room) -> None:
    data = status(room)
    assert (data["stage"], data["next_step"], data["constitution"]) == ("onboarding", "start_git", "missing")
    assert data["speckit_env"] == {
        "SPECKIT_PYTHON_EXECUTABLE": "/opt/factory/tools/specify/1.4.9/env/specify-cli/bin/python"
    }
    for tool in ("adopt_spec_kit", "map_project", "sign_constitution"):
        error = room.call(tool, path(room), YES)["error"]
        assert (error["code"], error["next_step"]) == ("wrong_state", "start_git"), tool
    assert room.forms == [] and not (room.project / ".git").exists() and room.setup.mapped == []


@pytest.mark.parametrize("files", [{}, {"src/a.go": "package a\n", ".env": "SEGREDO=1\n"}])
def test_start_git_asks_and_then_makes_only_an_empty_commit(room: Room, files: dict[str, str]) -> None:
    for name, text in files.items():
        (room.project / name).parent.mkdir(parents=True, exist_ok=True)
        (room.project / name).write_text(text)
    for person in (respond("decline"), accept(), accept(confirmar=False), None):
        assert room.call("start_git", path(room), person)["ok"] is False
    assert not (room.project / ".git").exists()
    data = room.call("start_git", path(room), YES)["data"]
    assert "Nenhum arquivo seu entra" in room.forms[-1].message
    assert git(room.project, "ls-tree", "-r", "HEAD") == "" and data["branch"] == "main"
    assert git(room.project, "rev-parse", "HEAD") == data["root_commit"]
    assert sorted(git(room.project, "status", "--porcelain", "-uall").splitlines()) == sorted(
        f"?? {name}" for name in files
    )
    assert room.registry.find_project(room.project.resolve(), data["root_commit"]) is not None
    assert data["next_step"] == "adopt_spec_kit"


def test_start_git_is_refused_in_a_subfolder_of_another_repository(room: Room, tmp_path: Path) -> None:
    started(room)
    inside = room.project / "dentro"
    inside.mkdir()
    for tool in ("start_git", "project_status"):
        error = room.call(tool, path(room, inside), YES)["error"]
        assert error["code"] == "invalid_input" and "subpasta" in error["message"], tool
    assert list(inside.iterdir()) == [] and len(room.forms) == 1


def test_start_git_in_a_project_with_commits_is_out_of_order(room: Room) -> None:
    started(room)
    forms = len(room.forms)
    error = room.call("start_git", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "adopt_spec_kit")
    assert len(room.forms) == forms


def test_start_git_with_a_commit_made_under_the_form_does_nothing(room: Room) -> None:
    def person(params: Any) -> ElicitResult:
        if not (room.project / ".git").exists():
            git(room.project, "init", "-q", "-b", "main")
            commit(room.project, {"dela.txt": "x\n"})
        return ElicitResult(action="accept", content={"confirmar": True})

    body = room.call("start_git", path(room), person)
    assert body["ok"] is False
    assert git(room.project, "log", "--format=%s") == "x"  # o commit dela, e nenhum da factory
    assert body["error"]["code"] in ("stale_subject", "wrong_state")


# --------------------------------------------------------------------------- adopt_spec_kit (B-14 a B-16)


def test_adoption_shows_the_files_and_waits_for_the_yes(room: Room) -> None:
    started(room)
    room.setup.different = {"CLAUDE.md": "--- a/CLAUDE.md\n+++ b/CLAUDE.md\n-meu\n+deles\n"}
    for person in (respond("decline"), accept(), None):
        assert room.call("adopt_spec_kit", path(room), person)["ok"] is False
    assert room.setup.applied == [] and branches(room) == ["main"]
    data = room.call("adopt_spec_kit", path(room), YES)["data"]
    message = room.forms[-1].message
    assert ".specify/presets (1 arquivo)" in message and "CLAUDE.md" in message and "não mudam" in message
    base = git(room.project, "rev-parse", "main")
    assert data["branch"] == f"factory/adopt-{base[:12]}" and data["merge_command"] == f"git merge {data['branch']}"
    assert data["status"] == "created" and data["kept"] == ["CLAUDE.md"]
    assert Path(data["diff_file"]).read_text() == room.setup.different["CLAUDE.md"]
    assert Path(data["diff_file"]).is_relative_to(room.home)
    assert git(room.project, "rev-parse", "HEAD") == base  # a base da pessoa não andou
    forms = len(room.forms)
    again = room.call("adopt_spec_kit", path(room), YES)["data"]
    assert again["status"] == "waiting_merge" and again["branch"] == data["branch"] and len(room.forms) == forms
    assert status(room)["next_step"] == "adopt_spec_kit"  # até o merge, nada mudou na base


def test_adoption_with_the_base_moving_under_the_form_does_nothing(room: Room) -> None:
    started(room)
    moved: list[str] = []

    def person(params: Any) -> ElicitResult:
        if not moved:
            moved.append(commit(room.project, {"novo.txt": "x\n"}))
        return ElicitResult(action="accept", content={"confirmar": True})

    shown = len(room.forms)
    body = room.call("adopt_spec_kit", path(room), person)
    if room.mode == "legacy":
        assert body["error"]["code"] == "stale_subject" and room.setup.applied == []
        assert branches(room) == ["main"]
    else:  # a chamada repetida mostra o pedido da base nova; a resposta antiga não vale para ele
        messages = [form.message for form in room.forms[shown:]]
        assert len(set(messages)) == 2 and moved[0][:12] in body["data"]["branch"]


def test_after_the_merge_the_project_has_the_spec_kit(room: Room) -> None:
    started(room)
    adopted(room)
    data = status(room)
    assert data["spec_kit"] is True and data["existing_code"] is False
    assert data["next_step"] == "write_constitution"  # o modelo da constitution ainda tem marcadores
    error = room.call("adopt_spec_kit", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "write_constitution")


def test_a_detached_head_asks_for_a_branch(room: Room) -> None:
    started(room)
    git(room.project, "switch", "-q", "--detach")
    assert status(room)["next_step"] == "pick_branch"
    error = room.call("adopt_spec_kit", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "pick_branch")


# --------------------------------------------------------------------------- study e constitution (B-02, B-31)


def test_existing_code_is_studied_before_the_constitution(room: Room) -> None:
    started(room)
    commit(room.project, {"main.go": "package main\n"})
    adopted(room)
    assert status(room)["next_step"] == "study"
    error = room.call("sign_constitution", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "study")
    data = room.call("map_project", path(room))["data"]
    assert data["code_files"] == 3 and all("--graph" in query for query in data["queries"])
    assert "não evidência" in data["limit"] and room.forms == [room.forms[0], room.forms[1]]
    after = status(room)
    assert after["next_step"] == "write_constitution" and after["map"] == data["map_dir"]


def test_the_constitution_goes_from_template_to_commit_to_signature(room: Room) -> None:
    started(room)
    adopted(room)
    constitution = room.project / CONSTITUTION_PATH
    assert status(room)["constitution"] == "template"
    constitution.write_bytes(GOOD)
    data = status(room)
    assert (data["next_step"], data["constitution_uncommitted"]) == ("commit_constitution", True)
    error = room.call("sign_constitution", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "commit_constitution")
    commit(room.project, {})
    assert (status(room)["next_step"], status(room)["constitution"]) == ("sign_constitution", "waiting")

    for person in (respond("decline"), accept(confirmar=False), None):
        assert room.call("sign_constitution", path(room), person)["ok"] is False
    signed = room.call("sign_constitution", path(room), YES)["data"]
    assert signed["next_step"] == "new_feature" and "constitution.md" in room.forms[-1].message
    assert signed["code"] in room.forms[-1].message
    final = status(room)
    assert (final["stage"], final["constitution"]) == ("development", "approved")
    error = room.call("sign_constitution", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "new_feature")

    commit(room.project, {CONSTITUTION_PATH: GOOD + b"\nRegra nova.\n"})
    changed = status(room)
    assert (changed["stage"], changed["constitution"], changed["next_step"]) == (
        "onboarding",
        "changed",
        "sign_constitution",
    )


def test_a_constitution_without_the_old_specs_rule_is_sent_back(room: Room) -> None:
    started(room)
    adopted(room)
    commit(room.project, {CONSTITUTION_PATH: GOOD.split(b"## Specs antigas")[0]})
    forms = len(room.forms)
    error = room.call("sign_constitution", path(room), YES)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "write_constitution")
    assert "Specs antigas" in error["message"] and len(room.forms) == forms


def test_a_constitution_changed_under_the_form_is_not_approved(room: Room) -> None:
    started(room)
    adopted(room)
    commit(room.project, {CONSTITUTION_PATH: GOOD})

    def person(params: Any) -> ElicitResult:
        if b"Outra" not in (room.project / CONSTITUTION_PATH).read_bytes():
            commit(room.project, {CONSTITUTION_PATH: GOOD + b"Outra regra.\n"})
        return ElicitResult(action="accept", content={"confirmar": True})

    body = room.call("sign_constitution", path(room), person)
    if room.mode == "legacy":
        assert body["error"]["code"] == "stale_subject"
        assert status(room)["constitution"] == "waiting"
    else:  # mostrou de novo, com o código do arquivo novo, e só aí aprovou
        assert body["ok"] and len({form.message for form in room.forms[-2:]}) == 2


def test_a_constitution_behind_a_link_does_not_count(room: Room, tmp_path: Path) -> None:
    started(room)
    adopted(room)
    outside = tmp_path / "fora.md"
    outside.write_bytes(GOOD)
    (room.project / CONSTITUTION_PATH).unlink()
    (room.project / CONSTITUTION_PATH).symlink_to(outside)
    commit(room.project, {})
    data = status(room)
    assert (data["constitution"], data["next_step"]) == ("missing", "write_constitution")


# --------------------------------------------------------------------------- a função de etapa, sem Git


NOW = datetime(2026, 12, 14, tzinfo=UTC)
PROJECT = Project("p-abc", Path("/p"), "a" * 40, None, None)


def facts(**changes: Any) -> Facts:
    base = Facts(True, "main", "b" * 40, PROJECT, True, False, False, GOOD, GOOD, None, None)
    return dataclasses.replace(base, **changes)


def run(state: RunState, plan: PlanSnapshot | None = None) -> Run:
    return Run("r-1", "p-abc", Path("/p"), "001-x", "x", "main", state, None, None, plan, "factory/r-1", None, 0, 0, 0,
               0, 0, NOW, NOW)  # fmt: skip


SIGNED = Project("p-abc", Path("/p"), "a" * 40, hashlib.sha256(GOOD).hexdigest(), NOW)
PLAN = PlanSnapshot(1, {}, 3, Gates(), Limits())


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"has_commit": False}, NextStep.START_GIT),
        ({"branch": None}, NextStep.PICK_BRANCH),
        ({"spec_kit": False}, NextStep.ADOPT_SPEC_KIT),
        ({"existing_code": True}, NextStep.STUDY),
        ({"existing_code": True, "mapped": True}, NextStep.SIGN_CONSTITUTION),
        ({"committed": None, "on_disk": None}, NextStep.WRITE_CONSTITUTION),
        ({"committed": TEMPLATE, "on_disk": TEMPLATE}, NextStep.WRITE_CONSTITUTION),
        ({"committed": TEMPLATE, "on_disk": GOOD}, NextStep.COMMIT_CONSTITUTION),
        ({"committed": None, "on_disk": GOOD}, NextStep.COMMIT_CONSTITUTION),
        ({"on_disk": None}, NextStep.COMMIT_CONSTITUTION),
        ({"project": None}, NextStep.SIGN_CONSTITUTION),
        ({"project": SIGNED}, NextStep.NEW_FEATURE),
        ({"project": SIGNED, "draft": run(RunState.DRAFT)}, NextStep.PLAN),
        ({"project": SIGNED, "draft": run(RunState.DRAFT, PLAN)}, NextStep.BUILDING),
        ({"project": SIGNED, "run": run(RunState.BUILDING)}, NextStep.BUILDING),
    ],
)
def test_the_next_step_comes_only_from_facts(changes: dict[str, Any], expected: NextStep) -> None:
    result = project_status(facts(**changes))
    assert result.next_step is expected
    approved = result.constitution is ConstitutionState.APPROVED
    assert result.stage is (ProjectStage.DEVELOPMENT if approved else ProjectStage.ONBOARDING)


def test_markers_inside_comments_do_not_count() -> None:
    assert has_marker(TEMPLATE) and has_marker(b"## [SECTION_2_NAME]\n")
    assert not has_marker(b"# Demo\n<!-- troque [PROJECT_NAME] -->\nUse `x[0]` e [link](a).\n")
