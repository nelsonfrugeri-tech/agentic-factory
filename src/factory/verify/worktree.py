"""Confere o worktree do tester com git local, sem rede e sem credencial.

O tester escreve nesse worktree, então a configuração dele não é confiável: os comandos abaixo ignoram a configuração
global e do sistema e desligam `fsmonitor` e hooks. Resta um risco: um filtro `clean` gravado na configuração do
repositório roda no `git status`. Quem puder, injeta o `Workspace` do módulo github, que a T3 mantém.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from factory.verify.verdict import Invalid

GIT_TIMEOUT_S = 30


class WorktreeGit(Protocol):
    """O pedaço de `Workspace` que o verificador usa."""

    def head(self, worktree: Path) -> str: ...

    def is_clean(self, worktree: Path, ignore: Sequence[str]) -> bool: ...


class LocalGit:
    def head(self, worktree: Path) -> str:
        return _git(worktree, "rev-parse", "HEAD").strip()

    def is_clean(self, worktree: Path, ignore: Sequence[str]) -> bool:
        out = _git(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
        paths = [field[3:] for field in out.split("\0") if field]
        return all(any(path == p or path.startswith(f"{p}/") for p in ignore) for path in paths)


def _git(worktree: Path, *args: str) -> str:
    git = shutil.which("git")
    if git is None:
        raise Invalid("git indisponível: não dá para conferir o worktree")
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }
    cmd = [git, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", str(worktree), *args]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=GIT_TIMEOUT_S, env=env, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Invalid("git não respondeu ao conferir o worktree") from exc
    if done.returncode != 0:
        raise Invalid("git falhou ao conferir o worktree")
    return done.stdout
