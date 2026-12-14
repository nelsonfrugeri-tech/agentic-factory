"""B-17: começar um repositório sem levar arquivo da pessoa."""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.contracts import PermanentError
from factory.git import GitWorkspace
from tests.git.conftest import Busy
from tests.git.git_samples import Repo, commit, git, picture

MESSAGE = "Início do projeto"


def test_a_folder_with_files_gets_an_empty_first_commit(tmp_path: Path) -> None:
    folder = tmp_path.resolve() / "pasta com espaço"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "a.py").write_text("meu")
    (folder / ".env").write_text("SEGREDO=1")
    before = {name: item for name, item in picture(folder).items() if not name.startswith(".git/")}
    space = GitWorkspace()
    sha = space.start_repository(folder, MESSAGE)
    assert space.branch_head(folder, "main") == space.head(folder) == sha and space.current_branch(folder) == "main"
    assert git(folder, "ls-tree", "-r", sha) == "" and git(folder, "log", "--format=%s") == MESSAGE
    assert git(folder, "status", "--porcelain", "--untracked-files=all").splitlines() == ["?? .env", "?? src/a.py"]
    assert {name: item for name, item in picture(folder).items() if not name.startswith(".git/")} == before
    assert space.locate_project(folder) == (folder, sha)


def test_repeating_changes_nothing(tmp_path: Path) -> None:
    space = GitWorkspace()
    sha = space.start_repository(tmp_path, MESSAGE)
    before = picture(tmp_path)
    assert space.start_repository(tmp_path, MESSAGE) == sha
    assert picture(tmp_path) == before


def test_a_project_with_commits_is_left_as_it_is(repo: Repo) -> None:
    before = picture(repo.root)
    assert GitWorkspace().start_repository(repo.root, MESSAGE) == repo.base
    assert picture(repo.root) == before


def test_files_already_staged_stay_staged_and_out_of_the_commit(tmp_path: Path) -> None:
    """A pessoa rodou `git init` e `git add`, e ainda não fez commit. O mesmo vale para uma queda no meio do início."""
    git(tmp_path, "init", "--quiet", "--initial-branch=minha")
    (tmp_path / "a.py").write_text("meu")
    git(tmp_path, "add", "a.py")
    index = (tmp_path / ".git" / "index").read_bytes()
    sha = GitWorkspace().start_repository(tmp_path, MESSAGE)
    assert git(tmp_path, "ls-tree", "-r", sha) == ""
    assert GitWorkspace().branch_head(tmp_path, "minha") == sha and GitWorkspace().branch_head(tmp_path, "main") is None
    assert (tmp_path / ".git" / "index").read_bytes() == index
    assert git(tmp_path, "status", "--porcelain") == "A  a.py"


@pytest.mark.parametrize("ignored", [False, True])
def test_inside_another_repository_it_explains_and_creates_nothing(repo: Repo, ignored: bool) -> None:
    inside = repo.root / "dentro"
    inside.mkdir()
    if ignored:
        commit(repo.root, {".gitignore": "dentro/\n"})
    before = picture(repo.root)
    with pytest.raises(PermanentError, match="subpasta") as refused:
        GitWorkspace().start_repository(inside, MESSAGE)
    assert str(repo.root.resolve()) in str(refused.value)
    assert list(inside.iterdir()) == [] and picture(repo.root) == before


def test_a_git_folder_that_git_does_not_accept_is_not_rewritten(tmp_path: Path) -> None:
    """Pode ser um repositório com defeito, e com o trabalho da pessoa dentro."""
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("dela")
    with pytest.raises(PermanentError, match=r"\.git"):
        GitWorkspace().start_repository(tmp_path, MESSAGE)
    assert [path.name for path in (tmp_path / ".git").iterdir()] == ["config"]


def test_missing_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(PermanentError):
        GitWorkspace().start_repository(tmp_path / "nao-existe", MESSAGE)


def test_the_settings_of_the_person_do_not_interfere(busy: Busy, tmp_path: Path) -> None:
    """Modelo com hooks, assinatura, nome de branch e variáveis GIT_* da conta dela."""
    folder = tmp_path / "nova"
    folder.mkdir()
    before = picture(busy.root)
    sha = GitWorkspace().start_repository(folder, MESSAGE)
    assert GitWorkspace().branch_head(folder, "main") == sha
    raw = git(folder, "cat-file", "commit", sha)
    assert "pessoa@example.org" not in raw and "gpgsig" not in raw
    hooks = folder / ".git" / "hooks"
    assert not hooks.exists() or all(path.suffix == ".sample" for path in hooks.iterdir())
    assert not busy.trap.exists() and picture(busy.root) == before
