"""Esconde segredos por formato e por valor já visto."""

from __future__ import annotations

import json
import re
from typing import Final
from urllib.parse import quote, quote_plus

MASK: Final = "[segredo oculto]"
MIN_LEARNED: Final = 6  # abaixo disto, esconder o valor estragaria texto comum

_SECRET_WORD: Final = r"(?:PASSWORD|PASSWD|PWD|SENHA|SECRET|TOKEN|API[_-]?KEY|PRIVATE[_-]?KEY)"  # noqa: S105 - nomes, não valores
_SECRET_NAME: Final = rf"[A-Z0-9_.-]{{0,40}}{_SECRET_WORD}[A-Z0-9_.-]{{0,40}}"  # com teto, para não ficar lento
# O grupo "value", quando existe, é o segredo. Sem ele, o segredo é o trecho inteiro.
_PATTERNS: Final = tuple(
    re.compile(pattern)
    for pattern in (
        r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
        r"(?:AKIA|ASIA)[0-9A-Z]{16}",
        r"gh[pousr]_[A-Za-z0-9]{30,}",
        r"github_pat_[A-Za-z0-9_]{30,}",
        r"glpat-[A-Za-z0-9_-]{20,}",
        r"(?<![A-Za-z0-9])[spr]k[-_][A-Za-z0-9_-]{20,}",
        r"xox[abeoprs]-[A-Za-z0-9-]{10,}",
        r"AIza[A-Za-z0-9_-]{35}",
        r"npm_[A-Za-z0-9]{36}",
        r"pypi-[A-Za-z0-9_-]{32,}",
        r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
        r"(?i)\b(?:bearer|basic)\s+(?P<value>[A-Za-z0-9._~+/=-]{8,})",
        r"://[^\s/:@'\"]*:(?P<value>[^\s/@'\"]+)@",
        rf"(?i)\b{_SECRET_NAME}[\"']?\s*[=:]\s*(?P<value>\"[^\"\n]{{6,}}\"|'[^'\n]{{6,}}'|[^\s'\",;\[\]{{}}()]{{6,}})",
    )
)
_IDENTIFIER: Final = re.compile(r"[A-Za-z_.]+")
_COMMON: Final = frozenset({"string", "optional", "undefined", "required", "redacted", "example", "segredo", "oculto"})


class TextRedactor:
    """Repete a limpeza até nada mudar. Por isso, passar o texto de novo dá o mesmo resultado."""

    def __init__(self) -> None:
        self._values: set[str] = set()
        self._known: re.Pattern[str] | None = None

    def learn(self, text: str) -> None:
        """Aceita um valor secreto puro ou um texto que contém segredos, como um arquivo .env."""
        found = [_secret(match) for pattern in _PATTERNS for match in pattern.finditer(text)]
        value = text.strip()
        if not found and "\n" not in value:
            found = [value]
        for secret in found:
            self._remember(secret)

    def redact(self, text: str) -> str:
        while True:
            for part in text.split(MASK):
                self._learn_from_patterns(part)
            # O texto da máscara fica de fora: um valor aprendido nunca a altera.
            cleaned = MASK.join(self._clean(part) for part in text.split(MASK))
            if cleaned == text:
                return cleaned
            text = cleaned

    def _learn_from_patterns(self, text: str) -> None:
        for pattern in _PATTERNS:
            for match in pattern.finditer(text):
                # "token = ler_token()" some ali, mas o nome da função não vira segredo no resto do texto.
                if not _IDENTIFIER.fullmatch(match.groupdict().get("value") or ""):
                    self._remember(_secret(match))

    def _clean(self, text: str) -> str:
        if self._known is not None:
            text = self._known.sub(MASK, text)
        for pattern in _PATTERNS:
            # Cada troca pode criar uma máscara; o próximo padrão só olha o que sobrou fora dela.
            text = MASK.join(pattern.sub(_hide, part) for part in text.split(MASK))
        return text

    def _remember(self, secret: str) -> None:
        if len(secret) < MIN_LEARNED or secret.lower() in _COMMON or secret in MASK or secret in self._values:
            return
        self._values |= {secret, json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1]}
        self._values |= {quote(secret, safe=""), quote_plus(secret)}
        longest_first = sorted(self._values, key=len, reverse=True)
        self._known = re.compile("|".join(map(re.escape, longest_first)))


def _secret(match: re.Match[str]) -> str:
    value = match.groupdict().get("value") or match.group(0)
    return value[1:-1] if value[0] == value[-1] and value[0] in "'\"" else value


def _hide(match: re.Match[str]) -> str:
    return match.group(0).replace(_secret(match), MASK)
