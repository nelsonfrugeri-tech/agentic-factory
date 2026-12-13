"""Perguntas no terminal: texto, sim ou não, e lista com setas.

Ctrl-C levanta KeyboardInterrupt, e Ctrl-D ou terminal fechado, EOFError: nenhum dos dois vale como Enter. Onde as
setas não funcionam, a lista é respondida por número.
"""

from __future__ import annotations

import contextlib
import os
import re
import select
import shutil
import signal
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Final

try:
    import termios
except ImportError:  # sem termios, as listas são por número
    termios = None  # type: ignore[assignment]

_KEY: Final = re.compile(rb"\x1b[\[O][A-Z]|[\s\S]")
_UP: Final = (b"\x1b[A", b"\x1bOA")
_DOWN: Final = (b"\x1b[B", b"\x1bOB")
_ENTER: Final = (b"\r", b"\n")
_MARK: Final = "Setas movem, espaço marca, Enter continua"
_EMPTY: Final = "Marque pelo menos um."
_LOCKED: Final = "Essa opção ainda não pode ser marcada."


@dataclass(frozen=True, slots=True)
class Option:
    label: str
    locked: bool = False  # aparece, mas não pode ser marcada


def ask(question: str) -> str:
    """O que a pessoa escreveu. Tecla apertada antes da pergunta não vale como resposta."""
    terminal = termios is not None and sys.stdin.isatty()
    if terminal:
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    print(question, end="", flush=True)
    while terminal and not select.select([sys.stdin], [], [], 0.2)[0]:
        pass  # espera em passos: um Ctrl-C que chegue logo antes da leitura não fica sem resposta
    line = sys.stdin.readline()
    if not line.endswith("\n"):  # Ctrl-D, mesmo depois de escrever algo
        raise EOFError
    return line.strip()


def choose_many(options: Sequence[Option], marked: Sequence[int]) -> list[int]:
    """Posições marcadas, pelo menos uma."""
    chosen = set(marked)
    if not _has_arrows():
        return _many_by_number(options, chosen)
    with _keys() as keys:
        screen, at, hint = _Screen(), 0, _MARK
        while True:
            rows = [
                _row(position == at, f"[{'x' if position in chosen else ' '}] {option.label}")
                for position, option in enumerate(options)
            ]
            screen.draw([f"   {hint}", *rows])
            key, hint = next(keys), _MARK
            if key in _UP or key in _DOWN:
                at = (at + (1 if key in _DOWN else -1)) % len(options)
            elif key == b" " and options[at].locked:
                hint = _LOCKED
            elif key == b" ":
                chosen ^= {at}
            elif key in _ENTER and chosen:
                return sorted(chosen)
            elif key in _ENTER:
                hint = _EMPTY


def choose_one(options: Sequence[Option]) -> int:
    """A posição escolhida. A primeira é o padrão."""
    if not _has_arrows():
        return _one_by_number(options)
    with _keys() as keys:
        screen, at = _Screen(), 0
        while True:
            rows = [_row(position == at, option.label) for position, option in enumerate(options)]
            screen.draw(["   Setas movem, Enter escolhe", *rows])
            key = next(keys)
            if key in _UP or key in _DOWN:
                at = (at + (1 if key in _DOWN else -1)) % len(options)
            elif key in _ENTER:
                return at


# --------------------------------------------------------------------------- por número


def _many_by_number(options: Sequence[Option], chosen: set[int]) -> list[int]:
    while True:
        for number, option in enumerate(options, 1):
            print(f"   [{'x' if number - 1 in chosen else ' '}] {number}. {option.label}")
        answer = ask("   Número marca ou desmarca. Enter continua: ")
        if not answer and chosen:
            return sorted(chosen)
        position = _position(answer, options)
        if not answer:
            print(f"   {_EMPTY}")
        elif position is None or options[position].locked:
            print(f"   {_LOCKED}")
        else:
            chosen ^= {position}


def _one_by_number(options: Sequence[Option]) -> int:
    for number, option in enumerate(options, 1):
        print(f"   {number}. {option.label}")
    while True:
        position = _position(ask("   Número, ou Enter para 1: ") or "1", options)
        if position is not None:
            return position
        print(f"   Responda de 1 a {len(options)}.")


def _position(answer: str, options: Sequence[Option]) -> int | None:
    numbers = [str(number) for number in range(1, len(options) + 1)]
    return numbers.index(answer) if answer in numbers else None


# --------------------------------------------------------------------------- com setas


def _has_arrows() -> bool:
    if termios is None or os.environ.get("TERM", "dumb") == "dumb":
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        termios.tcgetattr(sys.stdin)
    except termios.error:
        return False
    return True


@contextlib.contextmanager
def _keys() -> Iterator[Iterator[bytes]]:
    """As teclas, uma a uma, sem esperar o Enter. Na saída, o terminal volta a ser como era, mesmo com erro."""
    terminal = sys.stdin.fileno()
    before = termios.tcgetattr(terminal)
    raw = termios.tcgetattr(terminal)
    # Sem ISIG, Ctrl-C e Ctrl-Z chegam como tecla: nenhum sinal encerra nem suspende com o terminal mudado.
    raw[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
    raw[6][termios.VMIN], raw[6][termios.VTIME] = 1, 0
    usual = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # encerrar também passa pelo finally
    try:
        termios.tcsetattr(terminal, termios.TCSAFLUSH, raw)
        sys.stdout.write("\x1b[?25l")  # esconde o cursor
        yield _read(terminal)
    finally:
        termios.tcsetattr(terminal, termios.TCSAFLUSH, before)
        signal.signal(signal.SIGTERM, usual)
        sys.stdout.write("\x1b[?25h")
        sys.stdout.flush()


def _read(terminal: int) -> Iterator[bytes]:
    while data := os.read(terminal, 64):
        for key in _KEY.findall(data):
            if key == b"\x03":
                raise KeyboardInterrupt
            if key == b"\x04":
                raise EOFError
            yield key
    raise EOFError


class _Screen:
    """Desenha as linhas no mesmo lugar. Nenhuma passa da largura, para a conta de linhas não errar."""

    def __init__(self) -> None:
        self._drawn = 0

    def draw(self, rows: Sequence[str]) -> None:
        width = max(shutil.get_terminal_size().columns - 1, 10)
        up = f"\x1b[{self._drawn}A" if self._drawn else ""
        sys.stdout.write(up + "".join(f"\r\x1b[2K{row[:width]}\n" for row in rows))
        sys.stdout.flush()
        self._drawn = len(rows)


def _row(current: bool, text: str) -> str:
    return f" {'>' if current else ' '} {text}"
