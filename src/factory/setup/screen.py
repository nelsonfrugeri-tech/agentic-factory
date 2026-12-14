"""A tela que o `curl` abre. É a única conversa da instalação com a pessoa; as frases ficam em texts.py."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from factory.assets import kit_problems
from factory.contracts import TEST_VERSION, CheckItem, FactoryError, PermanentError
from factory.setup import harnesses, texts
from factory.setup.checks import claude_program, machine_checks, needed_programs
from factory.setup.files import REINSTALL
from factory.setup.harnesses import CLAUDE, HARNESSES, Found, HarnessProgram, find_program
from factory.setup.installer import Action, Origin, current_root, plan, plan_removal, remove
from factory.setup.menu import Option, ask, choose_many, choose_one
from factory.setup.program import installed_assets, old_commands, version
from factory.setup.state import check_home

# O install.sh os informa. Ele também é o único que decide se o sistema e o processador servem.
SYSTEM: Final = "FACTORY_SYSTEM"
SOURCE: Final = "FACTORY_SOURCE"
UV: Final = "FACTORY_UV"

type DataCheck = Callable[[Path], None]


def open_screen(assets: Path, check_data: DataCheck) -> int:
    """`check_data` recusa a raiz com dados que esta versão não sabe ler."""
    try:
        origin = _origin(assets)
        root = current_root(CLAUDE.executable if claude_program().ok else None)
        return _first_time(origin, check_data) if root is None else _menu(root, origin, check_data)
    except KeyboardInterrupt, EOFError:
        print()
        return _gave_up()
    except (FactoryError, OSError) as error:
        return _fail(texts.REFUSED, str(error), texts.UNCHANGED)


def _origin(assets: Path) -> Origin:
    source, uv = os.environ.get(SOURCE), os.environ.get(UV)
    if not source or not uv:
        raise PermanentError("Esta tela só abre pelo comando de instalar.")
    if kit_problems(assets):
        raise PermanentError("O que foi baixado está diferente da versão oficial.")
    return Origin(assets, source, Path(uv))


# --------------------------------------------------------------------------- primeira vez


def _first_time(origin: Origin, check_data: DataCheck) -> int:
    _say(texts.NAME, texts.PROMISE)
    programs = needed_programs()
    _say(f"✓ {os.environ.get(SYSTEM, '')}", *map(_mark, programs))
    if not all(item.ok for item in programs):
        return _missing()
    home = _choose_root()
    chosen = _choose_harnesses()
    check_data(home)
    return _change(texts.INSTALL, home, plan(home, origin, chosen))


def _mark(item: CheckItem) -> str:
    """Uma linha para o que está bem; para o que falta, também o motivo e o passo que cabe à pessoa."""
    if item.ok:
        number = re.match(r"\d+\.\d+", item.detail)
        return f"✓ {item.name}{f' {number[0]}' if number else ''}"
    step = "" if item.fix in (None, REINSTALL) else f"\n    {item.fix}"  # consertar, ela já pediu
    return f"✗ {item.name}: {item.detail}{step}"


def _missing() -> int:
    _say(texts.MISSING, texts.UNCHANGED)
    _say(texts.AGAIN)
    return 1


def _choose_root() -> Path:
    default = Path.home() / "agentic-factory"
    print(f"\n{texts.WHERE}\n   {texts.WHERE_DEFAULT.format(_short(default))}")
    while True:
        try:
            return _checked_root(ask(f"   {texts.FOLDER}") or str(default))
        except (FactoryError, OSError) as error:
            print(f"   {error}")


def _checked_root(text: str) -> Path:
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise PermanentError("Escreva o caminho completo, como ~/agentic-factory.")
    home = Path(os.path.realpath(path))
    check_home(home)
    return home


def _choose_harnesses() -> list[Found]:
    rows = [_harness_row(config) for config in HARNESSES]
    print(f"\n{texts.WITH_WHOM}")
    marked = [position for position, (_, found) in enumerate(rows) if found is not None]
    picked = choose_many([option for option, _ in rows], marked)
    return [found for position in picked if (found := rows[position][1]) is not None]


def _harness_row(config: HarnessProgram) -> tuple[Option, Found | None]:
    if config.name not in harnesses.OFFERED:
        return Option(texts.SOON.format(config.label), locked=True), None
    found = find_program(config)
    if found is None or found.version is None:
        return Option(texts.NOT_FOUND.format(config.label), locked=True), None
    return Option(config.label), found


# --------------------------------------------------------------------------- já instalada


def _menu(root: Path, origin: Origin, check_data: DataCheck) -> int:
    number = version(root)
    place = _short(root)
    _say(texts.INSTALLED.format(place, number) if number else texts.INCOMPLETE.format(place))
    choices = (texts.UPDATE, texts.REPAIR, texts.REMOVE, texts.LEAVE)
    choice = choices[choose_one([Option(label) for label in choices])]
    if choice == texts.LEAVE:
        return _gave_up(0)
    if choice == texts.REMOVE:
        return _remove(root, origin.assets)
    programs = needed_programs()
    if not all(item.ok for item in programs):
        _say(*(_mark(item) for item in programs if not item.ok))
        return _missing()
    check_data(root)
    chosen = [found for _, found in map(_harness_row, HARNESSES) if found is not None]
    if choice == texts.UPDATE:
        actions = plan(root, origin, chosen)
        return _change(texts.UPDATE, root, actions) if actions else _nothing_to_do(texts.NEWEST)
    return _repair(root, origin, chosen)


def _repair(root: Path, origin: Origin, chosen: Sequence[Found]) -> int:
    """Diz o que encontrou, conserta o que dá e, no fim, confere de novo."""
    problems = _problems(root, origin.assets)
    if problems:
        _say(texts.FOUND_WRONG, *problems)
    actions = plan(root, origin, chosen)
    if not actions:
        return _nothing_to_do(texts.HEALTHY) if not problems else _beyond_me(problems)
    code = _change(texts.REPAIR, root, actions)
    left = _problems(root, origin.assets) if code == 0 else []
    return _beyond_me(left) if left else code


def _problems(root: Path, assets: Path) -> list[str]:
    return [_mark(item) for item in machine_checks(root, installed_assets(root) or assets) if not item.ok]


def _beyond_me(problems: Sequence[str]) -> int:
    _say(texts.BEYOND_ME, *problems)
    return 1


def _remove(root: Path, assets: Path) -> int:
    removal = plan_removal(root, assets)
    place = _short(root)
    _say(
        texts.READY[texts.REMOVE],
        *(f"- {texts.THE_HARNESS.format(label)}" for label in removal.labels),
        f"- {texts.THE_PROGRAM.format(place)}",
        *([texts.WORK_STAYS.format(place)] if removal.data else []),
    )
    if not _yes(texts.NO.format(texts.REMOVE), default=False):
        return _gave_up()
    delete = bool(removal.data) and ask(f"  {texts.DELETE_TOO}").lower() == texts.DELETE_WORD
    try:
        notes = remove(removal, delete)
    except KeyboardInterrupt:
        return _halfway(texts.INTERRUPTED, root)
    except (FactoryError, OSError) as error:
        return _halfway(str(error), root)
    _say(texts.DONE[texts.REMOVE], *notes)
    return 0


# --------------------------------------------------------------------------- o único sim


def _change(verb: str, home: Path, actions: Sequence[Action]) -> int:
    """Resumo, confirmação e trabalho. Antes do sim, nada foi gravado fora da pasta temporária."""
    _say(texts.READY[verb], *(f"- {line}" for line in _summary(home, actions)))
    if not _yes(texts.YES.format(verb), default=True):
        return _gave_up()
    print()
    try:
        _work(actions)
    except KeyboardInterrupt:
        return _halfway(texts.INTERRUPTED, home)
    except (FactoryError, OSError) as error:
        return _halfway(str(error), home)
    _say(texts.DONE[verb], texts.NEXT)
    if TEST_VERSION:
        _say(TEST_VERSION)
    return 0


def _summary(home: Path, actions: Sequence[Action]) -> list[str]:
    parts = dict.fromkeys(action.part for action in actions)
    own = (texts.PROGRAM, texts.TEAM)
    lines = [texts.THE_PROGRAM.format(_short(home))] if any(part in own for part in parts) else []
    lines += [texts.THE_HARNESS.format(part) for part in parts if part not in (*own, texts.OLD_COMMAND)]
    if texts.OLD_COMMAND in parts:
        folders = ", ".join(_short(link.parent) for link in old_commands(home))
        lines.append(texts.THE_OLD_COMMAND.format(folders))
    return lines


def _work(actions: Sequence[Action]) -> None:
    """Uma linha por parte: aparece quando começa e ganha o ✓ quando termina."""
    for part in dict.fromkeys(action.part for action in actions):
        wait = texts.WAIT.get(part)
        print(f"  … {part}{f': {wait}' if wait else ''}", end="", flush=True)
        try:
            for action in actions:
                if action.part == part:
                    action.run()
        except BaseException:
            print()
            raise
        print(f"\r\x1b[2K  ✓ {part}")


def _yes(question: str, *, default: bool) -> bool:
    print()
    answer = ask(f"  {question}").lower()
    return answer in {"s", "sim"} or (default and not answer)


# --------------------------------------------------------------------------- frases


def _say(*lines: str) -> None:
    print("\n" + "\n".join(f"  {line}" for line in lines), flush=True)


def _short(path: Path) -> str:
    person, path = Path(os.path.realpath(Path.home())), Path(os.path.realpath(path))
    return f"~/{path.relative_to(person)}" if path.is_relative_to(person) else str(path)


def _nothing_to_do(text: str) -> int:
    _say(text)
    return 0


def _gave_up(code: int = 1) -> int:
    _say(texts.NOTHING)
    return code


def _halfway(reason: str, home: Path) -> int:
    return _fail(texts.HALFWAY, reason, texts.KEPT.format(_short(home)))


def _fail(*lines: str) -> int:
    print("\n" + "\n".join(f"  {line}" for line in (*lines, "", texts.AGAIN)), file=sys.stderr, flush=True)
    return 1
