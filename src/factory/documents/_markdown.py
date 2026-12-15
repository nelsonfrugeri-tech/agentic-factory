"""Leitura mínima de Markdown: títulos, seções, tabelas e campos que ficaram vazios."""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6}) +(.+?) *$", re.MULTILINE)
_SEPARATOR = re.compile(r"^\|[-| :]+\|$")
_LINK = re.compile(r"\[[^\]\n]*\]\([^)\n]*\)")
_ALLOWED_BRACKETS = re.compile(r"\[( |x|X|P)\]")
_MARKERS = re.compile(r"NEEDS CLARIFICATION|TODO|TBD|XXX")


@dataclass(frozen=True, slots=True)
class Heading:
    level: int
    title: str
    body: str  # até o próximo título, de qualquer nível


def strip_code(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    return re.sub(r"`[^`\n]*`", "", text)


def split_headings(text: str) -> list[Heading]:
    clean = strip_code(text)
    found = list(_HEADING.finditer(clean))
    out = []
    for i, match in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(clean)
        out.append(Heading(len(match.group(1)), match.group(2), clean[match.end() : end]))
    return out


def titles(text: str, level: int) -> list[str]:
    return [h.title for h in split_headings(text) if h.level == level]


def section(text: str, level: int, title: str) -> str | None:
    """Corpo da seção, com as subseções, ou None se não existir."""
    heads = split_headings(text)
    for i, head in enumerate(heads):
        if head.level == level and head.title == title:
            body = head.body
            for later in heads[i + 1 :]:
                if later.level <= level:
                    break
                body += f"{'#' * later.level} {later.title}\n{later.body}"
            return body
    return None


def empty_sections(text: str) -> list[str]:
    heads = split_headings(text)
    empty = []
    for i, head in enumerate(heads):
        has_child = i + 1 < len(heads) and heads[i + 1].level > head.level
        if not head.body.strip() and not has_child:
            empty.append(head.title)
    return empty


def table_rows(body: str) -> list[list[str]]:
    """Linhas de tabela, sem a linha de separação. A primeira é o cabeçalho."""
    rows = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("|") and not _SEPARATOR.match(line):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def placeholders(text: str) -> list[str]:
    clean = _ALLOWED_BRACKETS.sub("", _LINK.sub("", strip_code(text)))
    return re.findall(r"\[[^\]\n]*\]", clean) + _MARKERS.findall(clean)


def empty_cells(text: str) -> list[str]:
    """Só o bloco de código sai: o texto entre crases numa célula é conteúdo, como o comando da tabela de comandos."""
    bad = []
    for row in table_rows(re.sub(r"```.*?```", "", text, flags=re.DOTALL)):
        if any(cell in ("", "[ ]") for cell in row):
            bad.append("| " + " | ".join(row) + " |")
    return bad


def number(cell: str) -> float | None:
    try:
        return float(cell.replace("*", "").replace(",", ".").strip())
    except ValueError:
        return None
