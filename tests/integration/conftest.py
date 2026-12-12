"""Deixa visíveis o mundo falso desta pasta e os programas falsos dos testes dos adaptadores."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "adapters"))
sys.path.insert(0, str(Path(__file__).parents[1] / "github"))
sys.path.insert(0, str(Path(__file__).parent))

from factory_world import World
from packaging_support import uv


@pytest.fixture
def world(factory_home: Path, tmp_path: Path) -> World:
    return World(tmp_path, factory_home)


@pytest.fixture(scope="session")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("dist")
    uv("build", "--wheel", "--quiet", "--out-dir", str(out))
    (built,) = out.glob("*.whl")
    return built
