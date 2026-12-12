"""Chamada de programa, sem shell e com tempo máximo."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Done:
    ok: bool
    out: bytes
    error: str  # motivo curto; nunca a saída crua, que pode ter segredo

    @property
    def text(self) -> str:
        return self.out.decode("utf-8", "replace")


def run(
    argv: Sequence[str],
    timeout: float,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    stdin: bytes = b"",
) -> Done:
    """Nunca levanta: programa ausente, saída diferente de zero e demora voltam com ok=False."""
    program = Path(argv[0]).name
    try:
        result = subprocess.run(
            list(argv), capture_output=True, timeout=timeout, env=env, cwd=cwd, input=stdin, check=False
        )
    except subprocess.TimeoutExpired:
        return Done(False, b"", f"{program} não respondeu em {timeout:.0f} s")
    except OSError:
        return Done(False, b"", f"{program} não pôde ser executado")
    return Done(
        result.returncode == 0,
        result.stdout + result.stderr if result.returncode else result.stdout,
        "" if result.returncode == 0 else f"{program} terminou com código {result.returncode}",
    )
