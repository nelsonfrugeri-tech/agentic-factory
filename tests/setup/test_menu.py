"""M-02 e M-13: a lista com setas, em um terminal de verdade, e por número onde as setas não funcionam."""

from __future__ import annotations

import os
import signal
from collections.abc import Callable

import pytest

from factory.setup import menu
from factory.setup.menu import Option, choose_many, choose_one
from tests.terminal import CTRL_C, CTRL_D, DOWN, ENTER, SPACE, UP, in_python, talk

HARNESSES = [Option("Claude Code"), Option("Codex", locked=True), Option("Outro")]


def many(*answers: tuple[str, str]) -> tuple[int, str]:
    """O código de saída é a soma de 2 elevado a cada posição marcada."""
    return talk(in_python(lambda: sum(2**at for at in choose_many(HARNESSES, [0]))), answers)


def test_enter_keeps_what_was_marked():
    code, seen = many(("continua", ENTER))
    assert code == 1
    assert "> [x] Claude Code" in seen and "  [ ] Codex" in seen


def test_arrows_and_space_mark_and_unmark():
    assert many(("continua", UP), ("> [ ] Outro", SPACE), ("> [x] Outro", ENTER))[0] == 1 + 4
    assert many(("continua", SPACE), ("> [ ] Claude", UP), ("> [ ] Outro", SPACE), ("> [x] Outro", ENTER))[0] == 4


def test_a_locked_option_is_never_marked():
    code, seen = many(("continua", DOWN), ("> [ ] Codex", SPACE), ("ainda não pode", ENTER))
    assert code == 1
    assert "[x] Codex" not in seen


def test_nothing_marked_does_not_continue():
    code, _ = many(("continua", SPACE), ("> [ ] Claude", ENTER), ("Marque pelo menos um", SPACE), ("[x] Cl", ENTER))
    assert code == 1


def test_one_choice_starts_at_the_default():
    options = [Option("Agora não"), Option("Sim")]
    assert talk(in_python(lambda: choose_one(options)), [("escolhe", ENTER)])[0] == 0
    assert talk(in_python(lambda: choose_one(options)), [("escolhe", DOWN), ("> Sim", ENTER)])[0] == 1


@pytest.mark.parametrize(("key", "error"), [(CTRL_C, KeyboardInterrupt), (CTRL_D, EOFError)])
def test_giving_up_is_never_enter_and_the_terminal_comes_back(key: str, error: type[BaseException]):
    def run() -> int:
        with pytest.raises(error):
            choose_many(HARNESSES, [0])
        return 5

    code, seen = talk(in_python(run), [("continua", key)])  # 99 seria o terminal mudado
    assert code == 5
    assert seen.endswith("\x1b[?25h")  # o cursor também volta


@pytest.mark.parametrize("failure", [signal.SIGTERM, None])
def test_any_other_end_also_returns_the_terminal(monkeypatch, failure: signal.Signals | None):
    def broken(self: object, rows: object) -> None:
        if failure:
            os.kill(os.getpid(), failure)
        raise SystemExit(7)

    monkeypatch.setattr(menu._Screen, "draw", broken)
    assert talk(in_python(lambda: choose_one(HARNESSES)))[0] == (143 if failure else 7)


def test_long_lines_never_break_the_drawing(monkeypatch):
    monkeypatch.setattr(menu.shutil, "get_terminal_size", lambda *_, **__: os.terminal_size((20, 24)))
    _, seen = talk(in_python(lambda: choose_one([Option("x" * 50), Option("y")])), [("> x", ENTER)])
    assert "x" * 16 in seen and "x" * 17 not in seen


# --------------------------------------------------------------------------- texto


@pytest.mark.parametrize("keys", [CTRL_D, f"s{CTRL_D}{CTRL_D}"])
def test_ctrl_d_is_not_enter_even_after_some_text(keys: str):
    def run() -> int:
        with pytest.raises(EOFError):
            menu.ask("Instalar? ")
        return 5

    assert talk(in_python(run), [("Instalar? ", keys)])[0] == 5


# --------------------------------------------------------------------------- por número


@pytest.mark.parametrize("term", ["dumb", None])
def test_without_arrows_the_answer_is_a_number(monkeypatch, term: str | None):
    def run() -> int:
        monkeypatch.setenv("TERM", term) if term else monkeypatch.delenv("TERM")
        return sum(2**at for at in choose_many(HARNESSES, [0]))

    code, seen = talk(in_python(run), [("continua: ", "3\r"), ("continua: ", ENTER)])
    assert code == 1 + 4
    assert "[x] 3. Outro" in seen
    assert "\x1b" not in seen


def test_by_number_locked_and_empty_ask_again(monkeypatch, answers: Callable[..., list[str]], capsys):
    monkeypatch.setattr(menu, "termios", None)
    asked = answers("2", "9", "1", "", "1", "")
    assert choose_many(HARNESSES, [0]) == [0]
    assert len(asked) == 6
    out = capsys.readouterr().out
    assert "[x] 2. Codex" not in out and "Marque pelo menos um" in out


def test_by_number_one_choice(answers: Callable[..., list[str]]):
    answers("")
    assert choose_one(HARNESSES) == 0
    answers("x", "3")
    assert choose_one(HARNESSES) == 2


@pytest.mark.parametrize("choose", [lambda: choose_many(HARNESSES, [0]), lambda: choose_one(HARNESSES)])
def test_by_number_the_end_of_the_input_is_not_enter(answers: Callable[..., list[str]], choose: Callable[[], object]):
    answers()
    with pytest.raises(EOFError):
        choose()
