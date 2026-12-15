from __future__ import annotations

from pathlib import Path

import pytest

from factory.contracts import PermanentError, ShaPair
from factory.git import GitWorkspace
from tests.git.git_samples import Repo, commit, git


@pytest.fixture
def tree(repo: Repo) -> Path:
    return repo.worktree("run-1", repo.base)


def test_worktree_limpo_ignora_so_o_pedido(repo: Repo, tree: Path) -> None:
    space = GitWorkspace()
    assert space.head(tree) == repo.base
    assert space.is_clean(tree, ())
    (tree / ".factory-out").mkdir()
    (tree / ".factory-out" / "r.json").write_text("{}")
    assert space.is_clean(tree, (".factory-out",))
    assert not space.is_clean(tree, ())
    (tree / ".factory-outro").write_text("x")
    assert not space.is_clean(tree, (".factory-out",))


def test_caminhos_alterados_com_renomeacao_e_acento(repo: Repo, tree: Path) -> None:
    git(tree, "mv", "app.py", "ação nova.py")
    sha = commit(tree, {"b.py": "b"})
    assert sorted(GitWorkspace().changed_paths(tree, ShaPair(sha, repo.base))) == ["app.py", "ação nova.py", "b.py"]


def test_spec_congelada_entra_uma_vez_e_nao_leva_o_resto(repo: Repo, tree: Path, tmp_path: Path) -> None:
    source = tmp_path / "spec.md"
    source.write_text("spec")
    (tree / "solto.py").write_text("não entra")
    space = GitWorkspace()
    first = space.commit_frozen_spec(tree, {"specs/003-x/spec.md": source})
    assert first != repo.base
    assert space.commit_frozen_spec(tree, {"specs/003-x/spec.md": source}) == first
    assert space.changed_paths(tree, ShaPair(first, repo.base)) == ["specs/003-x/spec.md"]


@pytest.mark.parametrize("name", ["../fora.md", "/abs.md", ".git/config", "link/spec.md", "arquivo-link"])
def test_spec_congelada_nao_sai_do_worktree(tree: Path, tmp_path: Path, name: str) -> None:
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "alvo").write_text("original")
    (tree / "link").symlink_to(outside)
    (tree / "arquivo-link").symlink_to(outside / "alvo")
    source = tmp_path / "spec.md"
    source.write_text("spec")
    with pytest.raises(PermanentError):
        GitWorkspace().commit_frozen_spec(tree, {name: source})
    assert [path.name for path in outside.iterdir()] == ["alvo"]
    assert (outside / "alvo").read_text() == "original"


def test_juntar_a_base(repo: Repo, tree: Path) -> None:
    space = GitWorkspace()
    mine = commit(tree, {"novo.py": "n"})
    base = commit(repo.root, {"base.py": "b"})
    merged = space.merge_base_into(tree, base)
    assert merged not in (None, mine, base)
    assert (tree / "base.py").exists() and (tree / "novo.py").exists()
    assert space.merge_base_into(tree, base) == merged


def test_conflito_desfaz_a_tentativa(repo: Repo, tree: Path) -> None:
    space = GitWorkspace()
    mine = commit(tree, {"app.py": "meu"})
    base = commit(repo.root, {"app.py": "dela"})
    assert space.merge_base_into(tree, base) is None
    assert space.head(tree) == mine and space.is_clean(tree, ())


def test_juncao_interrompida_e_refeita(repo: Repo, tree: Path) -> None:
    commit(tree, {"novo.py": "n"})
    base = commit(repo.root, {"base.py": "b"})
    git(tree, "merge", "--no-commit", "--no-ff", base)
    assert GitWorkspace().merge_base_into(tree, base) is not None
    assert GitWorkspace().is_clean(tree, ())


def test_commit_ausente_nao_vira_conflito(tree: Path) -> None:
    with pytest.raises(PermanentError, match="não está no repositório"):
        GitWorkspace().merge_base_into(tree, "f" * 40)


def test_nada_configurado_no_repositorio_executa(repo: Repo, tree: Path, tmp_path: Path) -> None:
    trap = tmp_path / "executou"
    command = f"touch {trap}; cat"
    for key in ("filter.x.clean", "filter.x.smudge", "filter.x.process", "merge.x.driver", "diff.x.textconv"):
        git(repo.root, "config", key, command)
    for key in ("diff.external", "core.fsmonitor", "gpg.program", "core.pager", "core.editor"):
        git(repo.root, "config", key, command)
    git(repo.root, "config", "filter.x.required", "true")
    git(repo.root, "config", "commit.gpgSign", "true")
    hooks = repo.root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("pre-commit", "post-commit", "commit-msg", "pre-merge-commit", "post-merge", "reference-transaction"):
        (hooks / name).write_text(f"#!/bin/sh\ntouch {trap}\n")
        (hooks / name).chmod(0o755)
    (repo.root / ".git" / "info").mkdir(exist_ok=True)
    (repo.root / ".git" / "info" / "attributes").write_text("* filter=x diff=x merge=x\n")
    trap.unlink(missing_ok=True)

    space = GitWorkspace()
    (tree / "app.py").write_text("um\ndois\nquatro\n")
    source = tmp_path / "spec.md"
    source.write_text("spec")
    sha = space.commit_frozen_spec(tree, {"app.py": source})
    space.is_clean(tree, ())
    space.changed_paths(tree, ShaPair(sha, repo.base))
    other = git(repo.root, "commit-tree", f"{repo.base}^{{tree}}", "-p", repo.base, "-m", "outra")
    trap.unlink(missing_ok=True)
    space.merge_base_into(tree, other)
    space.head(tree)
    assert not trap.exists()


def test_mudanca_rastreada_sem_commit_e_diferente_de_arquivo_solto(repo: Repo, tree: Path) -> None:
    space = GitWorkspace()
    (tree / "app.egg-info").mkdir()
    (tree / "app.egg-info" / "PKG-INFO").write_text("gerado")
    (tree / ".coverage").write_text("gerado")
    assert space.uncommitted(tree) == []
    (tree / "app.py").write_text("sem commit")
    assert space.uncommitted(tree) == ["app.py"]


def test_arquivo_lido_do_commit_e_nao_da_pasta(repo: Repo, tree: Path) -> None:
    sha = commit(tree, {"uv.lock": "do commit\n", "ação nova.lock": "x"})
    (tree / "uv.lock").write_text("da pasta")
    space = GitWorkspace()
    assert space.file_at(tree, sha, "uv.lock") == b"do commit\n"
    assert space.file_at(tree, sha, "ação nova.lock") == b"x"
    assert space.file_at(tree, sha, "nao-existe.lock") is None
    assert space.file_at(tree, sha, "*.lock") is None


def test_link_no_lugar_do_arquivo_nao_e_lido(repo: Repo, tree: Path) -> None:
    (tree / "uv.lock").symlink_to("/etc/hosts")
    git(tree, "add", "--all")
    git(tree, "commit", "--quiet", "--message", "link")
    assert GitWorkspace().file_at(tree, git(tree, "rev-parse", "HEAD"), "uv.lock") is None


def test_files_at_lists_every_tracked_path_of_the_commit_and_nothing_else(repo: Repo, tmp_path: Path) -> None:
    sha = commit(repo.root, {"src/ação.py": "x\n", "specs/001-a/spec.md": "s\n"})
    (repo.root / "solto.py").write_text("não rastreado\n")
    (repo.root / "link").symlink_to("app.py")
    git(repo.root, "add", "link")
    space = GitWorkspace()
    assert space.files_at(repo.root, sha) == ["app.py", "specs/001-a/spec.md", "src/ação.py"]
    assert space.files_at(repo.root, repo.base) == ["app.py"]
    assert "link" not in space.files_at(repo.root, sha)  # o índice não conta: só o commit


def test_juntar_recusa_branch_do_run_que_e_referencia_simbolica(repo: Repo, tmp_path: Path) -> None:
    """refs/heads/factory/<run> apontando para a main: juntar ali avançaria a branch da pessoa."""
    git(repo.root, "symbolic-ref", "refs/heads/factory/run-2", "refs/heads/main")
    tree = tmp_path / "run-2"
    git(repo.root, "worktree", "add", "--quiet", str(tree), "factory/run-2")
    base = git(repo.root, "commit-tree", f"{repo.base}^{{tree}}", "-p", repo.base, "-m", "outra")
    with pytest.raises(PermanentError, match="referência simbólica"):
        GitWorkspace().merge_base_into(tree, base)
    assert git(repo.root, "rev-parse", "refs/heads/main") == repo.base


def test_juntar_recusa_worktree_fora_de_uma_branch_da_factory(repo: Repo, tree: Path) -> None:
    git(tree, "checkout", "--quiet", "--detach")
    base = commit(repo.root, {"base.py": "b"})
    with pytest.raises(PermanentError, match="branch da factory"):
        GitWorkspace().merge_base_into(tree, base)
