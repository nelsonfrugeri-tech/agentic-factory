"""Onde estão os arquivos que acompanham o pacote: agentes, skills, preset, modelos do projeto e padrões."""

from __future__ import annotations

from pathlib import Path


def assets_dir() -> Path:
    """Pasta com agent-kit/, spec-kit-preset/, project-kit/, defaults/ e infra/."""
    here = Path(__file__).resolve().parent
    packaged = here / "_assets"
    return packaged if packaged.is_dir() else here.parents[1]
