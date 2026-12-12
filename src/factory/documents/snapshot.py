"""O que a pessoa aprova: os cinco arquivos, o hash de cada um, os acessos, os gates e os limites."""

from __future__ import annotations

import hashlib
from pathlib import Path

from factory.contracts import Gates, PlanSnapshot
from factory.documents._reader import fail
from factory.documents.team_build import load_team_build

FEATURE_FILES = ("spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json")


def plan_snapshot(feature_dir: Path, revision: int, gates: Gates) -> PlanSnapshot:
    hashes: dict[str, str] = {}
    for name in FEATURE_FILES:
        path = feature_dir / name
        try:
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise fail(
                name, "arquivo", f"não foi possível ler {path} ({exc}).", "gere os cinco arquivos antes de aprovar."
            ) from exc
    team = load_team_build(feature_dir / "team-build.md")
    return PlanSnapshot(
        revision=revision,
        files_sha256=hashes,
        access_version=team.access_version,
        gates=gates,
        limits=team.limits,
    )
