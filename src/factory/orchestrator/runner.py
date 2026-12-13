"""Roda os comandos de entrega do `factory.yml` da base, depois do merge. Sem shell e sem credencial."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from factory.contracts import CommandResult
from factory.orchestrator.folder import private_dir

_KEPT: Final = (
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "SSL_CERT_FILE",
    "FACTORY_HOME",
    "CLAUDE_CONFIG_DIR",
)
_NOT_STARTED: Final = 127


class SubprocessRunner:
    def run(self, argv: Sequence[str], cwd: Path, log: Path, timeout_s: int) -> CommandResult:
        private_dir(log.parent)
        with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as output:
            try:
                process = subprocess.Popen(
                    list(argv),
                    cwd=cwd,
                    env=_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except (OSError, ValueError, IndexError) as error:
                output.write(f"o comando não abriu: {type(error).__name__}\n".encode())
                return CommandResult(_NOT_STARTED, log)
            try:
                return CommandResult(process.wait(timeout_s), log)
            except subprocess.TimeoutExpired:
                return CommandResult(None, log)
            finally:
                _end_group(process)


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """Encerra também o que o comando deixou rodando."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _environment() -> dict[str, str]:
    """Só o necessário: um token no ambiente de quem abriu a factory não chega ao comando do projeto."""
    env = {name: os.environ[name] for name in _KEPT if name in os.environ}
    local = str(Path.home() / ".local" / "bin")
    env["PATH"] = f"{os.environ.get('PATH', '/usr/bin:/bin')}:{local}"
    return env | {"GIT_TERMINAL_PROMPT": "0"}
