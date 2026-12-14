"""Repositórios de verdade em pasta temporária, e uma foto de tudo o que é da pessoa."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

IDENTITY = {f"GIT_{who}_{key}": "t@example.invalid" for who in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")}
# O que a factory pode escrever no repositório da pessoa: objetos, a branch dela e o worktree dela.
OURS = ("objects/", "refs/heads/factory/", "logs/refs/heads/factory/", "worktrees/")


def git(folder: Path, *args: str, stdin: str | None = None) -> str:
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env = {**clean, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", **IDENTITY}
    command = ["git", "-C", str(folder), *args]
    done = subprocess.run(command, capture_output=True, text=True, env=env, input=stdin, check=False)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def commit(folder: Path, files: dict[str, str | None], message: str = "mudança") -> str:
    for name, content in files.items():
        path = folder / name
        if content is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--message", message)
    return git(folder, "rev-parse", "HEAD")


def loose_commit(root: Path, parent: str, name: str, content: str) -> str:
    """Um commit sem branch, montado sem mexer na pasta da pessoa."""
    blob = git(root, "hash-object", "-w", "--stdin", stdin=content)
    rows = [row for row in git(root, "ls-tree", parent).splitlines() if not row.endswith(f"\t{name}")]
    tree = git(root, "mktree", stdin="\n".join([*rows, f"100644 blob {blob}\t{name}"]) + "\n")
    return git(root, "commit-tree", tree, "-p", parent, "-m", name)


@dataclass
class Repo:
    root: Path  # a pasta da pessoa
    base: str

    def worktree(self, name: str, start: str) -> Path:
        path = self.root.parent / name
        git(self.root, "worktree", "add", "--quiet", "-b", f"factory/{name}", str(path), start)
        return path


def create(root: Path) -> Repo:
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    return Repo(root, commit(root, {"app.py": "um\ndois\ntres\n"}, "início"))


def picture(root: Path) -> dict[str, tuple[int, object]]:
    """Cada arquivo, byte a byte: a pasta, o índice, HEAD, refs, config, reflog, stash e hooks."""
    found: dict[str, tuple[int, object]] = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if name.startswith(tuple(f".git/{prefix}" for prefix in OURS)) or (path.is_dir() and not path.is_symlink()):
            continue
        found[name] = (path.lstat().st_mode, os.readlink(path) if path.is_symlink() else path.read_bytes())
    return found
