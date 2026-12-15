"""Fixtures da T6: uma feature válida copiada para pasta temporária, e um harness fictício."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import HarnessInfo

FIXTURE = Path(__file__).parent / "fixtures" / "feature"
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def feature(tmp_path: Path) -> Path:
    target = tmp_path / "003-listar-itens"
    shutil.copytree(FIXTURE, target)
    return target


@pytest.fixture
def harness() -> HarnessInfo:
    return HarnessInfo(
        name="claude-code",
        version="1.0",
        available=True,
        logged_in=True,
        models=("sonnet", "opus"),
        efforts=("low", "medium", "high"),
        missing=(),
    )


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} não está em {path.name}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


@pytest.fixture
def edit() -> Callable[[Path, str, str], None]:
    """Troca a primeira ocorrência de um trecho; falha se o trecho não existe."""
    return _edit


@pytest.fixture
def repo() -> Path:
    return REPO
