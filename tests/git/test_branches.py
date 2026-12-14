"""Ler e criar branch no repositório da pessoa. Nenhuma branch que existe é movida."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from factory.contracts import PermanentError
from factory.git import GitWorkspace
from tests.git.git_samples import Repo, commit, git

BRANCH = "factory/setup-1"


def test_branch_head_reads_only_the_exact_local_branch(repo: Repo) -> None:
    space = GitWorkspace()
    git(repo.root, "branch", "factory/r-1")
    git(repo.root, "tag", "etiqueta")
    git(repo.root, "update-ref", "refs/remotes/origin/so-no-remoto", repo.base)
    assert space.branch_head(repo.root, "main") == space.branch_head(repo.root, "factory/r-1") == repo.base
    for name in ("factory", "etiqueta", "so-no-remoto", "origin/so-no-remoto", "Main", "mai*", "main~0", "HEAD", ""):
        assert space.branch_head(repo.root, name) is None, name


def test_a_folder_git_cannot_read_is_an_error_and_not_an_absent_branch(tmp_path: Path) -> None:
    with pytest.raises(PermanentError):
        GitWorkspace().branch_head(tmp_path, "main")
    with pytest.raises(PermanentError):
        GitWorkspace().current_branch(tmp_path)


def test_current_branch(repo: Repo) -> None:
    space = GitWorkspace()
    git(repo.root, "tag", "main")  # nome ambíguo: o git mostraria "heads/main"
    assert space.current_branch(repo.root) == "main"
    git(repo.root, "switch", "--quiet", "--create", "minha/ideia")
    assert space.current_branch(repo.root) == "minha/ideia"
    git(repo.root, "checkout", "--quiet", "--detach")
    assert space.current_branch(repo.root) is None
    git(repo.root, "switch", "--quiet", "--orphan", "vazia")
    assert space.current_branch(repo.root) == "vazia" and space.branch_head(repo.root, "vazia") is None


# --------------------------------------------------------------------------- commit_files


def test_the_commit_is_the_parent_plus_the_files(repo: Repo) -> None:
    (repo.root / "run.sh").write_text("#!/bin/sh\n")
    (repo.root / "run.sh").chmod(0o755)
    parent = commit(repo.root, {"fica.py": "f\n"})
    files = {"app.py": b"\xff\x00trocado", "run.sh": b"sem cabecalho\n", "a/novo.sh": b"#!/bin/sh\n", "ação.md": b"x"}
    sha = GitWorkspace().commit_files(repo.root, parent, files, BRANCH, "Prepara o projeto: ação")
    assert GitWorkspace().branch_head(repo.root, BRANCH) == sha
    assert git(repo.root, "rev-list", "--parents", "--max-count=1", sha) == f"{sha} {parent}"
    assert git(repo.root, "show", "--no-patch", "--format=%B", sha) == "Prepara o projeto: ação"
    listed = git(repo.root, "-c", "core.quotePath=false", "ls-tree", "-r", sha).splitlines()
    assert {row.split("\t")[1]: row.split(" ")[0] for row in listed} == {
        "a/novo.sh": "100755",
        "app.py": "100644",
        "ação.md": "100644",
        "fica.py": "100644",
        "run.sh": "100755",
    }
    for name, content in files.items():
        assert GitWorkspace().file_at(repo.root, sha, name) == content


def test_a_link_in_the_parent_becomes_a_common_file(repo: Repo) -> None:
    (repo.root / "AGENTS.md").symlink_to("/etc/hosts")
    parent = commit(repo.root, {})
    sha = GitWorkspace().commit_files(repo.root, parent, {"AGENTS.md": b"texto"}, BRANCH, "m")
    assert GitWorkspace().file_at(repo.root, sha, "AGENTS.md") == b"texto"


def test_filters_and_line_endings_of_the_repository_do_not_touch_the_bytes(repo: Repo) -> None:
    parent = commit(repo.root, {".gitattributes": "* text eol=crlf filter=x\n"})
    git(repo.root, "config", "filter.x.clean", "tr a-z A-Z")
    git(repo.root, "config", "core.autocrlf", "true")
    sha = GitWorkspace().commit_files(repo.root, parent, {"a.txt": b"um\r\ndois\n"}, BRANCH, "m")
    assert GitWorkspace().file_at(repo.root, sha, "a.txt") == b"um\r\ndois\n"


def test_the_same_request_is_the_same_commit(repo: Repo) -> None:
    """Uma queda depois de criar a branch não pode virar erro nem outra branch na repetição."""
    space = GitWorkspace()
    first = space.commit_files(repo.root, repo.base, {"a": b"1"}, BRANCH, "m")
    assert space.commit_files(repo.root, repo.base, {"a": b"1"}, BRANCH, "m") == first


def test_an_existing_branch_is_never_moved(repo: Repo) -> None:
    space = GitWorkspace()
    first = space.commit_files(repo.root, repo.base, {"a": b"1"}, BRANCH, "m")
    for parent in (repo.base, first):  # nem para um commit que só avançaria a branch
        with pytest.raises(PermanentError, match="já existe"):
            space.commit_files(repo.root, parent, {"a": b"2"}, BRANCH, "m")
    assert space.branch_head(repo.root, BRANCH) == first


@pytest.mark.parametrize("branch", ["main", "nova", "factory", "factory/", "factory/../main", "factory/a..b", "-d"])
def test_only_a_valid_branch_of_the_factory_is_created(repo: Repo, branch: str) -> None:
    before = git(repo.root, "for-each-ref")
    with pytest.raises(PermanentError):
        GitWorkspace().commit_files(repo.root, repo.base, {"a": b"1"}, branch, "m")
    assert git(repo.root, "for-each-ref") == before


INVALID = ["", ".", "/a", "../a", "a/../../b", ".git/config", "a/.GIT/x", "a//b", "a\0b"]


@pytest.mark.parametrize("name", [*INVALID, "app.py/arquivo-no-lugar-da-pasta", "src"])
def test_invalid_path_creates_no_branch(repo: Repo, name: str) -> None:
    parent = commit(repo.root, {"src/a.py": "a"})
    with pytest.raises(PermanentError):
        GitWorkspace().commit_files(repo.root, parent, {name: b"1"}, BRANCH, "m")
    assert GitWorkspace().branch_head(repo.root, BRANCH) is None


def test_a_branch_called_factory_is_explained(repo: Repo) -> None:
    git(repo.root, "branch", "factory")
    with pytest.raises(PermanentError, match="uma branch chamada `factory`"):
        GitWorkspace().commit_files(repo.root, repo.base, {"a": b"1"}, BRANCH, "m")
    assert GitWorkspace().branch_head(repo.root, "factory") == repo.base


def test_a_branch_born_in_the_last_moment_is_not_moved(repo: Repo, tmp_path: Path) -> None:
    """Outro processo cria a branch depois das leituras e antes da gravação."""
    other = git(repo.root, "commit-tree", f"{repo.base}^{{tree}}", "-p", repo.base, "-m", "de outro")
    slow = tmp_path / "git-lento"
    create = f'git -C "{repo.root}" branch {BRANCH} {other}'
    slow.write_text(f'#!/bin/sh\ncase "$*" in *" update-ref "*) {create};; esac\nexec git "$@"\n')
    slow.chmod(0o755)
    with pytest.raises(PermanentError, match="já existe"):
        GitWorkspace(str(slow)).commit_files(repo.root, repo.base, {"a": b"1"}, BRANCH, "m")
    assert GitWorkspace().branch_head(repo.root, BRANCH) == other


RACER = """
import sys, time
from pathlib import Path
from factory.contracts import PermanentError
from factory.git import GitWorkspace
root, base, go, branch, content = sys.argv[1:]
while not Path(go).exists():
    time.sleep(0.001)
try:
    print(GitWorkspace().commit_files(Path(root), base, {"a": content.encode()}, branch, "m"))
except PermanentError:
    print("recusado")
"""


def test_two_processes_at_once_and_only_one_creates(repo: Repo, tmp_path: Path) -> None:
    for number in range(4):
        go, branch = tmp_path / f"vai-{number}", f"factory/setup-{number}"
        command = [sys.executable, "-c", RACER, str(repo.root), repo.base, str(go), branch]
        racers = [subprocess.Popen([*command, who], stdout=subprocess.PIPE, text=True) for who in ("um", "dois")]
        go.touch()
        said = sorted(racer.communicate(timeout=60)[0].strip() for racer in racers)
        assert said == [GitWorkspace().branch_head(repo.root, branch), "recusado"]
