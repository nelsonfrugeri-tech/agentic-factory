"""Spec 004: os textos de agentes e skills falam da entrega local, e não de PR, CI, merge, deploy ou `factory.yml`."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from factory.verify.schema import review_schema

KIT = Path(__file__).resolve().parents[2] / "team-factory"
# `pr.diff` fica: é o nome do arquivo que o código grava na pasta do reviewer.
FLOW = re.compile(
    r"pull request|(?-i:\bPRs?\b)|(?-i:\bCI\b)|GitHub|factory\.yml|deploy|pr\.md|coverage\.json", re.IGNORECASE
)
ALLOWED_MERGE = ("Do not push, merge or touch", "Never push, tag or merge.", "run `git merge <sha>`")


def _texts() -> list[Path]:
    """Texto que o agente lê. Fora: SOURCES.md (origem), evals, scripts e testes."""
    agents = sorted((KIT / "agents").glob("*.md"))
    skills = sorted((KIT / "skills").glob("*/SKILL.md")) + sorted((KIT / "skills").glob("*/references/*.md"))
    return agents + skills


@pytest.mark.parametrize("path", _texts(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_text_has_no_github_flow_ci_deploy_or_factory_yml(path: Path) -> None:
    assert FLOW.findall(path.read_text(encoding="utf-8")) == []


def test_merge_appears_only_as_a_prohibition_or_as_the_one_allowed_case() -> None:
    lines = [
        f"{path.name}: {line.strip()}"
        for path in _texts()
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.search(r"\bmerge\b", line, re.IGNORECASE) and not any(ok in line for ok in ALLOWED_MERGE)
    ]
    assert lines == []


def test_developer_may_merge_only_the_base_sha_the_task_gives() -> None:
    text = " ".join((KIT / "agents" / "developer-factory.md").read_text(encoding="utf-8").split())
    assert "Never push, tag or merge." in text
    assert "when the task says the base conflicts, run `git merge <sha>` with the sha it gives" in text


@pytest.mark.parametrize("skill", ["review", "security-review"])
def test_verifier_skills_do_not_ask_for_the_field_pr(skill: str) -> None:
    text = (KIT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "`pr`" not in text and "`sha`" in text


def test_the_review_schema_has_no_pr_field() -> None:
    assert "pr" not in review_schema()["properties"]
    assert "pr" not in review_schema()["required"]


def test_commands_come_from_the_task_and_never_from_a_project_file_of_the_factory() -> None:
    tester = " ".join((KIT / "skills" / "acceptance-testing" / "SKILL.md").read_text(encoding="utf-8").split())
    assert "They come from the task" in tester and "Never invent a command" in tester
    developer = " ".join((KIT / "agents" / "developer-factory.md").read_text(encoding="utf-8").split())
    assert "Only they count as proof" in developer and "pick a language only to pass a check" in developer


def test_tester_reports_assumed_risks_with_the_three_outcomes() -> None:
    text = " ".join((KIT / "agents" / "tester-factory.md").read_text(encoding="utf-8").split())
    for word in ("`happened`", "`not_happened`", "`not_verified`"):
        assert word in text
