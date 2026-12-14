"""Deixa visíveis o mundo falso desta pasta e os programas falsos dos testes dos adaptadores."""

from __future__ import annotations

import shutil
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "adapters"))
sys.path.insert(0, str(Path(__file__).parent))

from factory_world import World
from packaging_support import uv

OUTSIDE = {"gh", "curl", "wget", "ssh", "scp", "sftp"}  # o que um Mac pode ter, e o ciclo não pode usar


@pytest.fixture(scope="session")
def programs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """O básico do sistema em uma pasta só, sem o `gh` nem outro programa que fale com a rede."""
    folder = tmp_path_factory.mktemp("programs")
    for source in (Path("/usr/bin"), Path("/bin")):
        for path in source.iterdir():
            if path.name not in OUTSIDE and not (folder / path.name).is_symlink():
                (folder / path.name).symlink_to(path)
    return folder


@pytest.fixture
def offline(programs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sem `gh` no PATH, e qualquer conexão deste processo falha o teste."""

    def refuse(*args: object, **_: object) -> None:
        raise AssertionError(f"o ciclo tentou usar a rede: {args[-1]}")

    monkeypatch.setenv("PATH", str(programs))
    assert shutil.which("gh") is None and shutil.which("git") is not None
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, refuse, raising=False)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def world(factory_home: Path, tmp_path: Path, offline: None) -> World:
    return World(tmp_path, factory_home)


@pytest.fixture(scope="session")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("dist")
    uv("build", "--wheel", "--quiet", "--out-dir", str(out))
    (built,) = out.glob("*.whl")
    return built
