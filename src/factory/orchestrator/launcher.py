"""Abre o executor em um processo separado, que sobrevive à conversa."""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from factory.contracts import Clock, InvalidContractError
from factory.orchestrator.folder import private_dir

START_S: Final = 10
_STEP_S: Final = 0.1
_RUN_ID: Final = re.compile(r"r-[0-9a-z-]+")


class ProcessLauncher:
    def __init__(self, home: Path, argv: Sequence[str], clock: Clock) -> None:
        self._home = home
        self._argv = tuple(argv)
        self._clock = clock
        self._children: dict[str, subprocess.Popen[bytes]] = {}

    def ensure_running(self, run_id: str) -> bool:
        """Quem prova que há um executor é a trava, e não o processo: o sistema a solta quando ele morre."""
        if not _RUN_ID.fullmatch(run_id):
            raise InvalidContractError("número de run inválido")
        folder = private_dir(self._home / "runs" / run_id)
        lock = folder / "executor.lock"
        if _held(lock):
            return True
        child = self._children.get(run_id)
        if child is None or child.poll() is not None:
            log = private_dir(folder / "logs") / "executor.log"
            with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") as output:
                child = subprocess.Popen(
                    [*self._argv, run_id],
                    cwd=self._home,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=output,
                    start_new_session=True,
                )
            self._children[run_id] = child
        deadline = self._clock.monotonic_ms() + START_S * 1000
        while self._clock.monotonic_ms() < deadline:
            if _held(lock):
                return True
            if child.poll() is not None:
                return _held(lock)  # saiu na hora: não havia trabalho, ou outro executor chegou antes
            self._clock.sleep(_STEP_S)
        return False


def _held(lock: Path) -> bool:
    try:
        descriptor = os.open(lock, os.O_RDWR | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(descriptor)
    return False
