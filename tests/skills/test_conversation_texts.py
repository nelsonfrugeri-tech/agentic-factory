"""Spec 004, etapa 7: os textos da conversa (builder-factory, architect-factory e suas skills) seguem o desenho."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2] / "team-factory"
BUILDER = KIT / "agents" / "builder-factory.md"
ARCHITECT = KIT / "agents" / "architect-factory.md"
SKILLS = ("kickoff", "build", "study", "discovery")
TEXTS = [BUILDER, ARCHITECT] + [KIT / "skills" / name / "SKILL.md" for name in SKILLS]
# As 17 tools do desenho (scratchpad design-stage6, tabela 1).
TOOLS = {
    "project_status", "start_git", "adopt_spec_kit", "map_project", "sign_constitution", "start_feature",
    "check_plan", "review_spec", "confirm_plan", "run_status", "decide", "control_run", "talk_to_agent",
    "security_report", "search_history", "enable_history", "diagnose",
}  # fmt: skip
GONE = ("start_discovery", "prepare_project", "AGENTS.md", "do the critique yourself", "names this skill")
# Comando da factory na boca da pessoa: B-32. `factory/` (branch) e `factory.run` não são comando.
FACTORY_COMMAND = re.compile(r"`factory\s+[a-z-]+|\bfactory (install|doctor|mcp|setup|update|uninstall|status)\b")


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


@pytest.mark.parametrize("path", TEXTS, ids=lambda p: p.stem if p.name != "SKILL.md" else p.parent.name)
def test_text_uses_only_the_tools_of_the_design_and_none_that_left(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert [word for word in GONE if word in text] == []
    named = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", text)) & (TOOLS | {"start_discovery", "prepare_project"})
    assert named <= TOOLS
    assert FACTORY_COMMAND.findall(text) == []


def test_the_builder_leads_four_modes_and_calls_the_architect_for_the_rest() -> None:
    text = _flat(BUILDER)
    assert "`project_status`" in text and "`next_step`" in text and "`wrong_state`" in text
    assert "Never pass `answer`" in text and "`merge_command`" in text
    assert "never commit it yourself" in text and "offer the history once" in text
    for mode in ("Study", "Research", "Refinement", "Spec", "Guardian"):
        assert mode in text


def test_the_architect_leaves_the_critique_to_review_spec_and_the_forms_to_the_builder() -> None:
    text = _flat(ARCHITECT)
    assert "`review_spec` runs another agent" in text and "Never approve your own spec" in text
    assert "Do not call `confirm_plan`, `start_feature`, `sign_constitution`" in text


def test_study_uses_the_map_as_an_index_and_cites_file_and_line() -> None:
    text = _flat(KIT / "skills" / "study" / "SKILL.md")
    assert "The map is an index" in text and "`file:line`" in text
    for command in ("outline", "def", "callers", "importers", "god-nodes", "cycles"):
        assert f"`{command}`" in text


def test_discovery_takes_the_python_variable_from_the_server_and_treats_its_absence_as_an_error() -> None:
    text = _flat(KIT / "skills" / "discovery" / "SKILL.md")
    assert "`SPECKIT_PYTHON_EXECUTABLE` set to `speckit_env`" in text
    assert "That is an error" in text and "block" not in text.lower()


def test_discovery_writes_the_commands_table_in_the_exact_format() -> None:
    text = (KIT / "skills" / "discovery" / "SKILL.md").read_text(encoding="utf-8")
    assert "| Uso | Comando | Precisa de |\n   |---|---|---|" in text
    assert "Nenhum." in text and "`### Riscos assumidos`" in text


def test_kickoff_covers_every_next_step_of_the_design() -> None:
    text = (KIT / "skills" / "kickoff" / "SKILL.md").read_text(encoding="utf-8")
    steps = {
        "start_git", "pick_branch", "adopt_spec_kit", "study", "write_constitution", "commit_constitution",
        "sign_constitution", "new_feature", "plan", "building",
    }  # fmt: skip
    assert {step for step in steps if f"| `{step}` |" in text} == steps
