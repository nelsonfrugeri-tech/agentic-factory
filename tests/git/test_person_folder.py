"""B-23: nenhuma operação muda a pasta de trabalho, o índice, HEAD, a base, a config, o reflog ou o stash."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import ShaPair
from factory.git import GitWorkspace
from tests.git.conftest import RUN, Busy, loose_commit
from tests.git.git_samples import git, picture

FILES = {"app.py": b"da factory\n", "pasta/novo.sh": b"#!/bin/sh\n"}


def _freeze(space: GitWorkspace, busy: Busy, out: Path) -> object:
    out.write_text("spec")
    return space.commit_frozen_spec(busy.build, {"specs/001-x/spec.md": out})


def _merge_over_leftovers(space: GitWorkspace, busy: Busy, _: Path) -> object:
    """Com `merge.autoStash`, a mudança que o developer esqueceu iria parar no stash da pessoa."""
    (busy.build / "dois.py").write_text("sem commit\n")
    return (space.merge_base_into(busy.build, loose_commit(busy.root, busy.base, "dois.py", "da base\n")),)


OPERATIONS: dict[str, Callable[[GitWorkspace, Busy, Path], object]] = {
    "locate_project": lambda space, busy, _: space.locate_project(busy.root),
    "head": lambda space, busy, _: space.head(busy.root),
    "is_clean": lambda space, busy, _: not space.is_clean(busy.root, ()),
    "uncommitted": lambda space, busy, _: space.uncommitted(busy.root),
    "file_at": lambda space, busy, _: space.file_at(busy.root, busy.base, "app.py"),
    "changed_paths": lambda space, busy, _: space.changed_paths(busy.root, ShaPair(busy.ahead, busy.base)),
    "branch_head": lambda space, busy, _: space.branch_head(busy.root, "main"),
    "current_branch": lambda space, busy, _: (space.current_branch(busy.root),),
    "snapshot": lambda space, busy, out: space.snapshot(busy.root, ShaPair(busy.ahead, busy.base), out),
    "commit_files": lambda space, busy, _: space.commit_files(busy.root, busy.base, FILES, "factory/setup-1", "m"),
    "commit_frozen_spec": _freeze,
    "merge_base_into": lambda space, busy, _: space.merge_base_into(busy.build, busy.ahead),
    "merge_base_into, conflito": lambda space, busy, _: (space.merge_base_into(busy.build, busy.clash),),
    "merge_base_into, sobra": _merge_over_leftovers,
    "discard_worktree": lambda space, busy, _: (
        space.discard_worktree(busy.root, busy.aux, f"factory/{RUN}-test-1-1"),
    ),
}


@pytest.mark.parametrize("name", OPERATIONS)
def test_nothing_of_the_person_changes(busy: Busy, tmp_path: Path, name: str) -> None:
    before = picture(busy.root)
    assert {".git/index", ".git/HEAD", ".git/config", ".git/logs/HEAD", ".git/refs/stash", "solto.txt"} <= set(before)
    assert OPERATIONS[name](GitWorkspace(), busy, tmp_path / "saida")
    assert picture(busy.root) == before
    assert not busy.trap.exists()  # nem hook, nem programa de assinatura


def test_the_merge_does_not_follow_the_settings_of_the_person(busy: Busy) -> None:
    """Com `merge.ff=only` ou `merge.verifySignatures`, uma junção possível parecia conflito."""
    merged = GitWorkspace().merge_base_into(busy.build, busy.ahead)
    assert merged is not None and git(busy.build, "show", f"{merged}:novo.py") == "n"


def test_commits_of_the_factory_do_not_carry_the_person(busy: Busy) -> None:
    sha = GitWorkspace().commit_files(busy.root, busy.base, FILES, "factory/setup-1", "Preparação")
    raw = git(busy.root, "cat-file", "commit", sha)
    assert "pessoa@example.org" not in raw and "gpgsig" not in raw and "encoding" not in raw
    assert "pessoa@example.org" not in (busy.root / ".git/logs/refs/heads/factory/setup-1").read_text()
