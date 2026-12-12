"""O que a factory pôs nesta máquina: pasta própria, cópias e o registro da instalação."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from factory.contracts import InvalidContractError, PermanentError
from factory.setup.files import read, write

STATE_SCHEMA = 2
DATA = ("runs", "deliveries", "mirrors", "factory.db", "factory.db-wal", "factory.db-shm")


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
        if data["version"] < STATE_SCHEMA:
            raise InvalidContractError(
                f"{state_path(home)} é de uma versão antiga. Mude o nome desse arquivo e rode: factory install"
            )
        if data["version"] > STATE_SCHEMA:
            raise InvalidContractError(f"{state_path(home)} é de uma versão mais nova. Atualize a factory.")
        registrations = {name: Registration(**item) for name, item in data["harnesses"].items()}
        plugin = None if data["plugin"] is None else Plugin(**data["plugin"])
        return State(data["made_home"], data["version"], registrations, dict(data["files"]), plugin)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise InvalidContractError(f"{state_path(home)} está ilegível. Nada foi mudado.") from error


def save_state(home: Path, state: State) -> None:
    write(state_path(home), (json.dumps(asdict(state), ensure_ascii=False, indent=2) + "\n").encode())


def home_names(home: Path) -> set[str]:
    """O que há na pasta, sem a sobra de uma instalação morta na primeira gravação."""
    return {item.name for item in home.iterdir()} - {".install.json.factory-tmp"} if home.is_dir() else set()


def check_home(home: Path) -> None:
    """Recusa pasta que a factory não possa tratar como só dela."""
    if not home.is_absolute() or re.search(r"\s", str(home)):
        raise PermanentError("FACTORY_HOME precisa ser um caminho completo e sem espaço.")
    person = Path(os.path.realpath(Path.home()))
    real = Path(os.path.realpath(home))
    if real == person or real in person.parents:
        raise PermanentError("FACTORY_HOME não pode ser a sua pasta pessoal. Escolha uma pasta só para a factory.")
    if not home.exists():
        return
    if not home.is_dir():
        raise PermanentError(f"{home} existe e não é uma pasta.")
    known = {"install.json", "tools", "backups", "secrets", "setup", "claude-plugin", *DATA}
    names = home_names(home)
    if names and not names & known:
        raise PermanentError(f"{home} já tem arquivos que não são da factory. Escolha uma pasta vazia.")
