"""Onde estão os arquivos que acompanham o pacote, e se eles ainda são os da versão oficial."""

from __future__ import annotations

import base64
import csv
import hashlib
import sys
from pathlib import Path
from typing import Final

from factory.contracts import INSTALL_COMMAND

KIT: Final = "factory/_assets/team-factory"


def assets_dir() -> Path:
    """Pasta com team-factory/, spec-factory/, project-kit/, defaults/ e infra/."""
    here = Path(__file__).resolve().parent
    packaged = here / "_assets"
    return packaged if packaged.is_dir() else here.parents[1]


def own_root() -> Path | None:
    """A raiz em que este programa está instalado. None: uvx ou repositório aberto."""
    prefix = Path(sys.prefix)
    ours = prefix.name == "agentic-factory" and prefix.parent.name == "program"
    return prefix.parents[1] if ours else None


def kit_problems(assets: Path) -> tuple[str, ...]:
    """Arquivos diferentes do wheel. Vazio: íntegro, ou repositório aberto, em que o git é a referência."""
    changed, extra = _compare(assets)
    return tuple(sorted(path.removeprefix("factory/_assets/") for path in changed | extra))


def extra_files(assets: Path) -> tuple[Path, ...]:
    """O que está no team-factory instalado e não veio no pacote."""
    return tuple(assets.parents[1] / path for path in sorted(_compare(assets)[1]))


def kit_warning(assets: Path) -> str | None:
    """O que dizer à pessoa quando a factory instalada não é a oficial. None: íntegra."""
    problems = kit_problems(assets)
    if not problems:
        return None
    others = f" (e mais {len(problems) - 1})" if len(problems) > 1 else ""
    return (
        f"A factory não abriu o agente: {problems[0]}{others} está diferente da versão oficial.\n"
        f"Para restaurar, rode no terminal e escolha Consertar: {INSTALL_COMMAND}\n"
        "Depois, escolha tentar de novo."
    )


def _compare(assets: Path) -> tuple[set[str], set[str]]:
    """(mudados ou ausentes, a mais no team-factory), pelo RECORD, em que o build grava o hash de cada arquivo."""
    if assets.name != "_assets":
        return set(), set()
    site = assets.parents[1]
    try:
        (record,) = site.glob("agentic_factory-*.dist-info/RECORD")
        with record.open(encoding="utf-8", newline="") as file:
            official = {path: digest for path, digest, _ in csv.reader(file) if path.startswith("factory/")}
        present = {path.relative_to(site).as_posix() for path in (site / KIT).rglob("*") if _is_entry(path)}
    except (OSError, ValueError) as error:
        return {f"registro da instalação ({type(error).__name__})"}, set()
    if not any(path.startswith(f"{KIT}/") for path in official):
        return {"registro da instalação (sem o team-factory)"}, set()
    changed = {
        path for path, digest in official.items() if not is_leftover(Path(path)) and _digest(site, path) != digest
    }
    return changed, present - official.keys()


def is_leftover(path: Path) -> bool:
    """Sobra do Python ou do Finder, que ninguém lê como agente nem como skill."""
    return "__pycache__" in path.parts or path.name == ".DS_Store"


def _is_entry(path: Path) -> bool:
    return not is_leftover(path) and (path.is_symlink() or not path.is_dir())


def _digest(site: Path, path: str) -> str | None:
    try:
        raw = hashlib.sha256((site / path).read_bytes()).digest()
    except OSError:
        return None
    return f"sha256={base64.urlsafe_b64encode(raw).rstrip(b'=').decode()}"
