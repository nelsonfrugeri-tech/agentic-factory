"""Roda git e gh sem shell, com tempo máximo e sem deixar processo para trás."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from factory.contracts import PermanentError


@dataclass(frozen=True, slots=True)
class Done:
    code: int | None  # None: tempo esgotado
    out: bytes
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def text(self) -> str:
        return self.out.decode("utf-8", "replace")


def run(argv: Sequence[str], env: Mapping[str, str], timeout_s: float, stdin: bytes = b"") -> Done:
    try:
        done = subprocess.run(argv, input=stdin, capture_output=True, env=dict(env), timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        return Done(None, b"", "tempo esgotado")
    except OSError as error:
        raise PermanentError(f"não consegui executar {argv[0]}: {error.strerror}") from error
    return Done(done.returncode, done.stdout, done.stderr.decode("utf-8", "replace").strip())
