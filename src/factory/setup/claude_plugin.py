"""O plugin da conversa no Claude Code: grava os arquivos, pede o registro ao `claude` e desfaz.

O Claude Code lê o plugin direto de FACTORY_HOME/claude-plugin. Quem muda a configuração dele é ele mesmo: aqui só se
guarda a cópia de settings.json e se confere a lista final.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Final

from factory.assets import is_leftover
from factory.contracts import CheckItem, FactoryError, PermanentError, TransientError
from factory.setup.commands import Done, run
from factory.setup.conversation import MARKETPLACE, PLUGIN, plugin_files
from factory.setup.files import REINSTALL, check_personal, private_dir, read, replace_personal, write
from factory.setup.harnesses import SERVER
from factory.setup.state import Plugin, State, save_state, state_path

PLUGIN_ID: Final = f"{PLUGIN}@{MARKETPLACE}"
INSTALL: Final = ("plugin", "install", PLUGIN_ID, "--scope", "user")
ENABLE: Final = ("plugin", "enable", PLUGIN_ID, "--scope", "user")
UNINSTALL: Final = ("plugin", "uninstall", PLUGIN_ID, "--scope", "user")
OLD_PLUGIN_ID: Final = f"factory@{MARKETPLACE}"  # o nome até a v0.1.0-rc.1
UNINSTALL_OLD: Final = ("plugin", "uninstall", OLD_PLUGIN_ID, "--scope", "user")
REFRESH: Final = ("plugin", "marketplace", "update", MARKETPLACE)
FORGET: Final = ("plugin", "marketplace", "remove", MARKETPLACE)
MARKETS: Final = ("plugin", "marketplace", "list", "--json")
_FOLDER: Final = "claude-plugin"
_NAME: Final = "Plugin da conversa"


@dataclass(frozen=True, slots=True)
class Status:
    """O que o Claude Code diz ter. enabled None: o plugin não está instalado."""

    enabled: bool | None
    errors: bool
    others: tuple[str, ...]  # outros plugins com o nome `agentic-factory`
    old: bool  # o nosso, ainda com o nome antigo
    marketplace: str | None


def folder(home: Path) -> Path:
    return home / _FOLDER


def settings_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"


def wanted_files(assets: Path, command: str, home: Path) -> dict[str, bytes]:
    return plugin_files(assets, command, home, version("agentic-factory"))


def shown(command: Sequence[str]) -> str:
    return shlex.join(["claude", *command])


# --------------------------------------------------------------------------- instalar


def registered_root(claude: str) -> Path | None:
    """A raiz que o Claude Code conhece pelo plugin, se ela ainda existir."""
    for market in _listed(Path("/"), claude, *MARKETS):
        path = Path(os.path.realpath(str(market.get("path") or market.get("source"))))
        if market.get("name") == MARKETPLACE and path.name == _FOLDER and state_path(path.parent).exists():
            return path.parent
    return None


def needs_connection(home: Path, claude: str, files: Mapping[str, bytes], state: State) -> bool:
    """Falta algo no plugin? Recusa o que impediria de ligá-lo. Não grava nada."""
    _refuse_old_entry()
    check_personal(settings_path())
    status = read_status(home, claude)
    if status.marketplace is not None and os.path.realpath(status.marketplace) != os.path.realpath(folder(home)):
        raise PermanentError(
            f"O Claude Code já tem um marketplace `{MARKETPLACE}`, em {status.marketplace}. "
            f"Tire-o e rode de novo: {shown(FORGET)}"
        )
    if status.old or _present(home) != files:
        return True
    if status.enabled and status.errors:
        raise PermanentError("O Claude Code não conseguiu carregar o plugin. Veja o motivo com: claude plugin list")
    return state.plugin is None or bool(_commands(home, status))


def connect(home: Path, claude: str, files: Mapping[str, bytes], state: State) -> None:
    """Cada passo pode repetir: uma parada no meio continua daqui na próxima vez."""
    if read_status(home, claude).old:  # antes de gravar: o Claude Code ainda acha os arquivos do plugin antigo
        _call(home, claude, UNINSTALL_OLD)
    _write(home, files)
    if state.plugin is None:
        before, backup = read(settings_path()), None
        if before is not None:
            private_dir(home / "backups")
            backup = f"backups/{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}-claude-code"
            write(home / backup, before)
        state.plugin = Plugin(str(settings_path()), backup)
        save_state(home, state)
    for command in _commands(home, read_status(home, claude)):
        _call(home, claude, command)
    status = read_status(home, claude)
    if not status.enabled or status.errors or status.old:
        raise PermanentError("O Claude Code não ligou o plugin. Veja o motivo com: claude plugin list")


def _commands(home: Path, status: Status) -> list[tuple[str, ...]]:
    commands: list[tuple[str, ...]] = []
    if status.marketplace is None:
        commands.append(("plugin", "marketplace", "add", str(folder(home)), "--scope", "user"))
    elif status.enabled is None:
        commands.append(REFRESH)  # o Claude Code pode ter guardado a lista com o nome antigo
    if status.enabled is None:
        commands.append(INSTALL)
    elif not status.enabled:
        commands.append(ENABLE)
    return commands


def _refuse_old_entry() -> None:
    """Um servidor posto à mão com o mesmo comando vence o do plugin, e a conversa usaria o antigo."""
    path = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"
    data = _json(read(path) or b"{}")
    if not isinstance(data, dict):
        raise PermanentError(f"{path} não é um JSON que eu consiga ler. Não mexi nele.")
    servers = data.get("mcpServers")
    if isinstance(servers, dict) and SERVER in servers:
        raise PermanentError(
            f"O Claude Code já tem um servidor `{SERVER}`, e ele esconderia o novo. "
            f"Tire-o e rode de novo: {shown(('mcp', 'remove', '--scope', 'user', SERVER))}"
        )


# --------------------------------------------------------------------------- desfazer


def disconnect(home: Path, state: State) -> tuple[str, bool]:
    """Devolve o que aconteceu e se settings.json ficou como era antes da factory."""
    if state.plugin is None:
        shutil.rmtree(folder(home), ignore_errors=True)
        return "A conexão com o Claude Code não chegou a ser feita.", True
    claude = shutil.which("claude")
    if claude is None:
        raise PermanentError(
            "Não achei o Claude Code, e só ele pode tirar o plugin. Instale-o antes. "
            f"Ele vai rodar:\n  {shown(UNINSTALL)}\n  {shown(FORGET)}"
        )
    status = read_status(home, claude)
    if status.old:
        _call(home, claude, UNINSTALL_OLD)
    if status.enabled is not None:
        _call(home, claude, UNINSTALL)
    if status.marketplace is not None:
        _call(home, claude, FORGET)
    status = read_status(home, claude)
    if status.old or status.enabled is not None or status.marketplace is not None:
        raise PermanentError("O Claude Code ainda mostra o plugin.")
    restored = _restore(home, state.plugin)
    shutil.rmtree(folder(home), ignore_errors=True)
    path = state.plugin.settings
    state.plugin = None
    save_state(home, state)
    if restored:
        return "As configurações do Claude Code voltaram a ser como eram.", True
    return f"{path} mudou desde a instalação, e as suas mudanças ficaram.", False


def _restore(home: Path, plugin: Plugin) -> bool:
    """Só devolve a cópia se nada além da factory mudou. Na dúvida, fica o arquivo que o Claude Code deixou."""
    path = Path(plugin.settings)
    original = None if plugin.backup is None else read(home / plugin.backup)
    current = read(path)
    if current == original:
        return True
    if plugin.backup is not None and original is None:
        return False
    kept = _without_factory(current)
    # OLD_PLUGIN_ID é o fim de PLUGIN_ID: uma busca acha os dois
    if kept is None or kept != _without_factory(original) or OLD_PLUGIN_ID.encode() in (original or b""):
        return False
    replace_personal(path, current, original)
    return True


def _without_factory(raw: bytes | None) -> dict[str, object] | None:
    """O settings.json sem o que o registro do plugin acrescenta. None: ilegível."""
    data = _json(raw or b"{}")
    if not isinstance(data, dict):
        return None
    ours = {"enabledPlugins": (PLUGIN_ID, OLD_PLUGIN_ID), "extraKnownMarketplaces": (MARKETPLACE,)}
    for table, keys in ours.items():
        entries = data.get(table)
        if isinstance(entries, dict):
            for key in keys:
                entries.pop(key, None)
            if not entries:
                del data[table]
    return data


# --------------------------------------------------------------------------- diagnóstico


def plugin_check(home: Path, assets: Path, claude: str) -> CheckItem:
    """O programa é o do caminho gravado no plugin, que é o que o Claude Code abre."""
    present = _present(home)
    server = _json(present.get(f"{PLUGIN}/.mcp.json") or b"null")
    try:
        command = str(server["mcpServers"][SERVER]["command"])  # type: ignore[index]
    except KeyError, TypeError:
        return CheckItem(_NAME, False, "ausente ou incompleto", REINSTALL)
    if not os.access(command, os.X_OK):
        return CheckItem(_NAME, False, "aponta para um programa que não está mais lá", REINSTALL)
    try:
        if present != wanted_files(assets, command, home):
            return CheckItem(_NAME, False, "diferente do que o instalador grava", REINSTALL)
        _refuse_old_entry()
        status = read_status(home, claude)
    except FactoryError as error:
        return CheckItem(_NAME, False, str(error), REINSTALL)
    if status.old:
        return CheckItem(_NAME, False, "o plugin com o nome antigo ainda está lá", REINSTALL)
    if not status.enabled:
        return CheckItem(_NAME, False, "desligado no Claude Code", REINSTALL)
    if status.errors:
        return CheckItem(_NAME, False, "o Claude Code não conseguiu carregar", "Veja o motivo: claude plugin list")
    if status.others:
        other = status.others[0]
        return CheckItem(
            _NAME, False, f"outro plugin usa o mesmo nome: {other}", f"Desligue-o: claude plugin disable {other}"
        )
    return CheckItem(_NAME, True, "ligado no Claude Code", None)


# --------------------------------------------------------------------------- Claude Code e arquivos


def read_status(home: Path, claude: str) -> Status:
    plugins = _listed(home, claude, "plugin", "list", "--json")
    markets = _listed(home, claude, *MARKETS)
    mine = next((item for item in plugins if item.get("id") == PLUGIN_ID and item.get("scope") == "user"), None)
    market = next((item for item in markets if item.get("name") == MARKETPLACE), None)
    ids = [str(item.get("id")) for item in plugins if item.get("enabled")]
    return Status(
        enabled=None if mine is None else mine.get("enabled") is True,
        errors=bool(mine and mine.get("errors")),
        others=tuple(name for name in ids if name.startswith(f"{PLUGIN}@") and name != PLUGIN_ID),
        marketplace=None if market is None else str(market.get("path") or market.get("source")),
        old=any(item.get("id") == OLD_PLUGIN_ID and item.get("scope") == "user" for item in plugins),
    )


def _listed(home: Path, claude: str, *command: str) -> list[dict[str, object]]:
    done = _run(home, claude, command)
    items = _json(done.out) if done.ok else None
    if not isinstance(items, list):
        raise TransientError(f"O Claude Code não respondeu a `{shown(command)}`. Veja se ele abre normalmente.")
    return [item for item in items if isinstance(item, dict)]


def _call(home: Path, claude: str, command: Sequence[str]) -> None:
    done = _run(home, claude, command)
    if not done.ok:
        raise TransientError(f"O Claude Code não concluiu `{shown(command)}`: {done.error}.")


def _run(home: Path, claude: str, command: Sequence[str]) -> Done:
    """Na pasta da factory: a configuração do projeto em que a pessoa está não entra na conta."""
    return run([claude, *command], timeout=120, cwd=home if home.is_dir() else Path("/"))


def _present(home: Path) -> dict[str, bytes | None]:
    """Arquivos em disco. None: link ou algo que não é arquivo comum."""
    root = folder(home)
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() and not path.is_symlink() else None
        for path in root.rglob("*")
        if not is_leftover(path) and (path.is_symlink() or not path.is_dir())
    }


def _write(home: Path, files: Mapping[str, bytes]) -> None:
    present, root = _present(home), folder(home)
    for name in present.keys() - files.keys():
        (root / name).unlink()
        for parent in (root / name).parents:
            if parent == root or any(parent.iterdir()):
                break
            parent.rmdir()
    for name, data in files.items():
        if present.get(name) != data:
            for parent in reversed((root / name).relative_to(home).parents[:-1]):
                private_dir(home / parent)
            write(root / name, data)


def _json(raw: bytes) -> object:
    try:
        return json.loads(raw)
    except ValueError:
        return None
