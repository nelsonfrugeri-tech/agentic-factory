"""Git local do worktree: sem rede, sem credencial e sem rodar nada que o repositório configure."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from factory.contracts import PermanentError, ShaPair, TransientError
from factory.github.project import locate_project
from factory.github.safe_git import IDENTITY, SafeGit, checked


class GitWorkspace:
    def __init__(self, git: str = "git") -> None:
        self._git = SafeGit(git)

    def locate_project(self, path: Path) -> tuple[Path, str]:
        return locate_project(self._git, path)

    def head(self, worktree: Path) -> str:
        return self._git.text(worktree, "rev-parse", "--verify", "HEAD").strip()

    def is_clean(self, worktree: Path, ignore: Sequence[str]) -> bool:
        listing = self._git.text(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
        prefixes = [name.rstrip("/") for name in ignore]
        for entry in filter(None, listing.split("\0")):
            path = entry[3:].rstrip("/")
            if not any(path == prefix or path.startswith(f"{prefix}/") for prefix in prefixes):
                return False
        return True

    def uncommitted(self, worktree: Path) -> Sequence[str]:
        """Só arquivos que o git já acompanha: o que não é rastreado não vai no push."""
        listing = self._git.text(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames")
        return [entry[3:] for entry in listing.split("\0") if entry]

    def file_at(self, worktree: Path, sha: str, name: str) -> bytes | None:
        """O arquivo como está no commit. None se ele não existe ali ou não é um arquivo comum."""
        entry = self._git.text(worktree, "ls-tree", "-z", "--full-tree", sha, "--", f":(literal){name}")
        mode, _, rest = entry.partition(" ")
        kind, _, rest = rest.partition(" ")
        if kind != "blob" or mode not in ("100644", "100755"):
            return None
        blob = rest.partition("\t")[0]
        return checked(self._git.run(worktree, "cat-file", "blob", blob), ("cat-file",)).out

    def changed_paths(self, worktree: Path, shas: ShaPair) -> Sequence[str]:
        listing = self._git.text(
            worktree, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", f"{shas.base}...{shas.head}", "--"
        )
        return [path for path in listing.split("\0") if path]

    def commit_frozen_spec(self, worktree: Path, files: Mapping[str, Path]) -> str:
        """Grava os documentos aprovados na branch. Se já estão lá, devolve o head atual."""
        for name, source in files.items():
            _write_inside(worktree, name, source.read_bytes())
        self._git.text(worktree, "add", "--force", "--", *files)
        same = self._git.run(worktree, "diff", "--cached", "--quiet", "HEAD", "--", *files)
        if not same.ok:
            message = "docs: freeze the approved spec"
            self._git.text(worktree, "commit", "--quiet", "--message", message, "--", *files, env=IDENTITY)
        return self.head(worktree)

    def merge_base_into(self, worktree: Path, base_sha: str) -> str | None:
        self._undo_merge(worktree)  # sobra de uma junção interrompida
        if not self._git.run(worktree, "cat-file", "-e", f"{base_sha}^{{commit}}").ok:
            raise PermanentError(f"o commit {base_sha[:12]} não está no repositório local")
        if self._git.run(worktree, "merge-base", "--is-ancestor", base_sha, "HEAD").ok:
            return self.head(worktree)
        merged = self._git.run(worktree, "merge", "--no-edit", "--quiet", base_sha, env=IDENTITY)
        if merged.code is None:
            self._undo_merge(worktree)
            raise TransientError("a junção com a base passou do tempo")
        if not merged.ok:
            self._undo_merge(worktree)
            return None
        return self.head(worktree)

    def _undo_merge(self, worktree: Path) -> None:
        if self._git.run(worktree, "rev-parse", "--quiet", "--verify", "MERGE_HEAD").ok:
            checked(self._git.run(worktree, "merge", "--abort"), ("merge",))


def _write_inside(root: Path, name: str, content: bytes) -> None:
    """Escreve sem seguir link: uma pasta trocada por link levaria o arquivo para fora do worktree."""
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or ".." in parts or ".git" in {part.lower() for part in parts}:
        raise PermanentError(f"caminho inválido: {name}")
    folder = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, dir_fd=folder)
            inner = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = inner
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        with os.fdopen(os.open(parts[-1], flags, 0o644, dir_fd=folder), "wb") as file:
            file.write(content)
    except OSError as error:
        raise PermanentError(f"não consegui gravar {name} no worktree: {error.strerror}") from error
    finally:
        os.close(folder)
