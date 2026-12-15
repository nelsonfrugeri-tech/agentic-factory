"""Fixtures dos verificadores. O `verify_support` fica ao lado: `--import-mode=importlib` não importa vizinhos."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.append(str(Path(__file__).parents[1] / "registry"))  # registry_samples, para gravar o veredito de verdade

from verify_support import FakeRedactor, OutWorld, World


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path).build()


@pytest.fixture
def redactor() -> FakeRedactor:
    return FakeRedactor()


@pytest.fixture
def real_git_repo(tmp_path: Path) -> tuple[Path, str]:
    """Repositório git local descartável com um commit. Devolve a pasta e o SHA."""
    repo = tmp_path / "wt"
    repo.mkdir()
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
    }
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *ident, "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True
        )
        return done.stdout.strip()

    git("init", "-q")
    (repo / "app.py").write_text("print('ok')\n")
    git("add", "app.py")
    git("commit", "-q", "-m", "init")
    return repo, git("rev-parse", "HEAD")


@pytest.fixture
def tester_world(world: World) -> OutWorld:
    tw = OutWorld(world)
    tw.save()
    return tw
