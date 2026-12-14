"""AC-15 e AC-21: as skills e os agentes do repositório passam no validador."""

from __future__ import annotations

from pathlib import Path

import pytest
from skill_standard import check_agent, check_skill, privacy_problems

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "team-factory" / "skills"
AGENTS = REPO / "team-factory" / "agents"
OURS = {
    "developer-factory",
    "tester-factory",
    "deployer",
    "advisor-factory",
    "architect-factory",
    "architect",
    "software-engineer",
    "ai-engineer",
    "tech-manager",
    "sre",
}
SKILL_DIRS = sorted(p for p in SKILLS.iterdir() if p.is_dir())
AGENT_FILES = sorted(AGENTS.glob("*.md"))


@pytest.mark.parametrize("folder", SKILL_DIRS, ids=lambda p: p.name)
def test_skill_passes_the_standard(folder: Path) -> None:
    assert check_skill(folder) == []


@pytest.mark.parametrize("path", AGENT_FILES, ids=lambda p: p.stem)
def test_agent_has_the_neutral_format_and_no_fixed_model_or_harness(path: Path) -> None:
    assert check_agent(path, SKILLS, full=path.stem in OURS) == []


def test_all_ten_agents_of_this_delivery_exist() -> None:
    assert {p.stem for p in AGENT_FILES} >= OURS


def _scannable(path: Path) -> bool:
    text_file = path.is_file() and path.suffix in {".md", ".yml", ".yaml", ".json", ".py"}
    return text_file and "fixtures" not in path.parts and not path.name.startswith("test_")


def test_no_personal_path_or_secret_in_the_files_of_the_delivery() -> None:
    found: list[str] = []
    roots = [SKILLS, AGENTS, REPO / "spec-factory", REPO / "project-kit"]
    for root in roots:
        for path in sorted(root.rglob("*")):
            if _scannable(path):
                found += privacy_problems(path, path.read_text(encoding="utf-8"))
    assert found == []


def test_discovery_skill_is_loaded_by_name_and_does_not_depend_on_a_returned_guide() -> None:
    text = (SKILLS / "discovery" / "SKILL.md").read_text(encoding="utf-8")
    assert "names this skill in its answer" in text and "guide" not in text.lower()


def test_conversation_agent_can_work_without_specialists() -> None:
    text = (AGENTS / "architect-factory.md").read_text(encoding="utf-8")
    assert "can call a specialist" in text and "do the critique yourself and say so" in text
