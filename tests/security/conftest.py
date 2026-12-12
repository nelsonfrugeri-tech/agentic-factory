"""Fixtures. Os ajudantes ficam em security_project.py: `conftest` é nome repetido entre as pastas de teste."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from security_project import Project

from factory.contracts import Scenario, ScenarioKind


@pytest.fixture
def project(tmp_path: Path) -> Project:
    repo = tmp_path / "repo"
    repo.mkdir()
    made = Project(tmp_path, repo)
    made.git("init", "--quiet", "--initial-branch=main")
    made.base = made.commit({"app/core.py": "def add(a, b):\n    return a + b\n", ".gitignore": ".factory-out/\n"})
    made.change({"app/core.py": "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"})
    return made


@pytest.fixture
def scenario() -> Scenario:
    return Scenario(
        "S-07", "AC-03", ScenarioKind.SECURITY, "Outro dono", "Pedir o item de outro.", "nega e sai com 3", 3
    )
