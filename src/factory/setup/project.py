"""Leitura do projeto da pessoa no commit da base. Só leitura: nada aqui grava no repositório dela."""

from __future__ import annotations

import os
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError
from factory.setup.commands import Done, run

_REGULAR: Final = {"100644", "100755"}
_LINK: Final = "120000"


def git(root: Path, *args: str) -> Done:
    """Sem hooks, sem pergunta de senha e sem buscar na rede o que faltar."""
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    safe = {"GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    argv = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-C", str(root), *args]
    return run(argv, timeout=60, env={**clean, **safe})


def repository_root(path: Path) -> Path:
    result = git(path, "rev-parse", "--show-toplevel")
    if not result.ok:
        raise PermanentError(f"{path} não é uma pasta de um repositório git.")
    return Path(result.text.rstrip("\n"))


# --------------------------------------------------------------------------- arquivos da base


@dataclass(frozen=True, slots=True)
class Tree:
    """Arquivos de um commit, lidos do banco do git. Mudança não commitada não entra."""

    root: Path
    entries: Mapping[str, tuple[str, str]]  # caminho -> (modo, blob)

    @staticmethod
    def load(root: Path, sha: str) -> Tree:
        result = git(root, "ls-tree", "-r", "-z", "--full-tree", sha)
        if not result.ok:
            raise PermanentError("Não consegui ler a branch base no repositório.")
        entries = {}
        for row in result.out.split(b"\0"):
            if row:
                meta, _, path = row.partition(b"\t")
                mode, _, blob = meta.decode().split(" ")
                entries[path.decode("utf-8", "surrogateescape")] = (mode, blob)
        return Tree(root, entries)

    def read(self, path: str) -> bytes | None:
        mode, blob = self.entries.get(path, ("", ""))
        if mode not in _REGULAR:
            return None
        result = git(self.root, "cat-file", "blob", blob)
        if not result.ok:
            raise PermanentError(f"Não consegui ler {path} no repositório. Rode `git fetch` e peça de novo.")
        return result.out

    def locate(self, path: str) -> str | None:
        """Segue os links simbólicos do repositório. None: o destino sai dele ou não pode receber o arquivo."""
        for _ in range(10):
            parts = path.split("/")
            for size in range(1, len(parts) + 1):
                prefix = "/".join(parts[:size])
                mode, blob = self.entries.get(prefix, ("", ""))
                if mode == _LINK:
                    link = git(self.root, "cat-file", "blob", blob).out.decode("utf-8", "surrogateescape")
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(prefix), link, *parts[size:]))
                    if link.startswith("/") or target.startswith("../") or target in ("..", ".") or not link:
                        return None
                    path = target
                    break
                if mode and size < len(parts):
                    return None  # há um arquivo, ou submódulo, no lugar da pasta
            else:
                blocked = any(item.startswith(f"{path}/") for item in self.entries)
                return None if blocked or self.entries.get(path, ("100644", ""))[0] not in _REGULAR else path
        return None
