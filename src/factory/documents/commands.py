"""Os comandos do projeto, lidos da seção `## Ambiente e verificação` do `plan.md`. Fonte única (B-18).

Formato, nesta ordem de colunas:

    | Uso | Comando | Precisa de |
    |---|---|---|
    | install | `uv sync --frozen` | uv |
    | test | `uv run pytest -q` | uv |
    | check | `uv run ruff check .` | uv |

- `Uso`: `install` (no máximo 1), `test` e `check` (0 ou mais cada). Um comando por linha.
- `Comando`: entre crases, lido como `shlex`, sem shell. Operador de shell e variável de ambiente são recusados.
- `Precisa de`: programas separados por vírgula, só nomes. `local_port` não é programa: diz que o comando precisa de
  porta local, o que a proteção dos agentes não deixa provar hoje. `—` quando não há nada.
- Sem comando nenhum, o corpo da seção é `Nenhum.`: o resultado vira "não verificado", nunca falha.

Comandos viram cenários por código (`CMD-install`, `CMD-test-N`, `CMD-check-N`), para o tester-factory rodá-los pelo
gravador e o código conferir a conversa gravada (B-19).
"""

from __future__ import annotations

import functools
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from factory.contracts import (
    InvalidContractError,
    Limit,
    LimitKind,
    ProjectCommand,
    ProjectCommands,
    Scenario,
    ScenarioKind,
)
from factory.documents._reader import fail

SECTION: Final = "Ambiente e verificação"
COLUMNS: Final = ("Uso", "Comando", "Precisa de")
INSTALL, TEST, CHECK = "install", "test", "check"
NONE_TEXT: Final = "Nenhum."
COMMAND_PREFIX: Final = "CMD-"
# Programas que nenhum comando confirmado pode chamar: abrem shell, saem do Mac ou mexem na proteção.
FORBIDDEN: Final = frozenset(
    {"sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh", "env", "gh", "ssh", "scp", "docker", "orca",
     "claude", "sudo", "su", "security", "osascript", "eval", "exec", "xargs", "nohup"}
)  # fmt: skip
NEEDS: Final = {LimitKind.LOCAL_PORT.value: LimitKind.LOCAL_PORT}
EMPTY_CELL: Final = frozenset({"", "—", "-", "–", "nada", "nenhum"})
# O sandbox não deixa ler estas raízes: programa instalado nelas não roda no agente.
UNREACHABLE: Final = (Path("/Users"), Path("/Volumes"))
SYSTEM_PATH: Final = "/usr/bin:/bin:/usr/sbin:/sbin"  # o fim do PATH de todo agente
LIMIT_TEXT: Final = {
    LimitKind.LOCAL_PORT: "a proteção dos agentes não deixa abrir porta local",
    LimitKind.PACKAGES: "a factory ainda não prepara as dependências deste projeto",
    LimitKind.PROGRAM: "um programa dos comandos não está ao alcance dos agentes",
}
_OPERATORS: Final = ("|", "&", ";", ">", "<", "`", "$", "\n", "\r", "(", ")")
_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
_CODE: Final = re.compile(r"^`([^`]+)`$")
_HEADING: Final = re.compile(r"^(#{1,6}) +(.+?) *$")
_FIX: Final = "escreva a tabela `| Uso | Comando | Precisa de |`, ou `Nenhum.` quando o projeto não tem comando."


def load_commands(plan_text: str) -> ProjectCommands:
    """Os comandos do plano. Fora do formato: InvalidContractError, com a linha e como corrigir."""
    body = raw_section(plan_text, 2, SECTION)
    if body is None:
        raise fail("plan.md", SECTION, "a seção não existe.", _FIX)
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if lines == [NONE_TEXT]:
        return ProjectCommands(None, (), (), ())
    rows = [_cells(line) for line in lines if line.startswith("|")]
    rows = [row for row in rows if not all(set(cell) <= set("-: ") for cell in row)]
    if not rows or tuple(rows[0]) != COLUMNS:
        raise fail("plan.md", SECTION, f"a tabela não tem as colunas {list(COLUMNS)}, nesta ordem.", _FIX)
    if len(rows) == 1:
        raise fail("plan.md", SECTION, "a tabela não tem nenhum comando.", "escreva os comandos, ou `Nenhum.`.")
    install: list[ProjectCommand] = []
    found: dict[str, list[ProjectCommand]] = {TEST: [], CHECK: []}
    programs: list[str] = []
    for number, row in enumerate(rows[1:], 1):
        use, command, names = _row(row, number)
        if use == INSTALL:
            install.append(command)
        else:
            found[use].append(command)
        programs += [name for name in (command.argv[0], *names) if "/" not in name]
    if len(install) > 1:
        raise fail("plan.md", SECTION, "há mais de um `install`.", "junte em um só comando de instalar.")
    return ProjectCommands(
        install=install[0] if install else None,
        test=tuple(found[TEST]),
        checks=tuple(found[CHECK]),
        programs=tuple(dict.fromkeys(programs)),
    )


def command_problems(plan_text: str) -> list[str]:
    try:
        load_commands(plan_text)
    except InvalidContractError as exc:
        return [str(exc)]
    return []


def parse_command(text: str, field: str = SECTION) -> tuple[str, ...]:
    """Um comando confirmado: programa e argumentos, sem shell."""
    if any(mark in text for mark in _OPERATORS):
        raise fail(
            "plan.md",
            field,
            f"`{text}` usa operador de shell ou variável ({' '.join(_OPERATORS[:7])}).",
            "escreva um comando por linha, sem shell e sem variável. Precisa de mais de um passo? Use uma linha "
            "para cada um.",
        )
    try:
        argv = tuple(shlex.split(text))
    except ValueError as exc:
        raise fail("plan.md", field, f"`{text}` não pôde ser lido ({exc}).", "feche as aspas.") from exc
    if not argv:
        raise fail("plan.md", field, "o comando está vazio.", "escreva o programa e os argumentos.")
    program = argv[0]
    if "=" in program:
        raise fail("plan.md", field, f"`{text}` começa com variável.", "tire a variável: só a tabela define ambiente.")
    if program.startswith("/") or ("/" in program and not program.startswith("./")) or ".." in program.split("/"):
        raise fail(
            "plan.md",
            field,
            f"`{program}` é um caminho.",
            "chame o programa pelo nome, ou um arquivo do projeto como `./script`.",
        )
    if Path(program).name in FORBIDDEN:
        raise fail(
            "plan.md",
            field,
            f"o programa `{program}` não pode ser comando confirmado.",
            "use o programa que testa de fato, sem shell, rede da pessoa ou proteção.",
        )
    return argv


def command_scenarios(commands: ProjectCommands) -> tuple[Scenario, ...]:
    """Cada comando confirmado vira um cenário por código. `scenarios.json` não pode usar estes ids."""
    named: list[tuple[str, str, ProjectCommand]] = []
    if commands.install is not None:
        named.append((f"{COMMAND_PREFIX}install", INSTALL, commands.install))
    named += [(f"{COMMAND_PREFIX}test-{n}", TEST, item) for n, item in enumerate(commands.test, 1)]
    named += [(f"{COMMAND_PREFIX}check-{n}", CHECK, item) for n, item in enumerate(commands.checks, 1)]
    return tuple(
        Scenario(
            id=sid,
            criterion=use,
            kind=ScenarioKind.COMMAND,
            title=f"comando confirmado: {shlex.join(item.argv)}",
            steps="rodar pelo gravador, da raiz da pasta de trabalho",
            expected="sai com 0",
            command=item.argv,
            needs=item.needs,
        )
        for sid, use, item in named
    )


def all_programs(commands: ProjectCommands) -> tuple[str, ...]:
    """O `argv[0]` dos comandos mais `programs`. Arquivo do projeto (`./x`) não entra: ele está na pasta de trabalho."""
    argv = [item.argv for item in (commands.install, *commands.test, *commands.checks) if item is not None]
    names = [command[0] for command in argv] + list(commands.programs)
    return tuple(dict.fromkeys(name for name in names if "/" not in name))


def program_limits(
    commands: ProjectCommands,
    reachable: Sequence[Path] = (),
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
    system: Callable[[str], str | None] = lambda name: shutil.which(name, path=SYSTEM_PATH),
) -> tuple[Limit, ...]:
    """Programa ausente, ou instalado onde a proteção dos agentes não deixa ler, vira limite PROGRAM.

    O PATH do agente tem a pasta de cada programa que o sandbox deixa ler, e depois o sistema: um programa fora de
    alcance ainda roda se o sistema tem outro com o mesmo nome.
    """
    found: list[Limit] = []
    blocked = (*UNREACHABLE, home if home is not None else Path.home())
    for name in all_programs(commands):
        place = which(name)
        if place is None:
            found.append(Limit(LimitKind.PROGRAM, f"não será verificado: o programa `{name}` não está neste Mac"))
            continue
        path = Path(place)
        sides = (path, path.resolve())
        if any(side.is_relative_to(root) for side in sides for root in reachable):
            continue
        if any(side.is_relative_to(root) for side in sides for root in blocked) and system(name) is None:
            found.append(
                Limit(
                    LimitKind.PROGRAM,
                    f"não será verificado: o programa `{name}` está em {path.parent}, que a proteção dos agentes não "
                    "deixa ler. Instale-o em /usr/local ou /opt/homebrew",
                )
            )
    return tuple(found)


def raw_section(text: str, level: int, title: str) -> str | None:
    """O corpo da seção como está escrito, com código e crases. Título dentro de bloco de código não conta."""
    lines = text.splitlines()
    fenced, start = False, None
    body: list[str] = []
    for line in lines:
        if line.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else _HEADING.match(line)
        if start is not None:
            if heading and len(heading.group(1)) <= level:
                break
            body.append(line)
        elif heading and len(heading.group(1)) == level and heading.group(2) == title:
            start = len(body)
    return None if start is None else "\n".join(body)


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _row(row: list[str], number: int) -> tuple[str, ProjectCommand, tuple[str, ...]]:
    field = f"{SECTION}, linha {number}"
    if len(row) != len(COLUMNS):
        raise fail("plan.md", field, f"a linha tem {len(row)} colunas.", f"use as {len(COLUMNS)} colunas da tabela.")
    use, raw, needed = row
    if use not in (INSTALL, TEST, CHECK):
        raise fail("plan.md", field, f"o uso `{use}` não existe.", "use `install`, `test` ou `check`.")
    code = _CODE.match(raw)
    if code is None:
        raise fail("plan.md", field, "o comando não está entre crases.", "escreva o comando assim: `go test ./...`.")
    argv = parse_command(code.group(1), field)
    names: list[str] = []
    needs: list[LimitKind] = []
    if needed.lower() not in EMPTY_CELL:
        for name in (part.strip().strip("`") for part in needed.split(",")):
            if name in NEEDS:
                needs.append(NEEDS[name])
            elif not _NAME.fullmatch(name) or name in FORBIDDEN:
                raise fail(
                    "plan.md",
                    field,
                    f"`{name}` não é nome de programa aceito.",
                    "escreva só nomes, como `go, make`, sem caminho. Para porta local, escreva `local_port`.",
                )
            else:
                names.append(name)
    return use, ProjectCommand(argv=argv, needs=tuple(dict.fromkeys(needs))), tuple(names)


PYTHON_PLACES: Final = ("/opt/homebrew/bin/python3", "/usr/local/bin/python3")


@functools.cache
def recorder_python() -> str:
    """O `python3` que roda o gravador no agente: 3.11 ou mais, fora de onde a proteção não deixa ler.

    O do sistema do Mac é 3.9, e o gravador não roda nele. Sem nenhum bom, devolve `python3`: o gravador falha, o
    registro não existe, e o veredito é inválido. Nunca aprovação.
    """
    blocked = (*UNREACHABLE, Path.home())
    for place in dict.fromkeys(filter(None, (shutil.which("python3"), *PYTHON_PLACES))):
        path = Path(place)
        if not path.is_file() or any(side.is_relative_to(root) for side in (path, path.resolve()) for root in blocked):
            continue
        try:
            check = "import sys; sys.exit(sys.version_info < (3, 11))"
            done = subprocess.run([str(path), "-I", "-c", check], capture_output=True, timeout=10, check=False)
        except OSError, subprocess.SubprocessError:
            continue
        if done.returncode == 0:
            return str(path)
    return "python3"
