"""O que a pessoa aprova: todos os arquivos da feature, o hash de cada um, comandos, riscos, acessos, gates e limites.

Os cinco arquivos do ciclo são obrigatórios. Os opcionais do spec-kit (`research.md`, `data-model.md`, `quickstart.md`
e a pasta `contracts/`) entram quando a feature os tem: o que a pessoa leu é o que fica congelado (B-14).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Final

from factory.contracts import Gates, InvalidContractError, PlanSnapshot
from factory.documents._reader import fail
from factory.documents.commands import load_commands
from factory.documents.risks import load_assumed_risks
from factory.documents.team_build import load_team_build

FEATURE_FILES: Final = ("spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json")
OPTIONAL_FILES: Final = ("research.md", "data-model.md", "quickstart.md")
OPTIONAL_DIRS: Final = ("contracts",)
MAX_FILES: Final = 200
MAX_BYTES: Final = 5_000_000


def feature_files(feature_dir: Path) -> dict[str, Path]:
    """Nome relativo e caminho de cada arquivo que congela. Link simbólico ou nome estranho: InvalidContractError."""
    found: dict[str, Path] = {}
    for name in FEATURE_FILES:
        found[name] = _regular(feature_dir, name, required=True)
    for name in OPTIONAL_FILES:
        if (feature_dir / name).exists() or (feature_dir / name).is_symlink():
            found[name] = _regular(feature_dir, name, required=False)
    for folder in OPTIONAL_DIRS:
        root = feature_dir / folder
        if root.is_symlink():
            raise fail(folder, "pasta", "é um link simbólico.", "troque o link pela pasta de verdade.")
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            name = path.relative_to(feature_dir).as_posix()
            if path.is_symlink():
                raise fail(name, "arquivo", "é um link simbólico.", "troque o link pelo arquivo de verdade.")
            if path.is_file():
                found[name] = _regular(feature_dir, name, required=False)
    if len(found) > MAX_FILES or sum(path.stat().st_size for path in found.values()) > MAX_BYTES:
        raise fail("feature", "arquivos", "a feature tem arquivos demais ou grandes demais.", "deixe só o essencial.")
    return found


def plan_snapshot(feature_dir: Path, revision: int, gates: Gates) -> PlanSnapshot:
    hashes = {name: _digest(path) for name, path in feature_files(feature_dir).items()}
    team = load_team_build(feature_dir / "team-build.md")
    plan = (feature_dir / "plan.md").read_text(encoding="utf-8")
    return PlanSnapshot(
        revision=revision,
        files_sha256=hashes,
        access_version=team.access_version,
        gates=gates,
        limits=team.limits,
        commands=load_commands(plan),
        risks=load_assumed_risks(plan),
    )


def _regular(feature_dir: Path, name: str, required: bool) -> Path:
    path = feature_dir / name
    if any(part in ("", ".", "..") or part.startswith(".") for part in name.split("/")):
        raise fail(name, "arquivo", "o nome não é aceito.", "use nomes sem `.` no começo.")
    if path.is_symlink():
        raise fail(name, "arquivo", "é um link simbólico.", "troque o link pelo arquivo de verdade.")
    if not path.is_file():
        fix = "gere os cinco arquivos antes de aprovar." if required else "deixe só arquivos comuns."
        raise fail(name, "arquivo", f"não foi possível ler {path}.", fix)
    return path


def _digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise InvalidContractError(f"{path.name}: não foi possível ler ({exc}).") from exc
