from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import (
    AccessKind,
    AgentChoice,
    AgentRole,
    ExtraAccess,
    InvalidContractError,
    Limits,
    TeamBuild,
    TeamTask,
)
from factory.documents import load_team_build, render_team_build

Edit = Callable[[Path, str, str], None]


def _team() -> TeamBuild:
    choice = AgentChoice("claude-code", "sonnet", "high")
    return TeamBuild(
        schema=1,
        feature="003-listar-itens",
        access_version=2,
        extra_access=(ExtraAccess(AccessKind.REGISTRY, "registry.example.org", "a biblioteca só existe ali"),),
        stages={role: choice for role in AgentRole},
        tasks=(
            TeamTask("T1", ("software-engineer", "ai-engineer"), choice, "toca o registro: sem aspas", (5, 15, 40)),
            TeamTask("T2", ("architect",), AgentChoice("claude-code", "opus", "medium"), "contrato novo", (1, 2, 3)),
        ),
        limits=Limits(max_rounds=3, max_agent_minutes=200),
    )


def test_render_then_load_gives_the_same_team(tmp_path: Path) -> None:
    path = tmp_path / "team-build.md"
    path.write_text(render_team_build(_team(), "approved"), encoding="utf-8")
    assert load_team_build(path) == _team()
    assert "status: approved" in path.read_text(encoding="utf-8")


def test_render_refuses_a_status_that_is_not_text_of_the_file() -> None:
    with pytest.raises(InvalidContractError, match="status"):
        render_team_build(_team(), "done")


def test_limits_default_when_absent(feature: Path, edit: Edit) -> None:
    path = feature / "team-build.md"
    edit(path, "limits: {max_rounds: 5, max_agent_minutes: 510}\n", "")
    assert load_team_build(path).limits == Limits(5, 510)


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ("schema: 1", "schema: 2", "schema"),
        ("status: draft", "status: done", "status"),
        ("if_unavailable: stop_and_ask", "if_unavailable: go_on", "if_unavailable"),
        ("inherits: factory-defaults@3", "inherits: defaults", "access.inherits"),
        ("  advisor-factory: {harness: claude-code, model: sonnet, effort: high}\n", "", "stages.advisor-factory"),
        (
            "model: sonnet, effort: high}\n  reviewer",
            "model: session, effort: high}\n  reviewer",
            "stages.developer-factory.model",
        ),
        ("minutes: [5, 15, 40]", "minutes: [5, 15]", "tasks[T1].minutes"),
        ("minutes: [5, 15, 40]", "minutes: [40, 15, 5]", "tasks[T1].minutes"),
        ("minutes: [5, 15, 40]", "minutes: [5, 15, x]", "tasks[T1].minutes[2]"),
        ("why: mudança pequena e testável", "why: ''", "tasks[T1].why"),
        ("extra: []", "extra: [{kind: portal, target: a, reason: b}]", "access.extra[0].kind"),
        ("if_unavailable", "surprise: 1\nif_unavailable", "surprise"),
    ],
)
def test_invalid_team_names_file_field_and_fix(feature: Path, edit: Edit, old: str, new: str, field: str) -> None:
    path = feature / "team-build.md"
    edit(path, old, new)
    with pytest.raises(InvalidContractError) as error:
        load_team_build(path)
    message = str(error.value)
    assert "team-build.md" in message
    assert field in message
    assert "Como corrigir:" in message


def test_duplicate_task_id_is_refused(feature: Path, edit: Edit) -> None:
    path = feature / "team-build.md"
    edit(path, "id: T2", "id: T1")
    with pytest.raises(InvalidContractError, match="T1"):
        load_team_build(path)


@pytest.mark.parametrize("text", ["sem bloco", "---\nschema: 1\n", "---\n: : :\n---\n", "---\n- a\n---\n"])
def test_broken_block_is_refused(tmp_path: Path, text: str) -> None:
    path = tmp_path / "team-build.md"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(InvalidContractError, match=r"team-build\.md"):
        load_team_build(path)


def test_missing_file_says_how_to_fix(tmp_path: Path) -> None:
    with pytest.raises(InvalidContractError, match="Como corrigir"):
        load_team_build(tmp_path / "team-build.md")


def test_team_build_of_the_first_cycle_is_refused_in_runs(repo: Path) -> None:
    """C11: o arquivo da 002 usa `model: session` e não tem `stages`; o leitor recusa."""
    with pytest.raises(InvalidContractError):
        load_team_build(repo / "specs" / "002-primeiro-ciclo" / "team-build.md")
