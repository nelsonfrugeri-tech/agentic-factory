"""Segredos vistos em uma conversa ou no código. Ficam só na memória: nada daqui é gravado."""

from __future__ import annotations

import base64
import re
from typing import Final
from urllib.parse import quote

from factory.contracts import Redactor

MASK: Final = "[segredo oculto]"
MIN_WORD: Final = 10  # só letras e menor que isto pode ser uma palavra comum, e não uma senha

# Formatos que são segredo em qualquer lugar.
_STRONG: Final = tuple(
    (kind, re.compile(pattern))
    for kind, pattern in (
        ("chave da AWS", r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
        ("token do GitHub", r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"),
        ("chave de API", r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}|AIza[A-Za-z0-9_-]{35}"),
        ("token de pacote", r"npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{32,}"),
        ("token do Slack", r"xox[abprs]-[A-Za-z0-9-]{10,}"),
        ("JWT", r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
        # Exige o corpo da chave: citar só a linha BEGIN não é segredo.
        ("chave privada", r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:\s|\\n)*[A-Za-z0-9+/=]{20}[^-]*"),
    )
)
# NOME_COM_SENHA = valor. O nome sozinho não prova nada: serve para esconder, e não para acusar.
_ASSIGNED: Final = re.compile(
    r"(?i)\b[A-Z0-9_.-]{0,40}(?:PASSWORD|PASSWD|SENHA|SECRET|TOKEN|API_?KEY)[A-Z0-9_]{0,40}[\"']?\s*[=:]\s*"
    r"(?:\"([^\"\n]{6,})\"|'([^'\n]{6,})'|([^\s'\",;()\[\]{}<>$]{6,}))"
)
_PLAIN_NAME: Final = re.compile(r"[A-Za-z_.]+")  # variável ou tipo, e não um valor


class Secrets:
    """`hide` esconde tudo o que parece segredo. `kinds` só acusa o que é, ou veio de um arquivo de credencial."""

    def __init__(self, redactor: Redactor) -> None:
        self._redactor = redactor
        self._known: set[str] = set()
        self._sensitive: set[str] = set()  # lidos de um arquivo de credencial
        self._forms: re.Pattern[str] | None = None  # todas as formas de _known, para esconder

    def learn(self, text: str, sensitive: bool = False) -> None:
        """`sensitive`: o texto veio de um arquivo de credencial."""
        before = len(self._known)
        for _, pattern in _STRONG:
            self._known.update(m.group(0) for m in pattern.finditer(text))
        for match in _ASSIGNED.finditer(text):
            value = next(group for group in match.groups() if group)
            if _PLAIN_NAME.fullmatch(value) and not (sensitive and len(value) >= MIN_WORD):
                continue
            self._known.add(value)
            if sensitive:
                self._sensitive.add(value)
        self._refresh(before)

    def learn_line(self, line: str) -> None:
        """Linha de código em que o scanner achou um segredo: todo texto entre aspas nela é tratado como segredo."""
        before = len(self._known)
        self._known.update(re.findall(r"[\"']([^\"'\s]{8,})[\"']", line))
        self._refresh(before)

    def merge(self, other: Secrets) -> None:
        before = len(self._known)
        self._known |= other._known
        self._sensitive |= other._sensitive
        self._refresh(before)

    def _refresh(self, before: int) -> None:
        if len(self._known) > before:
            longest_first = sorted({form for value in self._known for form in _forms(value)}, key=len, reverse=True)
            self._forms = re.compile("|".join(map(re.escape, longest_first)))

    def kinds(self, text: str) -> tuple[str, ...]:
        found = {kind for kind, pattern in _STRONG if pattern.search(text)}
        if any(form in text for value in self._sensitive for form in _forms(value)):
            found.add("valor lido de um arquivo de credencial")
        return tuple(sorted(found))

    def leaked(self, text: str) -> bool:
        """Há um valor secreto em um texto que deveria estar limpo?"""
        return bool(self.kinds(text)) or any(value in text for value in self._known)

    def hide(self, text: str) -> str:
        if self._forms is not None:
            text = self._forms.sub(MASK, text)
        for _, pattern in _STRONG:
            text = pattern.sub(MASK, text)
        return self._redactor.redact(text)


def _forms(value: str) -> tuple[str, ...]:
    """O valor e as formas em que ele costuma sair dentro de um endereço."""
    raw = value.encode()
    coded = base64.b64encode(raw).decode().rstrip("=")
    return value, quote(value, safe=""), coded, coded.translate(str.maketrans("+/", "-_")), raw.hex()
