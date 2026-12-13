"""Fixtures comuns. HOME e FACTORY_HOME apontam para pasta temporária, e a pasta da pessoa nunca é tocada."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from factory.registry.database import Database
from factory.registry.executor import SqliteExecutorRegistry


@pytest.fixture(autouse=True)
def registry_closed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Os testes simulam quedas no mesmo processo. Sem fechar aqui, a suíte passa do limite de arquivos abertos."""
    opened: list[Any] = []
    for kind in (Database, SqliteExecutorRegistry):
        start = kind.__init__

        def remember(self: Any, *args: Any, start: Any = start) -> None:
            start(self, *args)
            opened.append(self)

        monkeypatch.setattr(kind, "__init__", remember)
    yield
    for item in opened:
        if isinstance(item, Database):
            item._connection.close()
        else:
            while item._locks:
                os.close(item._locks.popitem()[1])


@pytest.fixture
def factory_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Mac vazio: sem configuração de harness, sem credencial e sem variável da pessoa."""
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "CODEX", "GIT_", "GH_", "GITHUB_", "LANGFUSE", "FACTORY")):
            monkeypatch.delenv(name)
    home = tmp_path / "person"
    home.mkdir()
    factory = home / "agentic-factory"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FACTORY_HOME", str(factory))
    return factory
