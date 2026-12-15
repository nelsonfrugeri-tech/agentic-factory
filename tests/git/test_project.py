"""Qual é o projeto de uma pasta: os casos da tabela da seção 4 de docs/contracts.md, com git de verdade."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from factory.contracts import PermanentError
from factory.git import GitWorkspace
from tests.git.git_samples import IDENTITY, commit, git


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path.resolve() / "Projeto com espaço"
    folder.mkdir()
    git(folder, "init", "--quiet", "--initial-branch=main")
    return folder


def locate(path: Path) -> tuple[Path, str]:
    return GitWorkspace().locate_project(path)


def _dated(folder: Path, when: str, *args: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """Um commit raiz novo, com a data pedida, que nenhum outro commit conhece."""
    monkeypatch.setitem(IDENTITY, "GIT_COMMITTER_DATE", when)
    tree = git(folder, "hash-object", "-t", "tree", "-w", os.devnull)
    sha = git(folder, "commit-tree", tree, "-m", when)
    git(folder, "update-ref", *args, sha)
    return sha


def test_copia_principal(project: Path) -> None:
    root = commit(project, {"a.txt": "1"})
    commit(project, {"a.txt": "2"})
    assert locate(project) == (project, root)


def test_worktree_da_pessoa_e_o_mesmo_projeto(project: Path, tmp_path: Path) -> None:
    root = commit(project, {"a.txt": "1"})
    git(project, "worktree", "add", "--quiet", "-b", "outra", str(tmp_path / "wt"))
    assert locate(tmp_path / "wt") == (project, root)


def test_repositorio_sem_commit(project: Path) -> None:
    assert locate(project) == (project, "")


def test_com_mais_de_um_commit_raiz_vale_o_mais_antigo_de_todas_as_branches(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dated(project, "2026-01-02T00:00:00Z", "refs/heads/main", monkeypatch=monkeypatch)
    oldest = _dated(project, "2026-01-01T00:00:00Z", "refs/heads/site", monkeypatch=monkeypatch)
    _dated(project, "2026-01-03T00:00:00Z", "refs/heads/nova", monkeypatch=monkeypatch)
    git(project, "worktree", "add", "--quiet", str(tmp_path / "wt"), "nova")
    assert locate(project) == locate(tmp_path / "wt") == (project, oldest)


def test_raizes_com_a_mesma_data_desempatam_pelo_sha(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    when = "2026-01-01T00:00:00Z"
    monkeypatch.setitem(IDENTITY, "GIT_AUTHOR_NAME", "outra pessoa")
    first = _dated(project, when, "refs/heads/main", monkeypatch=monkeypatch)
    monkeypatch.setitem(IDENTITY, "GIT_AUTHOR_NAME", "mais uma")
    second = _dated(project, when, "refs/heads/b", monkeypatch=monkeypatch)
    assert first != second and locate(project)[1] == min(first, second)


def test_nome_da_pasta_com_outra_caixa_da_o_mesmo_caminho(project: Path) -> None:
    other = project.with_name(project.name.upper())
    if not other.exists():
        pytest.skip("este disco diferencia maiúsculas")
    assert locate(other)[0] == project


def test_subpasta_e_recusada_e_a_mensagem_diz_a_raiz(project: Path) -> None:
    commit(project, {"src/a.txt": "1"})
    with pytest.raises(PermanentError, match="subpasta") as refused:
        locate(project / "src")
    assert str(project) in str(refused.value)


def test_pasta_sem_git_e_recusada(tmp_path: Path) -> None:
    with pytest.raises(PermanentError, match="not a git repository"):
        locate(tmp_path)


@pytest.mark.parametrize("name", ["nu.git", "com-worktree/.git"])
def test_repositorio_bare_e_o_worktree_dele_sao_recusados(project: Path, tmp_path: Path, name: str) -> None:
    commit(project, {"a.txt": "1"})
    bare = tmp_path / name
    git(project, "clone", "--quiet", "--bare", str(project), str(bare))
    git(bare, "worktree", "add", "--quiet", "-b", "x", str(tmp_path / "wt"), "main")
    for path in (bare, tmp_path / "wt"):
        with pytest.raises(PermanentError, match="bare"):
            locate(path)


def test_submodulo_e_recusado(project: Path, tmp_path: Path) -> None:
    library = tmp_path / "lib"
    library.mkdir()
    git(library, "init", "--quiet", "--initial-branch=main")
    commit(library, {"l.txt": "1"})
    git(project, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(library), "lib")
    commit(project, {"a.txt": "1"})
    with pytest.raises(PermanentError, match="submódulo") as refused:
        locate(project / "lib")
    assert str(project) in str(refused.value)
    assert locate(project)[0] == project


@pytest.mark.parametrize("place", ["fora/dados", "fora/.git"])
def test_git_separado_e_recusado(tmp_path: Path, place: str) -> None:
    (tmp_path / "fora").mkdir()
    folder = tmp_path / "separado"
    git(tmp_path, "init", "--quiet", f"--separate-git-dir={tmp_path / place}", str(folder))
    with pytest.raises(PermanentError, match="fora da pasta"):
        locate(folder)
