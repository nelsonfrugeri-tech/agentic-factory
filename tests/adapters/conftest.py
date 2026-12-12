"""Programas falsos por padrão. O que usa Claude Code, Orca ou Langfuse de verdade só roda com `pytest -m real`."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from adapter_lab import Lab, make_lab


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "real: usa Claude Code, Orca ou Langfuse de verdade; rode com -m real")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if "real" in str(config.getoption("markexpr")):
        return
    for item in items:
        if item.get_closest_marker("real"):
            item.add_marker(pytest.mark.skip(reason="teste real: rode com -m real"))


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    return make_lab(tmp_path)
