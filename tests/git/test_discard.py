"""Apagar só o que a factory criou para um verificador. A branch do run nunca sai por aqui."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from factory.contracts import PermanentError
from factory.git import GitWorkspace
from tests.git.conftest import RUN
from tests.git.git_samples import Repo, git

AUX = f"{RUN}-test-1-1"


@pytest.fixture
def aux(repo: Repo) -> Path:
    return repo.worktree(AUX, repo.base)


def test_the_folder_and_the_branch_leave_even_with_leftovers(repo: Repo, aux: Path) -> None:
    (aux / "app.py").write_text("o tester mexeu")
    (aux / ".venv").mkdir()
    (aux / ".venv" / "x").write_text("sobra")
    space = GitWorkspace()
    for _ in range(2):  # repetir depois de uma queda não é erro
        space.discard_worktree(repo.root, aux, f"factory/{AUX}")
        assert not aux.exists() and space.branch_head(repo.root, f"factory/{AUX}") is None
    assert str(aux) not in git(repo.root, "worktree", "list")
    assert space.branch_head(repo.root, "main") == repo.base


def test_folder_already_deleted_by_hand(repo: Repo, aux: Path) -> None:
    shutil.rmtree(aux)
    GitWorkspace().discard_worktree(repo.root, aux, f"factory/{AUX}")
    assert GitWorkspace().branch_head(repo.root, f"factory/{AUX}") is None
    assert str(aux) not in git(repo.root, "worktree", "list")


@pytest.mark.parametrize(
    "name",
    ["main", "minha", f"factory/{RUN}", f"factory/{RUN}-", "factory/setup-0123456789ab", f"factory/x/{AUX}", AUX, ""],
)
def test_any_other_branch_is_refused(repo: Repo, tmp_path: Path, name: str) -> None:
    place = tmp_path / "wt"
    if name not in ("main", ""):
        git(repo.root, "worktree", "add", "--quiet", "-b", name, str(place), repo.base)
    before = git(repo.root, "for-each-ref")
    with pytest.raises(PermanentError, match="auxiliar"):
        GitWorkspace().discard_worktree(repo.root, place, name)
    assert git(repo.root, "for-each-ref") == before


def test_the_folder_must_be_the_worktree_of_that_branch(repo: Repo, aux: Path) -> None:
    run = repo.worktree(RUN, repo.base)
    before = git(repo.root, "for-each-ref")
    for place in (run, repo.root, repo.root.parent / "solta"):
        with pytest.raises(PermanentError, match="nada foi apagado"):
            GitWorkspace().discard_worktree(repo.root, place, f"factory/{AUX}")
    assert run.is_dir() and aux.is_dir() and git(repo.root, "for-each-ref") == before


def test_a_folder_git_does_not_know_is_not_deleted(repo: Repo, tmp_path: Path) -> None:
    other = tmp_path / "da pessoa"
    other.mkdir()
    (other / "nota.txt").write_text("x")
    GitWorkspace().discard_worktree(repo.root, other, f"factory/{AUX}")
    assert (other / "nota.txt").read_text() == "x"
