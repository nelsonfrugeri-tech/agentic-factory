"""Spec 004, etapa 1: os nomes antigos não voltam, e um nome parecido não troca o papel de um agente."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from factory.adapters.claude_config import _MAIN_AGENTS
from factory.contracts import AgentRole
from factory.setup.conversation import AGENTS

ROOT = Path(__file__).parents[2]
OLD = re.compile(r"agent[-_ ]kit|spec[-_]kit[-_]preset|discoverer", re.IGNORECASE)
HISTORY = ("specs/", "docs/decisions.md")  # o que já foi aprovado ou decidido não é reescrito
# A atribuição da licença cita o nome que o arquivo tem em outro projeto, o oh-my-harness.
ORIGIN = ("team-factory/skills/SOURCES.md", "`discoverer` (workflow)")
SPECIALISTS = {"architect", "software-engineer", "ai-engineer", "sre", "tech-manager"}


def test_no_old_name_comes_back() -> None:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    found = []
    for name in filter(None, listed.split("\0")):
        path = ROOT / name
        if name.startswith(HISTORY) or not path.is_file() or path == Path(__file__):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = [name, *(text.replace(ORIGIN[1], "") if name == ORIGIN[0] else text).splitlines()]
        found += [f"{name}:{number}: {line.strip()}" for number, line in enumerate(lines) if OLD.search(line)]
    assert found == []


def test_every_role_and_the_conversation_agents_have_a_file_with_their_own_name() -> None:
    files = {path.stem for path in (ROOT / "team-factory" / "agents").glob("*.md")}
    assert files == {*AGENTS, *AgentRole} | SPECIALISTS


def test_the_architect_is_a_specialist_and_the_architect_factory_is_not() -> None:
    assert AGENTS == ("builder-factory", "architect-factory")
    assert {*AGENTS, *AgentRole} == _MAIN_AGENTS
    assert not _MAIN_AGENTS & SPECIALISTS
