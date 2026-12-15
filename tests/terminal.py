"""Um terminal de verdade para um processo filho, no Mac e no Linux."""

from __future__ import annotations

import os
import pty
import select
import signal
import sys
import termios
import time
from collections.abc import Callable, Sequence

TIMEOUT_S = 60
ENTER, SPACE, UP, DOWN, CTRL_C, CTRL_D = "\r", " ", "\x1b[A", "\x1b[B", "\x03", "\x04"


def talk(child: Callable[[], object], answers: Sequence[tuple[str, str]] = ()) -> tuple[int, str]:
    """Roda `child` em outro processo, com o terminal em 0, 1 e 2. Cada tecla espera o texto dela aparecer.

    Devolve o código de saída e tudo o que foi escrito.
    """
    process, terminal = pty.fork()
    if process == 0:
        code = 70
        signal.signal(signal.SIGINT, signal.SIG_DFL)  # quem chamou o pytest pode ter desligado o Ctrl-C
        try:
            result = child()
            code = result if isinstance(result, int) else 0
        finally:
            os._exit(code)
    waiting, seen, answered = list(answers), b"", 0
    end = time.monotonic() + TIMEOUT_S
    try:
        while time.monotonic() < end:
            if not select.select([terminal], [], [], 0.5)[0]:
                continue
            try:
                more = os.read(terminal, 4096)
            except OSError:  # no Linux, o fim do terminal é um erro
                break
            if not more:
                break
            seen += more
            while waiting and not waiting[0][1] and (at := seen.find(waiting[0][0].encode(), answered)) >= 0:
                answered = at + len(waiting.pop(0)[0].encode())  # só confere o texto, e o próximo já pode ter chegado
            if waiting and waiting[0][1] and waiting[0][0].encode() in seen[answered:]:
                answered, key = len(seen), waiting.pop(0)[1]
                if key == CTRL_C:
                    time.sleep(0.1)  # como uma pessoa: o `read` do sh perde o sinal que chega antes de ele começar
                os.write(terminal, key.encode())
        else:
            raise AssertionError(f"o terminal parou em:\n{seen.decode(errors='replace')}")
    finally:
        os.close(terminal)
        _, status = os.waitpid(process, 0)
    assert not waiting, f"não apareceu {waiting[0][0]!r} em:\n{seen.decode(errors='replace')}"
    return os.waitstatus_to_exitcode(status), seen.decode(errors="replace")


def in_python(run: Callable[[], int]) -> Callable[[], int]:
    """Para `child` em Python: usa o terminal novo, e sai com 99 se ele não voltar a ser como era."""

    def child() -> int:
        sys.stdin = os.fdopen(0, closefd=False, encoding="utf-8")
        sys.stdout = sys.stderr = os.fdopen(1, "w", buffering=1, closefd=False, encoding="utf-8")
        os.environ["TERM"] = "xterm-256color"
        signal.signal(signal.SIGINT, signal.default_int_handler)
        before, code = termios.tcgetattr(0), 70
        try:
            code = run()
        except SystemExit as stopped:
            code = int(stopped.code or 0)
        finally:
            sys.stdout.flush()
        return code if termios.tcgetattr(0) == before else 99

    return child
