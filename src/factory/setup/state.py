"""O que a factory pôs nesta máquina: pasta própria, cópias e o registro da instalação."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from factory.contracts import InvalidContractError, PermanentError
from factory.setup.files import read, write

STATE_SCHEMA = 1
DATA = ("runs", "deliveries", "mirrors", "cache", "maps", "factory.db", "factory.db-wal", "factory.db-shm")
_KNOWN = {"install.json", "program", "python", "tools", "backups", "secrets", "setup", "claude-plugin", *DATA}
_CLOUD = ("Desktop", "Documents", "Library/Mobile Documents", "Library/CloudStorage")


@dataclass(slots=True)
class Registration:
    """Uma entrada posta no arquivo de um harness. before_sha256 None: o arquivo não existia."""

    path: str
    command: str
    before_sha256: str | None
    after_sha256: str
    backup: str | None
    made_dir: bool


@dataclass(slots=True)
class Plugin:
    """O settings.json do Claude Code antes da factory. backup None: o arquivo não existia."""

    settings: str
    backup: str | None


@dataclass(slots=True)
class State:
    made_home: bool
    version: int = STATE_SCHEMA
    harnesses: dict[str, Registration] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)  # caminho relativo -> sha256 do que foi gravado
    plugin: Plugin | None = None


def state_path(home: Path) -> Path:
    return home / "install.json"


def load_state(home: Path) -> State | None:
    raw = read(state_path(home))
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        if data["version"] != STATE_SCHEMA:
            raise InvalidContractError(f"{state_path(home)} é de outra versão da factory.")
        registrations = {name: Registration(**item) for name, item in data["harnesses"].items()}
        plugin = None if data["plugin"] is None else Plugin(**data["plugin"])
        return State(data["made_home"], data["version"], registrations, dict(data["files"]), plugin)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise InvalidContractError(f"{state_path(home)} está ilegível.") from error


def save_state(home: Path, state: State) -> None:
    write(state_path(home), (json.dumps(asdict(state), ensure_ascii=False, indent=2) + "\n").encode())


def record(home: Path, state: State, path: Path, digest: str) -> None:
    """Anota o hash de um arquivo da raiz."""
    state.files[str(path.relative_to(home))] = digest
    save_state(home, state)


def home_names(home: Path) -> set[str]:
    """O que há na pasta, sem a sobra do Finder nem a de uma instalação morta na primeira gravação."""
    return (
        {item.name for item in home.iterdir()} - {".DS_Store", ".install.json.factory-tmp"} if home.is_dir() else set()
    )


def check_home(home: Path) -> None:
    """Recusa pasta que a factory não possa tratar como só dela. Espera o caminho real, sem `~` nem link."""
    if not re.fullmatch(r"/[\w./+@=-]*", str(home)):
        raise PermanentError("A pasta precisa de um caminho completo, sem espaço nem caractere especial.")
    person, wanted = _folded(Path(os.path.realpath(Path.home()))), _folded(home)
    if wanted == person or wanted in person.parents:
        raise PermanentError("Essa é a sua pasta pessoal, ou fica acima dela. Escolha uma pasta só para a factory.")
    for name in _CLOUD:
        if wanted.is_relative_to(_folded(person / name)):
            raise PermanentError(f"O iCloud pode copiar o que fica em ~/{name}. Escolha outra pasta.")
    for folder in (home, *home.parents):
        if _folded(folder) == person or _folded(folder) in person.parents:
            break
        if (folder / ".git").exists():
            raise PermanentError(
                f"{folder} é um repositório git. A factory guarda senhas e trabalhos, que não podem ir para lá. "
                "Escolha outra pasta."
            )
    existing = next(folder for folder in (home, *home.parents) if folder.exists())
    if not existing.is_dir():
        raise PermanentError(f"{existing} existe e não é uma pasta.")
    if not os.access(existing, os.R_OK | os.W_OK | os.X_OK):
        raise PermanentError(f"A sua conta não pode gravar em {existing}. Escolha outra pasta.")
    if home_names(home) - _KNOWN and not state_path(home).exists():
        raise PermanentError(f"{home} já tem arquivos que não são da factory. Escolha uma pasta vazia.")


def _folded(path: Path) -> Path:
    """O disco do Mac não separa maiúscula de minúscula."""
    return Path(str(path).casefold())
