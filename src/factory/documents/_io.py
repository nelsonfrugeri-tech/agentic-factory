"""Leitura de arquivo e de bloco YAML, com erro claro."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml

from factory.documents._reader import Reader, fail


def read_text(path: Path, how_to_fix: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise fail(path.name, "arquivo", f"não existe em {path}.", how_to_fix) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise fail(
            path.name, "arquivo", f"não foi possível ler ({exc}).", "confira a permissão e a codificação UTF-8."
        ) from exc


def parse_yaml(text: str, file: str) -> Mapping[str, object]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise fail(
            file, "YAML", f"o YAML é inválido ({exc}).", "corrija a sintaxe: recuo com espaços e `chave: valor`."
        ) from exc
    return Reader(file).mapping(data, "(raiz)")


def front_matter(text: str, file: str) -> str:
    """O bloco YAML entre as duas primeiras linhas `---`."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise fail(
            file,
            "bloco YAML",
            "o arquivo não começa com `---`.",
            "ponha o bloco YAML no topo, entre duas linhas `---`.",
        )
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index])
    raise fail(file, "bloco YAML", "falta a linha `---` que fecha o bloco.", "feche o bloco com `---`.")
