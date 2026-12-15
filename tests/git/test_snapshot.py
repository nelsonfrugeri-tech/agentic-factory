"""A mudança como dado: só o que está nos commits, conferido antes de ir ao disco."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from factory.contracts import PermanentError, ShaPair
from factory.git import GitWorkspace
from tests.git.git_samples import Repo, commit, git


def test_diff_and_files_come_from_the_commits(repo: Repo, tmp_path: Path) -> None:
    tree = repo.worktree("r-1", repo.base)
    files: dict[str, str | None] = {"app.py": None, "src/novo.py": "x = 1\n", "ação.txt": "olá\n"}
    files[".claude/settings.json"] = "{}"
    head = commit(tree, files)
    ahead = commit(repo.root, {"so-na-base.py": "b"})
    (repo.root / "solto.py").write_text("da pasta")
    out = tmp_path / "x" / "mudanca"
    for _ in range(2):  # repetir refaz a pasta
        paths = GitWorkspace().snapshot(repo.root, ShaPair(head, ahead), out)
        assert sorted(paths) == sorted(files)
        (out / "sobra").touch()
    (out / "sobra").unlink()
    written = sorted(path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file())
    assert written == ["files/.claude/settings.json", "files/ação.txt", "files/src/novo.py", "pr.diff"]
    assert (out / "files/src/novo.py").read_text() == "x = 1\n"
    diff = (out / "pr.diff").read_text()
    assert "+x = 1" in diff and "b/ação.txt" in diff and "so-na-base" not in diff
    assert [path.name for path in out.parent.iterdir()] == [out.name]


def test_the_diff_does_not_depend_on_the_folder_or_the_settings(repo: Repo, tmp_path: Path) -> None:
    """Um `.gitattributes` sem commit, ou uma opção de exibição, esconderia linhas de quem revisa."""
    head = commit(repo.worktree("r-1", repo.base), {"app.py": "um\nDOIS\ntres\n"})
    GitWorkspace().snapshot(repo.root, ShaPair(head, repo.base), tmp_path / "antes")
    (repo.root / ".gitattributes").write_text("* -diff\n")
    for key, value in (("diff.noprefix", "true"), ("diff.context", "0"), ("color.ui", "always")):
        git(repo.root, "config", key, value)
    GitWorkspace().snapshot(repo.root, ShaPair(head, repo.base), tmp_path / "depois")
    diff = (tmp_path / "depois" / "pr.diff").read_text()
    assert diff == (tmp_path / "antes" / "pr.diff").read_text()
    assert "--- a/app.py\n+++ b/app.py\n" in diff and " um\n-dois\n+DOIS\n tres\n" in diff


def test_a_link_is_neither_followed_nor_created(repo: Repo, tmp_path: Path) -> None:
    tree = repo.worktree("r-1", repo.base)
    (tree / "link").symlink_to("/etc/hosts")
    (tree / "pasta").symlink_to("/etc")
    (tree / "a.sh").write_text("#!/bin/sh\n")
    (tree / "a.sh").chmod(0o755)
    GitWorkspace().snapshot(repo.root, ShaPair(commit(tree, {}), repo.base), tmp_path / "out")
    for name in ("link", "pasta"):
        copied = tmp_path / "out" / "files" / name
        assert copied.is_dir() and not copied.is_symlink() and list(copied.iterdir()) == []
    assert stat.S_IMODE((tmp_path / "out/files/a.sh").stat().st_mode) & 0o111 == 0


def test_missing_commit_leaves_the_old_copy(repo: Repo, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "pr.diff").write_text("antigo")
    with pytest.raises(PermanentError):
        GitWorkspace().snapshot(repo.root, ShaPair("f" * 40, repo.base), out)
    assert (out / "pr.diff").read_text() == "antigo"


def _hostile(repo: Repo, names: list[str]) -> str:
    """Commit montado sem o disco, porque o Mac não aceita alguns destes nomes."""
    blob = git(repo.root, "hash-object", "-w", "app.py")
    rows = "".join(f"100644 {blob}\t{name}\0" for name in names)
    env = {**os.environ, "GIT_INDEX_FILE": str(repo.root.parent / "index")}
    plumbing = ["git", "-C", str(repo.root), "-c", "core.protectHFS=false"]
    subprocess.run([*plumbing, "update-index", "-z", "--index-info"], input=rows.encode(), env=env, check=True)
    tree = subprocess.run([*plumbing, "write-tree"], capture_output=True, text=True, env=env, check=True).stdout
    return git(repo.root, "commit-tree", tree.strip(), "-p", repo.base, "-m", "hostil")


@pytest.mark.parametrize(
    "names",
    [
        ["a\nb.py"],
        ["a\\b.py"],
        ["a‮b.py"],
        ["Novo.py", "novo.py"],
        ["café.py", "café.py"],
        ["SRC/a.py", "src/b.py"],
        ["src", "SRC/b.py"],
        ["x" * 401],
    ],
)
def test_hostile_name_is_refused(repo: Repo, tmp_path: Path, names: list[str]) -> None:
    with pytest.raises(PermanentError):
        GitWorkspace().snapshot(repo.root, ShaPair(_hostile(repo, names), repo.base), tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("limit", "value"), [("MAX_FILES", 1), ("MAX_FILE_BYTES", 3), ("MAX_TOTAL_BYTES", 10)])
def test_change_that_is_too_big(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, value: int
) -> None:
    head = commit(repo.worktree("r-1", repo.base), {"a.py": "aaaa", "b.py": "bbbb"})
    monkeypatch.setattr(f"factory.git.snapshot.{limit}", value)
    with pytest.raises(PermanentError):
        GitWorkspace().snapshot(repo.root, ShaPair(head, repo.base), tmp_path / "out")
    assert not (tmp_path / "out").exists()
