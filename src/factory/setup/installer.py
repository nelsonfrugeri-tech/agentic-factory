"""Comandos `factory install`, `factory uninstall` e `factory doctor`."""

from __future__ import annotations

import argparse
import fcntl
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from factory.assets import kit_fix, kit_problems
from factory.contracts import FactoryError, PermanentError
from factory.setup import harnesses
from factory.setup.checks import (
    github_check,
    is_macos,
    machine_checks,
    missing_programs,
    project_checks,
    render,
)
from factory.setup.claude_plugin import connect, disconnect, plan_plugin, wanted_files
from factory.setup.files import private_dir, read, sha256, write
from factory.setup.harnesses import CLAUDE, CODEX, HARNESSES, Found, Server, find_program
from factory.setup.langfuse import (
    ENV_NAME,
    delete_command,
    has_old_history,
    langfuse_env,
    new_secrets,
    start_command,
    ways_out,
)
from factory.setup.register import apply_change, plan_change, remove_server
from factory.setup.state import DATA, State, check_home, home_names, load_state, save_state, state_path
from factory.setup.tools import (
    GITLEAKS_VERSION,
    SPECIFY_VERSION,
    gitleaks_path,
    gitleaks_source,
    install_gitleaks,
    install_specify,
    specify_path,
    specify_ready,
)

DEFAULT_HOME = ".agentic-factory"


@dataclass(frozen=True, slots=True)
class Action:
    shown: str
    run: Callable[[], object]


# --------------------------------------------------------------------------- instalar


def install(home: Path, assets: Path, argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="factory install", description="Instala a factory neste Mac.")
    parser.add_argument("--yes", action="store_true", help="aceita tudo sem perguntar")
    parser.add_argument("--harness", action="append", choices=[config.name for config in HARNESSES])
    parser.add_argument("--dry-run", action="store_true", help="só mostra o que mudaria")
    options = parser.parse_args(argv)
    ask = not (options.yes or options.dry_run)
    try:
        if not is_macos():
            raise PermanentError("Esta entrega só funciona no macOS.")
        check_home(home)
        _refuse_later(options.harness or ())
        if kit_problems(assets):
            raise PermanentError(f"Arquivo da factory diferente da versão oficial. Para restaurar: {kit_fix(assets)}")
        if missing := missing_programs():
            print(f"Falta no seu Mac:\n\n{render(missing)}")
            raise PermanentError("Instale o que falta e rode o mesmo comando de novo. Nada foi mudado.")
        chosen = _choose(options.harness, ask)
        server = _server(home)
        state = load_state(home) or State(made_home=not home_names(home))
        history = langfuse_env(home).exists() or not ask or _yes("Preparar o histórico local? Opcional, usa Docker.")
        # Senha nova não abre histórico antigo: os volumes do Docker guardam a senha de quando foram criados.
        blocked = history and not langfuse_env(home).exists() and has_old_history(assets)
        actions = _install_actions(home, assets, chosen, server, state, history and not blocked)
    except (FactoryError, OSError) as error:
        return _stop(error)

    if actions:
        print("\nVou fazer isto:\n")
        print("\n".join(f"{number}. {action.shown}" for number, action in enumerate(actions, 1)))
    else:
        print("\nJá está tudo instalado. Nada a mudar.")
    if blocked:
        print("\nNão vou preparar o histórico: o Docker já tem um, criado com outra senha. O resto segue sem ele.")
        print(ways_out(home, assets))
        print("Depois, rode de novo: factory install")
    if options.dry_run:
        print("\nSó mostrei. Nada foi mudado.")
        return 0
    if actions:
        if ask and not _yes("\nPosso continuar?"):
            print("Nada foi mudado.")
            return 1
        if (code := _run(actions)) != 0:
            return code
        print('\nPronto. Abra uma conversa nova no Claude Code, na pasta do projeto, e peça: "prepare este projeto".')
    if langfuse_env(home).exists():
        print(f"Para ligar o histórico, com o Docker aberto: {start_command(home, assets)}")
    print("\n" + render([github_check()]))
    return 0


def _refuse_later(wanted: Sequence[str]) -> None:
    for config in HARNESSES:
        if config.name in wanted and config.name not in harnesses.OFFERED:
            raise PermanentError(f"{_later(config.label)} Nada foi mudado.")


def _later(label: str) -> str:
    return f"{label}: em uma entrega futura."


def _choose(wanted: Sequence[str] | None, ask: bool) -> list[Found]:
    usable = []
    for config in HARNESSES:
        if config.name not in harnesses.OFFERED:
            print(_later(config.label))
        elif (item := find_program(config)) is not None:
            print(f"Achei o {config.label} {item.version or '(não respondeu)'} em {item.executable}")
            usable += [item] if item.version else []
    if wanted:
        missing = set(wanted) - {item.config.name for item in usable}
        if missing:
            raise PermanentError(f"Não achei funcionando neste Mac: {', '.join(sorted(missing))}.")
        return [item for item in usable if item.config.name in wanted]
    chosen = [item for item in usable if not ask or _yes(f"Configurar a factory no {item.config.label}?")]
    if not chosen:
        raise PermanentError("Nenhum harness escolhido. Nada foi mudado.")
    return chosen


def _server(home: Path) -> Server:
    """Caminho completo: aplicativo aberto pelo Finder não recebe o PATH do terminal."""
    command = shutil.which("factory")
    if command is None:
        raise PermanentError(
            "Não achei o comando `factory` no PATH. Rode `uv tool update-shell` e abra outro terminal."
        )
    if "archive-v" in os.path.realpath(command):  # ambiente temporário do uvx
        raise PermanentError("A factory está rodando pelo uvx, que é temporário. Instale com `uv tool install`.")
    default = home == Path.home() / DEFAULT_HOME
    return Server(str(Path(command).absolute()), env={} if default else {"FACTORY_HOME": str(home)})


def _install_actions(
    home: Path, assets: Path, chosen: Sequence[Found], server: Server, state: State, history: bool
) -> list[Action]:
    """A rede vem antes da configuração da pessoa: sem internet, nada dela é tocado."""
    actions = []
    if not state_path(home).exists() or home.stat().st_mode & 0o077:
        actions.append(Action(f"Criar a pasta {home}, que só a sua conta abre.", lambda: _make_home(home, state)))

    program = read(gitleaks_path(home))
    if program is None or state.files.get(_key(home, gitleaks_path(home))) != sha256(program):
        url, digest = gitleaks_source()
        actions.append(
            Action(
                f"Baixar o Gitleaks {GITLEAKS_VERSION}, que procura segredos no código.\n"
                f"   De: {url}\n   SHA-256: {digest}\n   Para: {gitleaks_path(home)}",
                lambda: _record(home, state, gitleaks_path(home), install_gitleaks(home)),
            )
        )
    if not specify_ready(home):
        actions.append(
            Action(
                f"Instalar o specify-cli {SPECIFY_VERSION}, do PyPI, separado do seu.\n   Para: {specify_path(home)}",
                lambda: install_specify(home),
            )
        )
    if history and not langfuse_env(home).exists():
        actions.append(
            Action(
                f"Gerar senhas locais do histórico (Langfuse) em {langfuse_env(home)}. Nada é ligado agora.",
                lambda: _write_secrets(home, assets, state),
            )
        )
    for found in chosen:
        action = (
            _plugin_action(home, assets, found, server, state)
            if found.config is CLAUDE
            else _codex_action(home, server, state)
        )
        actions += [action] if action else []
    return actions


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
        check_home(home)
        state = load_state(home)
        if state is None:
            print("A factory não está instalada aqui. Nada a tirar.")
            return 0
        if _run_alive(home):
            raise PermanentError("Há um run em andamento. Pause ou cancele na conversa e rode de novo.")
        data = [home / name for name in DATA if (home / name).exists()]
        print("\nVou fazer isto:\n")
        if state.plugin is not None:
            print("- Tirar o plugin `factory` do Claude Code")
        for registration in state.harnesses.values():
            print(f"- Tirar a entrada `factory` de {registration.path}")
        print(f"- Apagar as ferramentas que a factory baixou em {home}/tools")
        if data:
            print(f"- Runs e registro em {home}: {'apagar' if options.delete_runs else 'manter'}")
        delete_history = delete_command(assets) if langfuse_env(home).exists() else None
        if delete_history and (options.delete_runs or not data):
            print(f"- Apagar as senhas do histórico. Para reusá-lo um dia, guarde antes {langfuse_env(home)}")
        if options.dry_run:
            print("\nSó mostrei. Nada foi mudado.")
            return 0
        ask = not options.yes
        if ask and not _yes("\nPosso continuar?"):
            print("Nada foi mudado.")
            return 1
        delete = options.delete_runs
        if data and ask and not delete:
            delete = (
                _answer("Para apagar também os runs e as senhas do histórico, digite apagar. Enter mantém: ")
                == "apagar"
            )
        _remove(home, state, data, delete, delete_history)
    except (FactoryError, OSError) as error:
        return _stop(error)
    print("\nPara tirar o programa: uv tool uninstall agentic-factory")
    print("O uv e a linha dele no PATH do terminal continuam: outros programas podem usá-los.")
    return 0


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
    if keep_data:
        state.files = {key: value for key, value in state.files.items() if key == ENV_NAME}
        save_state(home, state)
        print(f"Os runs continuam em {home}.")
        return
    state_path(home).unlink()
    for empty in (home / "secrets", home / "backups", *([home] if state.made_home else [])):
        if empty.is_dir() and not any(empty.iterdir()):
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


def _answer(question: str) -> str:
    try:
        return input(question).strip().lower()
    except EOFError:
        return ""  # sem pessoa no terminal, nada é aceito


def _yes(question: str) -> bool:
    return _answer(f"{question} [s/N] ") in {"s", "sim"}


def _run(actions: Sequence[Action]) -> int:
    for number, action in enumerate(actions, 1):
        print(f"[{number}/{len(actions)}] {action.shown.splitlines()[0]}")
        try:
            action.run()
        except (FactoryError, OSError) as error:
            return _stop(error)
    return 0


def _stop(error: Exception) -> int:
    print(f"\nParei: {error}", file=sys.stderr)
    print("O que já foi feito está completo. Rodar de novo continua daqui.", file=sys.stderr)
    return 1
