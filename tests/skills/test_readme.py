"""M-09 para o team-factory: a página curta existe e nenhum agente ou skill a toma."""

from __future__ import annotations

import re
from pathlib import Path

from skill_standard import check_skill, privacy_problems

KIT = Path(__file__).resolve().parents[2] / "team-factory"
README = KIT / "README.md"


def test_readme_has_the_three_sections_in_at_most_fifteen_lines() -> None:
    text = README.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 15
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == ["O que é", "Onde fica", "Quem muda"]
    assert privacy_problems(README, text) == []


def test_readme_says_where_the_conversation_goes_and_who_opens_the_others() -> None:
    text = README.read_text(encoding="utf-8")
    assert "plugin" in text and "só a factory abre" in text


def test_readme_is_neither_an_agent_nor_a_skill() -> None:
    assert README.parent == KIT and not (KIT / "agents" / "README.md").exists()
    assert sorted(path.parent.name for path in KIT.glob("skills/*/README.md")) == []
    assert [path for path in (KIT / "skills").iterdir() if path.is_file() and path.suffix == ".md"] == [
        KIT / "skills" / "SOURCES.md"
    ]
    assert not (KIT / "skills" / "README.md").exists()
    assert check_skill(KIT) == [f"{KIT}: falta SKILL.md."]  # a pasta do kit não é uma skill
