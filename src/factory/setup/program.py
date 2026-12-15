"""O programa e o uv dele, dentro da raiz. Nada daqui entra no PATH da pessoa."""

from __future__ import annotations

import csv
import json
import os
import shutil
from pathlib import Path
from typing import Final

from factory.assets import extra_files, kit_problems
from factory.contracts import PermanentError, TransientError
from factory.setup.commands import run
from factory.setup.files import PRIVATE_DIR, private_dir, read, write

_INSTALL_S: Final = 900


def command(home: Path) -> Path:
    return home / "program" / "agentic-factory" / "bin" / "factory"


def installed_assets(home: Path) -> Path | None:
    found = home.glob("program/agentic-factory/lib/python*/site-packages/factory/_assets")
    return next(found, None)


# --------------------------------------------------------------------------- uv


def uv_path(home: Path) -> Path:
    return home / "tools" / "uv" / "uv"


def has_uv(home: Path, uv: Path) -> bool:
    """O uv da raiz é o que o install.sh baixou e conferiu?"""
    return all(read(uv_path(home).with_name(file.name)) == file.read_bytes() for file in _uv_files(uv))


def install_uv(home: Path, uv: Path) -> None:
    for folder in (home / "tools", uv_path(home).parent):
        private_dir(folder)
    for file in _uv_files(uv):
        write(uv_path(home).with_name(file.name), file.read_bytes(), PRIVATE_DIR)


def _uv_files(uv: Path) -> list[Path]:
    return [uv, uv.with_name("uvx")]


def uv_env(home: Path) -> dict[str, str]:
    """O Python de tudo o que o uv instala fica na raiz, e sai com ela."""
    return {**os.environ, "UV_PYTHON_INSTALL_DIR": str(home / "python"), "UV_MANAGED_PYTHON": "1"}


# --------------------------------------------------------------------------- programa


def is_installed(home: Path, assets: Path) -> bool:
    """A versão em uso é esta, íntegra e abrindo."""
    installed = installed_assets(home)
    if installed is None or not same_version(home, assets) or kit_problems(installed):
        return False
    return run([str(command(home)), "--help"], timeout=30).ok


def same_version(home: Path, assets: Path) -> bool:
    installed, ours = installed_assets(home), _files(assets)
    return installed is not None and ours is not None and ours == _files(installed)


def version(home: Path) -> str | None:
    """A versão instalada e o commit dela, que muda mesmo quando o número não muda. None: não dá para saber."""
    installed = installed_assets(home)
    info = None if installed is None else next(installed.parents[1].glob("agentic_factory-*.dist-info"), None)
    if info is None:
        return None
    number = info.name.removeprefix("agentic_factory-").removesuffix(".dist-info")
    try:
        commit = json.loads(read(info / "direct_url.json") or b"{}")["vcs_info"]["commit_id"]
    except ValueError, KeyError, TypeError:
        return number
    return f"{number} ({str(commit)[:7]})"


def install_program(home: Path, source: str) -> None:
    argv = [str(uv_path(home)), "tool", "install", "--force", "--reinstall", "--link-mode", "copy", "--no-config"]
    argv += ["--python", "3.14", "--exclude-newer", "7 days", source]
    # O uv sempre cria um link do comando. Dentro da raiz, ele não chega ao PATH.
    folders = {"UV_TOOL_DIR": str(home / "program"), "UV_TOOL_BIN_DIR": str(home / "tools" / "bin")}
    done = run(argv, timeout=_INSTALL_S, env=uv_env(home) | folders)
    if not done.ok:
        raise TransientError(f"O programa não foi instalado: {done.error}. Veja a sua internet e o espaço no disco.")
    installed = installed_assets(home)
    for path in extra_files(installed) if installed else ():
        path.unlink()  # o uv repõe o que mudou ou faltou, mas pode deixar arquivo que não é dele
    if installed is None or kit_problems(installed):
        raise PermanentError("O programa instalado ficou diferente da versão oficial.")


def remove_program(home: Path) -> None:
    for name in ("program", "python"):
        shutil.rmtree(home / name, ignore_errors=True)


def old_commands(home: Path) -> list[Path]:
    """Links `factory` que a v0.1.0-rc.1 pôs no PATH. Só os que apontam para esta raiz: o de outra origem fica."""
    folders = [Path.home() / ".local" / "bin", *map(Path, filter(None, os.environ.get("PATH", "").split(os.pathsep)))]
    links = [folder / "factory" for folder in dict.fromkeys(folders)]
    ours = os.path.realpath(command(home))  # vale mesmo com o programa já apagado
    return [link for link in links if link.is_symlink() and os.path.realpath(link) == ours]


def _files(assets: Path) -> dict[str, str] | None:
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
