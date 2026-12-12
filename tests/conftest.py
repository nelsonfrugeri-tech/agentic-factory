"""Fixtures comuns. HOME e FACTORY_HOME apontam para pasta temporária, e a pasta da pessoa nunca é tocada."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture
def factory_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Mac vazio: sem configuração de harness, sem credencial e sem variável da pessoa."""
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "CODEX", "GIT_", "GH_", "GITHUB_", "LANGFUSE", "FACTORY")):
            monkeypatch.delenv(name)
    home = tmp_path / "person"
    home.mkdir()
    factory = home / ".agentic-factory"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FACTORY_HOME", str(factory))
    return factory
