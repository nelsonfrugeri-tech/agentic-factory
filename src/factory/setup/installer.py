"""Comandos `factory install`, `factory uninstall` e `factory doctor`."""

from __future__ import annotations

import argparse
import fcntl
import itertools
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from factory.assets import INSTALL_COMMAND, kit_fix, kit_problems
from factory.contracts import FactoryError, PermanentError
from factory.setup import harnesses
from factory.setup.checks import (
    github_check,
    is_macos,
    logged_in,
    machine_checks,
    missing_programs,
    project_checks,
    render,
)
from factory.setup.claude_plugin import connect, disconnect, plan_plugin, wanted_files
from factory.setup.files import private_dir, read, sha256, write
from factory.setup.harnesses import CLAUDE, CODEX, HARNESSES, Found, HarnessProgram, Server, find_program
from factory.setup.langfuse import (
    ENV_NAME,
    delete_command,
    has_old_history,
    langfuse_env,
    new_secrets,
    start_command,
    ways_out,
)
from factory.setup.menu import Option, ask, choose_many, choose_one
from factory.setup.program import (
    SOURCE,
    bin_dir,
    command,
    current_root,
    find_uv,
    install_program,
    installed_assets,
    is_installed,
    refuse_other_command,
    remove_program,
)
from factory.setup.register import apply_change, plan_change, remove_server
from factory.setup.state import DATA, State, check_home, home_names, load_state, save_state, state_path
from factory.setup.tools import (
    GITLEAKS_VERSION,
    SPECIFY_VERSION,
    gitleaks_path,
    install_gitleaks,
    install_specify,
    specify_ready,
)

NOTHING = "Nada foi mudado."


@dataclass(frozen=True, slots=True)
class Action:
    shown: str
    run: Callable[[], object]


@dataclass(frozen=True, slots=True)
class Plan:
    home: Path
    actions: Sequence[Action]
    blocked: bool  # há um histórico antigo no Docker, com outra senha


# --------------------------------------------------------------------------- instalar


def install(home: Path | None, assets: Path, argv: Sequence[str]) -> int:
    """`home` None: a raiz ainda não é conhecida, e a pessoa escolhe."""
    parser = argparse.ArgumentParser(prog="factory install", description="Instala a factory neste Mac.")
    parser.add_argument("--yes", action="store_true", help="aceita os padrões sem perguntar")
    parser.add_argument("--harness", action="append", choices=[config.name for config in HARNESSES])
    parser.add_argument("--history", action="store_true", help="prepara o histórico local")
    parser.add_argument("--dry-run", action="store_true", help="só mostra o que mudaria")
    options = parser.parse_args(argv)
    person = not (options.yes or options.dry_run)
    try:
        plan = _plan(home, assets, options, person)
        _show(plan, assets)
        if options.dry_run:
            print(f"\nSó mostrei. {NOTHING}")
            return 0
        if plan.actions and person and ask("\nInstalar? [S/n] ").lower() not in {"", "s", "sim"}:
            return _cancelled()
    except KeyboardInterrupt, EOFError:
        print()
        return _cancelled()
    except (FactoryError, OSError) as error:
        return _refused(error)

    if plan.actions:
        if (code := _run(plan.actions)) != 0:
            return code
        print('\nPronto. Abra uma conversa nova no Claude Code, na pasta do projeto, e peça: "prepare este projeto".')
    if langfuse_env(plan.home).exists():
        kit = installed_assets(plan.home) or assets
        print(f"Para ligar o histórico, com o Docker aberto: {start_command(plan.home, kit)}")
    print("\n" + render([github_check()]))
    return 0


def _plan(given: Path | None, assets: Path, options: argparse.Namespace, person: bool) -> Plan:
    """Confere o Mac, faz as perguntas e monta o que falta. Não grava nada."""
    if not is_macos():
        raise PermanentError("Esta entrega só funciona no macOS.")
    _refuse_later(options.harness or ())
    if kit_problems(assets):
        raise PermanentError(f"Arquivo da factory diferente da versão oficial. Para restaurar: {kit_fix(assets)}")
    if missing := missing_programs():
        print(f"Falta no seu Mac:\n\n{render(missing)}")
        raise PermanentError("Instale o que falta e rode o mesmo comando de novo.")
    refuse_other_command()

    numbers = itertools.count(1)
    if person:
        print("\nVamos instalar a factory. Você confirma tudo no fim, e Ctrl-C cancela.")
    home = _choose_root(given, person, numbers)
    chosen = _choose_harnesses(options.harness, person, numbers)
    state = load_state(home) or State(made_home=not home_names(home))
    ready = langfuse_env(home).exists()
    history = ready or options.history or (person and _wants_history(numbers))
    login = person and not logged_in() and _wants_login(numbers)
    # Senha nova não abre histórico antigo: os volumes do Docker guardam a senha de quando foram criados.
    blocked = history and not ready and has_old_history(assets)
    actions = _install_actions(home, assets, chosen, state, history and not blocked)
    return Plan(home, [*actions, *_last_actions(login)], blocked)


def _show(plan: Plan, assets: Path) -> None:
    if plan.actions:
        print("\nResumo do que vou fazer:\n")
        print("\n".join(f"{number}. {action.shown}" for number, action in enumerate(plan.actions, 1)))
    else:
        print("\nJá está tudo instalado. Nada a mudar.")
    if plan.blocked:
        print("\nNão vou preparar o histórico: o Docker já tem um, criado com outra senha. O resto segue sem ele.")
        print(ways_out(plan.home, assets))
        print("Depois, rode de novo: factory install")


# --------------------------------------------------------------------------- perguntas


def _choose_root(given: Path | None, person: bool, numbers: Iterator[int]) -> Path:
    current = current_root()
    default = current or Path.home() / "agentic-factory"
    if given is not None or not person:
        return _checked_root(str(given or default), current)
    print(f"\n{next(numbers)}. Onde instalar?\n   Enter aceita {_short(default)}")
    while True:
        try:
            return _checked_root(ask("   Pasta: ") or str(default), current)
        except (FactoryError, OSError) as error:
            print(f"   {error}")


def _checked_root(text: str, current: Path | None) -> Path:
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise PermanentError("Escreva o caminho completo, como ~/agentic-factory.")
    home = Path(os.path.realpath(path))
    if current is not None and home != current:
        raise PermanentError(f"A factory já está em {_short(current)}. Para trocar, rode antes: factory uninstall")
    check_home(home)
    return home


def _refuse_later(wanted: Sequence[str]) -> None:
    for config in HARNESSES:
        if config.name in wanted and config.name not in harnesses.OFFERED:
            raise PermanentError(f"{config.label}: em uma entrega futura.")


def _choose_harnesses(wanted: Sequence[str] | None, person: bool, numbers: Iterator[int]) -> list[Found]:
    rows = [_harness_row(config) for config in HARNESSES]
    usable = [found for _, found in rows if found is not None]
    if wanted:
        missing = set(wanted) - {found.config.name for found in usable}
        if missing:
            raise PermanentError(f"Não achei funcionando neste Mac: {', '.join(sorted(missing))}.")
        return [found for found in usable if found.config.name in wanted]
    if not person:
        return usable
    print(f"\n{next(numbers)}. Em quais harnesses?")
    marked = [position for position, (_, found) in enumerate(rows) if found is not None]
    picked = choose_many([option for option, _ in rows], marked)
    return [found for position in picked if (found := rows[position][1]) is not None]


def _harness_row(config: HarnessProgram) -> tuple[Option, Found | None]:
    if config.name not in harnesses.OFFERED:
        return Option(f"{config.label} (em uma entrega futura)", locked=True), None
    found = find_program(config)
    if found is None or found.version is None:
        return Option(f"{config.label} (não achei funcionando neste Mac)", locked=True), None
    return Option(f"{config.label} {found.version}"), found


def _wants_history(numbers: Iterator[int]) -> bool:
    print(f"\n{next(numbers)}. Guardar o histórico dos agentes em um painel local?")
    return choose_one([Option("Agora não"), Option("Sim, e ele usa o Docker")]) == 1


def _wants_login(numbers: Iterator[int]) -> bool:
    print(f"\n{next(numbers)}. Entrar no GitHub agora?")
    return choose_one([Option("Sim, pelo navegador"), Option("Depois")]) == 0


# --------------------------------------------------------------------------- ações


def _install_actions(home: Path, assets: Path, chosen: Sequence[Found], state: State, history: bool) -> list[Action]:
    """A rede vem antes da configuração da pessoa: sem internet, nada dela é tocado."""
    actions = []
    if not state_path(home).exists() or home.stat().st_mode & 0o077:
        actions.append(
            Action(f"Criar a pasta {_short(home)}, que só a sua conta abre.", lambda: _make_home(home, state))
        )
    if (program := _program_action(home, assets)) is not None:
        actions.append(program)
    gitleaks = read(gitleaks_path(home))
    if gitleaks is None or state.files.get(_key(home, gitleaks_path(home))) != sha256(gitleaks):
        actions.append(
            Action(
                f"Baixar o Gitleaks {GITLEAKS_VERSION}, que procura segredos no código.",
                lambda: _record(home, state, gitleaks_path(home), install_gitleaks(home)),
            )
        )
    if not specify_ready(home):
        actions.append(
            Action(
                f"Instalar o spec-kit {SPECIFY_VERSION}, separado do que você já tenha.", lambda: install_specify(home)
            )
        )
    if history and not langfuse_env(home).exists():
        actions.append(
            Action(
                "Gerar as senhas locais do histórico. O painel só liga quando você quiser.",
                lambda: _write_secrets(home, assets, state),
            )
        )
    server = Server(str(command(home)), env={"FACTORY_HOME": str(home)})
    for found in chosen:
        action = (
            _plugin_action(home, assets, found, server, state)
            if found.config is CLAUDE
            else _codex_action(home, server, state)
        )
        actions += [action] if action else []
    return actions


def _program_action(home: Path, assets: Path) -> Action | None:
    source = os.environ.get(SOURCE)
    if not source:  # chamado pelo programa já instalado: só o resto é conferido
        if not command(home).exists():
            raise PermanentError(f"O programa não está em {home}. Rode: {INSTALL_COMMAND}")
        return None
    if is_installed(home, assets):
        return None
    if _run_alive(home):
        raise PermanentError("Há um trabalho em andamento. Termine ou cancele na conversa e rode de novo.")
    return Action(
        f"Instalar o programa e os agentes em {_short(home)}. Pode levar alguns minutos.\n"
        f"   O comando `factory` vai para {_short(bin_dir())}",
        lambda: install_program(home, source),
    )


def _last_actions(login: bool) -> list[Action]:
    """O que muda fora da raiz e não impede o uso da factory."""
    actions, folder = [], bin_dir()
    if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
        actions.append(
            Action(
                f"Pôr {_short(folder)} no PATH do terminal, com `uv tool update-shell`.\n"
                "   Essa linha continua se você tirar a factory",
                _update_shell,
            )
        )
    if login:
        actions.append(
            Action(
                "Entrar no GitHub, pelo navegador.\n"
                "   O `gh` pode fazer perguntas próprias, como usar esse login também no git",
                _log_in,
            )
        )
    return actions


def _update_shell() -> None:
    if subprocess.run([find_uv(), "tool", "update-shell"], check=False).returncode != 0:
        print("   Não consegui. Depois, rode no terminal: uv tool update-shell")


def _log_in() -> None:
    """Com o terminal da pessoa. O token fica com o `gh`. Desistir aqui não desfaz a instalação."""
    argv = ["gh", "auth", "login", "--hostname", "github.com", "--web", "--git-protocol", "https"]
    try:
        subprocess.run([*argv, "--scopes", "workflow"], check=False)
    except KeyboardInterrupt:
        print()


def _plugin_action(home: Path, assets: Path, found: Found, server: Server, state: State) -> Action | None:
    files = wanted_files(assets, server.command, home)
    steps = plan_plugin(home, found.executable, files, state)
    if not steps:
        return None
    details = "\n".join(f"   - {step}" for step in steps)
    return Action(
        f"Ligar a factory ao {found.config.label}, por um plugin.\n{details}",
        lambda: connect(home, found.executable, files, state),
    )


def _codex_action(home: Path, server: Server, state: State) -> Action | None:
    change = plan_change(home, CODEX, server, state)
    if change is None:
        return None
    verb = "Atualizar a entrada `factory`" if change.updates else "Registrar a factory"
    kept = f"cópia em {home}/backups" if change.before is not None else "o arquivo ainda não existe"
    added = "\n".join(f"   + {row}" for row in change.added.strip("\r\n").splitlines())
    return Action(
        f"{verb} no {CODEX.label}.\n   Arquivo: {change.path} ({kept})\n   Só este trecho entra:\n{added}",
        lambda: apply_change(home, change, server, state),
    )


def _make_home(home: Path, state: State) -> None:
    private_dir(home)
    save_state(home, state)


def _write_secrets(home: Path, assets: Path, state: State) -> None:
    """O hash vem antes do arquivo: uma parada no meio não faz a factory tomar as senhas por editadas."""
    data = new_secrets(assets)
    _record(home, state, langfuse_env(home), sha256(data))
    private_dir(langfuse_env(home).parent)
    write(langfuse_env(home), data)


def _record(home: Path, state: State, path: Path, digest: str) -> None:
    state.files[_key(home, path)] = digest
    save_state(home, state)


def _key(home: Path, path: Path) -> str:
    return str(path.relative_to(home))


# --------------------------------------------------------------------------- desfazer


def uninstall(home: Path, assets: Path, argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="factory uninstall", description="Tira a factory deste Mac.")
    parser.add_argument("--yes", action="store_true", help="aceita sem perguntar; os runs ficam")
    parser.add_argument("--delete-runs", action="store_true", help="apaga também os runs e o histórico deles")
    parser.add_argument("--dry-run", action="store_true", help="só mostra o que mudaria")
    options = parser.parse_args(argv)
    try:
        state = load_state(home)
        if state is None:
            print(f"A factory não está instalada em {home}. Nada a tirar.")
            return 0
        if _run_alive(home):
            raise PermanentError("Há um trabalho em andamento. Pause ou cancele na conversa e rode de novo.")
        data = [home / name for name in DATA if (home / name).exists()]
        print("\nVou fazer isto:\n")
        if state.plugin is not None:
            print("- Tirar o plugin `agentic-factory` do Claude Code")
        for registration in state.harnesses.values():
            print(f"- Tirar a entrada `factory` de {registration.path}")
        print(f"- Apagar o programa, os agentes e as ferramentas em {home}")
        print("- Apagar o comando `factory`")
        if data:
            print(f"- Runs e registro em {home}: {'apagar' if options.delete_runs else 'manter'}")
        delete_history = delete_command(assets) if langfuse_env(home).exists() else None
        if delete_history and (options.delete_runs or not data):
            print(f"- Apagar as senhas do histórico. Para reusá-lo um dia, guarde antes {langfuse_env(home)}")
        if options.dry_run:
            print("\nSó mostrei. Nada foi mudado.")
            return 0
        delete = options.delete_runs if options.yes else _confirm_removal(bool(data), options.delete_runs)
        if delete is None:
            return _cancelled()
    except (FactoryError, OSError) as error:
        return _refused(error)
    try:
        _remove(home, state, data, delete, delete_history)
    except (FactoryError, OSError) as error:
        return _stop(error)
    print("\nPronto. O uv e a linha dele no PATH do terminal continuam: outros programas podem usá-los.")
    return 0


def _confirm_removal(has_data: bool, delete: bool) -> bool | None:
    """Se os runs também saem. None: a pessoa desistiu."""
    try:
        if ask("\nPosso continuar? [s/N] ").lower() not in {"s", "sim"}:
            return None
        if not has_data or delete:
            return delete
        question = "Para apagar também os runs e as senhas do histórico, digite apagar. Enter mantém: "
        return ask(question).lower() == "apagar"
    except KeyboardInterrupt, EOFError:
        print()
        return None


def _remove(home: Path, state: State, data: Sequence[Path], delete: bool, delete_history: str | None) -> None:
    message, restored = disconnect(home, state)
    print(message)
    edited = not restored
    for name, registration in list(state.harnesses.items()):
        message, restored = remove_server(home, CODEX, registration)
        edited = edited or not restored
        print(message)
        del state.harnesses[name]
        save_state(home, state)  # parada no meio: o que já saiu não é refeito

    for folder in ("tools", "setup"):
        shutil.rmtree(home / folder, ignore_errors=True)
    keep_data = bool(data) and not delete
    if not keep_data:
        for path in data:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        secret = read(langfuse_env(home))
        if secret is not None and sha256(secret) == state.files.get(ENV_NAME):
            langfuse_env(home).unlink()
            print("Apaguei as senhas do histórico. Se você já o ligou, os dados dele continuam no Docker.")
            print(f"Para apagar esses dados: {delete_history}")
        elif secret is not None:
            print(f"Você editou {langfuse_env(home)}. Deixei como está.")
    if edited:
        print(f"As cópias do que havia antes ficam em {home}/backups. Podem ter dados seus.")
    else:
        shutil.rmtree(home / "backups", ignore_errors=True)
    remove_program(home)  # daqui em diante, nada pode ser importado: o Python em uso pode ser o da raiz
    if keep_data:
        state.files = {key: value for key, value in state.files.items() if key == ENV_NAME}
        save_state(home, state)
        print(f"Os seus trabalhos continuam em {home}. Para voltar a eles, instale de novo e informe essa pasta.")
        return
    state_path(home).unlink()
    for empty in (home / "secrets", home / "backups", *([home] if state.made_home else [])):
        if empty.is_dir() and not home_names(empty):
            (empty / ".DS_Store").unlink(missing_ok=True)
            empty.rmdir()


def _run_alive(home: Path) -> bool:
    """O executor segura a trava do run enquanto vive."""
    for lock in home.glob("runs/*/executor.lock"):
        with lock.open("rb") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    return False


# --------------------------------------------------------------------------- diagnóstico


def doctor(home: Path, assets: Path, project: Path | None) -> int:
    items = [*machine_checks(home, assets), github_check(), *(project_checks(project) if project else [])]
    print(render(items))
    return 0 if all(item.ok for item in items) else 1


# --------------------------------------------------------------------------- conversa no terminal


def _short(path: Path) -> str:
    person = Path.home()
    return f"~/{path.relative_to(person)}" if path.is_relative_to(person) else str(path)


def _run(actions: Sequence[Action]) -> int:
    print()
    for number, action in enumerate(actions, 1):
        print(f"[{number}/{len(actions)}] {action.shown.splitlines()[0]}", flush=True)
        try:
            action.run()
        except KeyboardInterrupt:
            return _stop("você interrompeu.")
        except (FactoryError, OSError) as error:
            return _stop(error)
    return 0


def _cancelled() -> int:
    print(NOTHING)
    return 1


def _refused(error: Exception) -> int:
    print(f"\nParei: {error}\n{NOTHING}", file=sys.stderr)
    return 1


def _stop(reason: object) -> int:
    print(f"\nParei: {reason}", file=sys.stderr)
    print("O que já foi feito está completo. Rodar de novo continua daqui.", file=sys.stderr)
    return 1
