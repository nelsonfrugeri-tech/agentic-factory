"""O lockfile que o `LockfileGuard` conferiu em `checking` não vai ao reviewer-factory.

A isenção vale só para o caminho exato que a tabela de pacotes confere na raiz (`ctx.lockfile`). Qualquer outro
lockfile é arquivo comum, com o mesmo limite de tamanho. Mandar o conteúdo conferido só gastaria contexto e travaria a
revisão quando o arquivo passasse do limite por arquivo.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

_HUNK: Final = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def is_lockfile(path: str, lockfile: str) -> bool:
    return bool(lockfile) and path == lockfile


def checked_by_code(paths: Sequence[str], lockfile: str) -> tuple[str, ...]:
    if lockfile and lockfile in paths:
        return (f"conteúdo de {lockfile}: conferido por código, não pelo reviewer-factory",)
    return ()


def strip_lockfiles(diff: bytes, lockfile: str) -> bytes:
    """Tira do diff a seção do lockfile conferido. As linhas de cada trecho são contadas pelo cabeçalho `@@`, então
    conteúdo que imita um cabeçalho de diff não abre nem fecha seção. Renomear de ou para o lockfile mantém a seção:
    o outro lado não foi conferido."""
    if not lockfile:
        return diff
    # Só `\n`, como o git. `splitlines` quebra também em form feed e outros, e isso abriria uma seção falsa.
    lines = re.findall(r"[^\n]*\n|[^\n]+", diff.decode("utf-8", errors="replace"))
    sections = _sections(lines)
    if not any(_is_lock_section(s, lockfile) for s in sections):
        return diff
    return "".join(line for s in sections if not _is_lock_section(s, lockfile) for line in s).encode()


def _sections(lines: list[str]) -> list[list[str]]:
    sections: list[list[str]] = [[]]
    git_open = False  # a seção atual abriu com `diff --git` e ainda não viu o `---`
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            sections.append([])
            git_open = True
        elif line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            if git_open:
                git_open = False
            else:
                sections.append([])
        sections[-1].append(line)
        i += 1
        if (m := _HUNK.match(line)) and len(sections) > 1:
            git_open = False
            take = _hunk_length(lines, i, int(m[1] or 1), int(m[2] or 1))
            sections[-1].extend(lines[i : i + take])
            i += take
    return sections


def _hunk_length(lines: list[str], start: int, old: int, new: int) -> int:
    i = start
    while i < len(lines) and (old > 0 or new > 0 or lines[i].startswith("\\")):
        c = lines[i][:1]
        if c in (" ", "\n", "\r"):
            old, new = old - 1, new - 1
        elif c == "-":
            old -= 1
        elif c == "+":
            new -= 1
        elif c != "\\":
            break
        i += 1
    return i - start


def _is_lock_section(section: list[str], lockfile: str) -> bool:
    sides = _section_sides(section)
    return sides is not None and all(side in (lockfile, None) for side in sides) and sides != (None, None)


def _section_sides(section: list[str]) -> tuple[str | None, str | None] | None:
    """(antes, depois) do arquivo da seção, com None para /dev/null. None quando o cabeçalho não diz."""
    header = [line.rstrip("\r\n").split("\t")[0] for line in section[:8] if not _HUNK.match(line)]
    old = next((h[4:] for h in header if h.startswith("--- ")), None) or _after(header, "rename from ")
    new = next((h[4:] for h in header if h.startswith("+++ ")), None) or _after(header, "rename to ")
    if old is None and new is None:
        return None
    if any(side is not None and side.startswith('"') for side in (old, new)):
        return None
    return _side(old, "a/"), _side(new, "b/")


def _after(header: list[str], prefix: str) -> str | None:
    return next((h[len(prefix) :] for h in header if h.startswith(prefix)), None)


def _side(path: str | None, prefix: str) -> str | None:
    if path is None or path == "/dev/null":
        return None
    return path.removeprefix(prefix)
