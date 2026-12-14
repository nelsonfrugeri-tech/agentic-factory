from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.git.git_samples import Repo, commit, create, git

RUN = "r-20261214-abc123"
TRICKS = {
    "commit.gpgSign": "true",
    "merge.verifySignatures": "true",
    "merge.ff": "only",
    "merge.autoStash": "true",
    "rerere.enabled": "true",
    "log.showSignature": "true",
    "core.splitIndex": "true",
    "i18n.commitEncoding": "ISO-8859-1",
    "diff.noprefix": "true",
    "diff.context": "0",
}


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return create(tmp_path / "pessoa")


@dataclass
class Busy(Repo):
    """A pessoa no meio do trabalho dela: mudança, stage, arquivo solto, stash, hooks e configuração própria."""

    build: Path  # worktree do run, com um commit a mais que a base
    aux: Path  # worktree de um verificador
    ahead: str  # a base andou
    clash: str  # a base andou, em conflito com o run
    trap: Path  # existe se algo configurado pela pessoa rodou


@pytest.fixture(params=["na main", "HEAD solto"])
def busy(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Busy:
    made = create(tmp_path / "pessoa")
    root = made.root
    made.base = commit(root, {"dois.py": "x\n", "igual.py": "x\n", ".gitignore": "*.log\n"})
    build = made.worktree(RUN, made.base)
    commit(build, {"app.py": "do run\n"})
    aux = made.worktree(f"{RUN}-test-1-1", made.base)
    ahead = loose_commit(root, made.base, "novo.py", "n\n")
    clash = loose_commit(root, made.base, "app.py", "da base\n")

    (root / "app.py").write_text("guardado\n")
    git(root, "stash", "push", "--quiet")
    if request.param == "HEAD solto":
        git(root, "checkout", "--quiet", "--detach")
    (root / "staged.py").write_text("no índice\n")
    (root / "dois.py").write_text("no índice\n")
    git(root, "add", "staged.py", "dois.py")
    (root / "dois.py").write_text("e na pasta\n")
    (root / "app.py").write_text("sem commit\n")
    (root / "solto.txt").write_text("não rastreado\n")
    (root / "saida.log").write_text("ignorado\n")
    os.utime(root / "igual.py", (1, 1))  # um `git status` comum regravaria o índice por causa disto

    trap = tmp_path / "rodou"
    program = tmp_path / "armadilha"
    program.write_text(f"#!/bin/sh\ntouch {trap}\nexit 1\n")
    program.chmod(0o755)
    hooks = tmp_path / "template" / "hooks"
    hooks.mkdir(parents=True)
    for folder in (hooks, root / ".git" / "hooks"):
        folder.mkdir(exist_ok=True)
        for name in ("pre-commit", "commit-msg", "post-commit", "post-checkout", "post-merge", "reference-transaction"):
            (folder / name).unlink(missing_ok=True)
            (folder / name).symlink_to(program)
    for key, value in {**TRICKS, "gpg.program": str(program)}.items():
        git(root, "config", key, value)
    home = tmp_path / "home"
    home.mkdir()
    for key, value in {
        "commit.gpgSign": "true",
        "gpg.program": str(program),
        "core.hooksPath": str(hooks),
        "init.templateDir": str(hooks.parent),
        "init.defaultBranch": "estranha",
        "user.email": "pessoa@example.org",
    }.items():
        git(root, "config", "--file", str(home / ".gitconfig"), key, value)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(hooks.parent))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "outro.git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(root / ".git" / "index"))
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "pessoa@example.org")
    trap.unlink(missing_ok=True)
    return Busy(root, made.base, build, aux, ahead, clash, trap)


def loose_commit(root: Path, parent: str, name: str, content: str) -> str:
    """Um commit sem branch, montado sem mexer na pasta da pessoa."""
    blob = git(root, "hash-object", "-w", "--stdin", stdin=content)
    rows = [row for row in git(root, "ls-tree", parent).splitlines() if not row.endswith(f"\t{name}")]
    tree = git(root, "mktree", stdin="\n".join([*rows, f"100644 blob {blob}\t{name}"]) + "\n")
    return git(root, "commit-tree", tree, "-p", parent, "-m", name)
