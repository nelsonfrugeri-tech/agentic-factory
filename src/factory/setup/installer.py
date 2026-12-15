"""Instalar, atualizar, consertar e tirar. Aqui se decide e se faz; quem conversa com a pessoa é screen.py."""

from __future__ import annotations

import fcntl
import os
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError
from factory.setup.claude_plugin import connect, disconnect, needs_connection, registered_root, wanted_files
from factory.setup.files import PRIVATE_FILE, private_dir, read, sha256
from factory.setup.harnesses import CLAUDE, CODEX, Found, Server
from factory.setup.langfuse import ENV_NAME, delete_command, langfuse_env
from factory.setup.program import (
    command,
    has_uv,
    install_program,
    install_uv,
    is_installed,
    old_commands,
    remove_program,
    same_version,
)
from factory.setup.register import apply_change, plan_change, remove_server
from factory.setup.state import DATA, State, home_names, load_state, record, save_state, state_path
from factory.setup.texts import OLD_COMMAND, PROGRAM, TEAM
from factory.setup.tools import (
    gitleaks_path,
    graphify_ready,
    install_gitleaks,
    install_graphify,
    install_specify,
    specify_ready,
)

_BUSY: Final = "Há um trabalho em andamento. Na conversa, termine ou cancele esse trabalho antes."


@dataclass(frozen=True, slots=True)
class Origin:
    """O que o install.sh baixou para a pasta temporária e conferiu."""

    assets: Path
    source: str  # de onde o uv instala o programa
    uv: Path


@dataclass(frozen=True, slots=True)
class Action:
    part: str  # a linha do andamento em que ela aparece
    run: Callable[[], object]


def current_root(claude: str | None) -> Path | None:
    """Onde a factory está: o Claude Code sabe, pelo plugin. Sem essa resposta, vale a pasta padrão.

    Raiz só com os trabalhos que a pessoa guardou ao tirar a factory não conta.
    """
    found = registered_root(claude) if claude else None
    if found is not None:
        return found
    default = Path(os.path.realpath(Path.home() / "agentic-factory"))
    state = load_state(default)
    used = state is not None and (state.plugin or state.harnesses or (default / "program").exists())
    return default if used else None


# --------------------------------------------------------------------------- instalar


def plan(home: Path, origin: Origin, chosen: Sequence[Found]) -> list[Action]:
    """O que falta para a raiz ficar como esta versão manda. Não grava nada. Vazio: já está tudo lá.

    A rede vem antes da configuração da pessoa: sem internet, nada dela é tocado.
    """
    state = load_state(home) or State(made_home=not home_names(home))
    actions = [*_program_actions(home, origin, state), *_team_actions(home, state)]
    server = Server(str(command(home)), env={"FACTORY_HOME": str(home)})
    for found in chosen:
        work = _claude(home, origin, found, server, state) if found.config is CLAUDE else _codex(home, server, state)
        actions += [Action(found.config.label, work)] if work else []
    # O uv já apaga o link que ele mesmo registrou; `missing_ok` é para esse caso.
    return actions + [Action(OLD_COMMAND, partial(link.unlink, missing_ok=True)) for link in old_commands(home)]


def _program_actions(home: Path, origin: Origin, state: State) -> list[Action]:
    actions = []
    if not state_path(home).exists() or home.stat().st_mode & 0o077:
        actions.append(Action(PROGRAM, lambda: _make_home(home, state)))
    secret = langfuse_env(home)
    if secret.exists() and secret.stat().st_mode & 0o077:
        actions.append(Action(PROGRAM, lambda: secret.chmod(PRIVATE_FILE)))
    if not has_uv(home, origin.uv):
        actions.append(Action(PROGRAM, lambda: install_uv(home, origin.uv)))
    if not is_installed(home, origin.assets):
        # Repor a mesma versão é seguro com um run vivo, e é como se conserta um agente alterado no meio dele.
        if not same_version(home, origin.assets) and _run_alive(home):
            raise PermanentError(_BUSY)
        actions.append(Action(PROGRAM, lambda: install_program(home, origin.source)))
    return actions


def _team_actions(home: Path, state: State) -> list[Action]:
    actions, path = [], gitleaks_path(home)
    program = read(path)
    if program is None or state.files.get(str(path.relative_to(home))) != sha256(program):
        actions.append(Action(TEAM, lambda: record(home, state, path, install_gitleaks(home))))
    if not specify_ready(home):
        actions.append(Action(TEAM, lambda: install_specify(home)))
    if not graphify_ready(home):
        actions.append(Action(TEAM, lambda: install_graphify(home)))
    return actions


def _claude(home: Path, origin: Origin, found: Found, server: Server, state: State) -> Callable[[], object] | None:
    files = wanted_files(origin.assets, server.command, home)
    if not needs_connection(home, found.executable, files, state):
        return None
    return lambda: connect(home, found.executable, files, state)


def _codex(home: Path, server: Server, state: State) -> Callable[[], object] | None:
    change = plan_change(home, CODEX, server, state)
    return None if change is None else partial(apply_change, home, change, server, state)


def _make_home(home: Path, state: State) -> None:
    private_dir(home)
    save_state(home, state)


# --------------------------------------------------------------------------- tirar


@dataclass(frozen=True, slots=True)
class Removal:
    home: Path
    state: State
    labels: tuple[str, ...]  # harnesses que deixam de conhecer a factory
    data: tuple[Path, ...]  # runs e registro, que só saem se a pessoa pedir
    delete_history: str | None  # o comando que apaga o histórico do Docker


def plan_removal(home: Path, assets: Path) -> Removal:
    state = load_state(home)
    if state is None:
        raise PermanentError(f"Não achei a instalação em {home}.")
    if _run_alive(home):
        raise PermanentError(_BUSY)
    labels = (CLAUDE.label, *(CODEX.label for _ in state.harnesses))
    data = tuple(home / name for name in DATA if (home / name).exists())
    return Removal(home, state, labels, data, delete_command(assets) if langfuse_env(home).exists() else None)


def remove(removal: Removal, delete_data: bool) -> list[str]:
    """Tira tudo e devolve o que a pessoa precisa saber. Cada passo pode repetir depois de uma queda."""
    home, state = removal.home, removal.state
    message, restored = disconnect(home, state)
    notes, edited = [message], not restored
    for name, registration in list(state.harnesses.items()):
        message, restored = remove_server(home, CODEX, registration)
        edited = edited or not restored
        notes.append(message)
        del state.harnesses[name]
        save_state(home, state)  # parada no meio: o que já saiu não é refeito

    for folder in ("tools", "setup"):
        shutil.rmtree(home / folder, ignore_errors=True)
    keep_data = bool(removal.data) and not delete_data
    if not keep_data:
        for path in removal.data:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        notes += _remove_secrets(removal)
    if edited:
        notes.append(f"As cópias do que havia antes ficam em {home}/backups. Podem ter dados seus.")
    else:
        shutil.rmtree(home / "backups", ignore_errors=True)
    for link in old_commands(home):
        link.unlink()
    remove_program(home)
    if keep_data:
        state.files = {key: value for key, value in state.files.items() if key == ENV_NAME}
        save_state(home, state)
        return [*notes, f"Os seus trabalhos estão em {home}. Para voltar a eles, instale de novo nessa pasta."]
    state_path(home).unlink()
    for empty in (home / "secrets", home / "backups", *([home] if state.made_home else [])):
        if empty.is_dir() and not home_names(empty):
            (empty / ".DS_Store").unlink(missing_ok=True)
            empty.rmdir()
    return notes


def _remove_secrets(removal: Removal) -> list[str]:
    path = langfuse_env(removal.home)
    secret = read(path)
    if secret is None:
        return []
    if sha256(secret) != removal.state.files.get(ENV_NAME):
        return [f"Você editou {path}. Deixei como está."]
    path.unlink()
    return [
        "Apaguei as senhas do histórico. Se você já o ligou, os dados dele continuam no Docker.",
        f"Para apagar esses dados: {removal.delete_history}",
    ]


def _run_alive(home: Path) -> bool:
    """O executor segura a trava do run enquanto vive."""
    for lock in home.glob("runs/*/executor.lock"):
        with lock.open("rb") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    return False
