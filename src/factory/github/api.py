"""Chamadas ao `gh api`: leitura repete com espera, escrita nunca é suposta."""

from __future__ import annotations

import json
import os
import random
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any, Final

from factory.contracts import FactoryError, PermanentError, Redactor, TransientError, UnknownOutcomeError
from factory.github.process import Done, run

TIMEOUT_S: Final = 60
READ_WAITS_S: Final = (0.5, 2.0)  # depois da última espera, a falha sobe e o run pausa
_STATUS: Final = re.compile(r"HTTP (\d{3})")


class NotFoundError(PermanentError):
    """O GitHub respondeu 404."""


class RefusedError(PermanentError):
    """O GitHub entendeu e recusou: 405, 409 ou 422."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class GhApi:
    def __init__(self, gh: str, redactor: Redactor) -> None:
        self._gh = gh
        self._redactor = redactor

    def get(self, endpoint: str) -> Any:
        return _json(self.read([endpoint]))

    def pages(self, endpoint: str, field: str | None = None) -> list[Any]:
        """Todas as páginas. `field` é a lista dentro de cada página, quando a resposta é um objeto."""
        pages = _json(self.read(["--paginate", "--slurp", endpoint]))
        return [item for page in pages for item in (page[field] if field else page)]

    def read(self, args: Sequence[str], timeout_s: float = TIMEOUT_S) -> bytes:
        deadline = time.monotonic() + timeout_s
        for wait in (*READ_WAITS_S, None):
            done = self.call(["api", *args], max(1.0, deadline - time.monotonic()))
            if done.ok:
                return done.out
            error = self._error(done, TransientError)
            if not isinstance(error, TransientError) or wait is None or time.monotonic() + wait >= deadline:
                raise error
            time.sleep(wait * random.uniform(0.5, 1.5))  # noqa: S311
        raise AssertionError("o último passo sempre devolve ou levanta")

    def write(self, method: str, endpoint: str, payload: Mapping[str, object]) -> Any:
        """O corpo vai pela entrada padrão: não aparece na lista de processos."""
        args = ["api", "--method", method, endpoint, "--input", "-"]
        done = self.call(args, TIMEOUT_S, json.dumps(payload).encode())
        if not done.ok:
            raise self._error(done, UnknownOutcomeError)
        return _json(done.out) if done.out.strip() else None

    def call(self, args: Sequence[str], timeout_s: float, stdin: bytes = b"") -> Done:
        return run([self._gh, *args], gh_env(), timeout_s, stdin)

    def _error(self, done: Done, otherwise: type[FactoryError]) -> FactoryError:
        detail = self._redactor.redact(done.err)[:300]
        found = _STATUS.search(done.err)
        status = int(found[1]) if found else None
        if status == 404:
            return NotFoundError(detail)
        if status == 429 or (status == 403 and "rate limit" in done.err.lower()):
            return TransientError(detail)  # recusado antes de agir, mesmo em escrita
        if status in (405, 409, 422):
            return RefusedError(status, detail)
        if status is not None and 400 <= status < 500:
            return PermanentError(detail)
        if "gh auth login" in done.err:
            return PermanentError("o gh não está conectado ao GitHub")
        return otherwise(f"o GitHub não respondeu: {detail}")


def gh_env() -> dict[str, str]:
    """O ambiente da pessoa, porque o login do gh está nele, sem nada que mude o git ou peça resposta."""
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return {**kept, "GH_PROMPT_DISABLED": "1", "GH_PAGER": "cat", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError as error:
        raise TransientError("o GitHub devolveu uma resposta ilegível") from error
