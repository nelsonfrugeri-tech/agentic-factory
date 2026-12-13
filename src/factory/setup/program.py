"""O programa dentro da raiz, instalado pelo uv, e o link `factory` que o uv põe no PATH."""

from __future__ import annotations

import csv
import os
import shutil
import sys
from pathlib import Path
from typing import Final

from factory.assets import INSTALL_COMMAND, kit_problems
from factory.contracts import PermanentError, TransientError
from factory.setup.commands import run
from factory.setup.state import state_path

SOURCE: Final = "FACTORY_SOURCE"  # de onde instalar; quem informa é o install.sh
_INSTALL_S: Final = 900


def command(home: Path) -> Path:
    return home / "program" / "agentic-factory" / "bin" / "factory"


def installed_assets(home: Path) -> Path | None:
    found = home.glob("program/agentic-factory/lib/python*/site-packages/factory/_assets")
    return next(found, None)


def uv_env(home: Path) -> dict[str, str]:
    """O Python de tudo o que o uv instala fica na raiz, e sai com ela."""
    return {**os.environ, "UV_PYTHON_INSTALL_DIR": str(home / "python"), "UV_MANAGED_PYTHON": "1"}


def find_uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        raise PermanentError(f"Não achei o uv. Rode: {INSTALL_COMMAND}")
    return uv


def bin_dir() -> Path:
    """Onde o uv põe o link `factory`."""
    uv = shutil.which("uv")
    shown = run([uv, "tool", "dir", "--bin"], timeout=30).text.strip() if uv else ""
    return Path(shown or Path.home() / ".local" / "bin")


def current_root() -> Path | None:
    """A raiz de quem já tem a factory, achada pelo link."""
    for link in _commands():
        root = _root_of(link)
        if root is not None and state_path(root).exists():
            return root
    return None


def refuse_other_command() -> None:
    """Um `factory` de outra origem seria substituído pelo uv, ou seria aberto no lugar do nosso."""
    for path in _commands():
        if _root_of(path) is None:
            raise PermanentError(
                f"Já existe um comando `factory` que não é este, em {path}. Tire-o ou mude o nome dele e rode de novo."
            )


def is_installed(home: Path, assets: Path) -> bool:
    """A versão em uso é a que está na raiz, íntegra e com o link."""
    installed, ours = installed_assets(home), _version(assets)
    if installed is None or ours is None or ours != _version(installed) or kit_problems(installed):
        return False
    return _root_of(bin_dir() / "factory") == home and command(home).exists()


def install_program(home: Path, source: str) -> None:
    argv = [find_uv(), "tool", "install", "--force", "--reinstall", "--link-mode", "copy", "--no-config"]
    argv += ["--python", "3.14", "--exclude-newer", "7 days", source]
    done = run(argv, timeout=_INSTALL_S, env=uv_env(home) | {"UV_TOOL_DIR": str(home / "program")})
    if not done.ok:
        raise TransientError(f"O programa não foi instalado: {done.error}. Confira a internet e rode de novo.")
    installed = installed_assets(home)
    if installed is None or kit_problems(installed):
        raise PermanentError("O programa instalado está diferente da versão oficial. Rode o mesmo comando de novo.")


def remove_program(home: Path) -> None:
    for link in _commands():
        if link.is_symlink() and _root_of(link) == home:
            link.unlink()
    for name in ("program", "python"):
        shutil.rmtree(home / name, ignore_errors=True)


def _commands() -> list[Path]:
    """O `factory` do PATH e o da pasta do uv, sem o do ambiente em que este programa roda pelo uvx."""
    folders = [bin_dir(), *map(Path, os.environ.get("PATH", "").split(os.pathsep))]
    own = os.path.realpath(Path(sys.prefix) / "bin")
    paths = [folder / "factory" for folder in dict.fromkeys(folders) if os.path.realpath(folder) != own]
    return [path for path in paths if path.is_symlink() or (path.is_file() and os.access(path, os.X_OK))]


def _root_of(path: Path) -> Path | None:
    """A raiz a que este `factory` pertence, mesmo com o programa já apagado. None: não é da factory."""
    target = Path(os.path.realpath(path))
    home = target.parents[3] if len(target.parents) > 3 else target
    return home if target == command(home) else None


def _version(assets: Path) -> dict[str, str] | None:
    """Hash de cada arquivo do pacote, para comparar duas instalações. None: repositório aberto."""
    if assets.name != "_assets":
        return None
    try:
        (record,) = assets.parents[1].glob("agentic_factory-*.dist-info/RECORD")
        with record.open(encoding="utf-8", newline="") as file:
            rows = [row for row in csv.reader(file) if row[0].startswith("factory/") or row[0].endswith("/METADATA")]
    except OSError, ValueError, IndexError:
        return None
    return {row[0]: row[1] for row in rows if "__pycache__" not in row[0]}
