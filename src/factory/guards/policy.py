"""Lê o access.yml. Arquivo ausente ou incompleto é erro: sem regra, nada é liberado."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from factory.contracts import InvalidContractError


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    version: int
    registries: frozenset[str]
    never_kinds: frozenset[str]
    never_paths: tuple[str, ...]
    never_words: frozenset[str]
    min_release_age_days: int
    min_project_age_days: int
    rejected: frozenset[str]


def load_policy(path: Path) -> AccessPolicy:
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        never, dependencies = data["never_match"], data["dependencies"]
        return AccessPolicy(
            version=int(data["version"]),
            registries=frozenset(data["allow"]["registries"]),
            never_kinds=frozenset(never["kinds"]),
            never_paths=tuple(never["paths"]),
            never_words=frozenset(never["words"]),
            min_release_age_days=int(dependencies["min_release_age_days"]),
            min_project_age_days=int(dependencies["min_project_age_days"]),
            rejected=frozenset(dependencies["reject"]),
        )
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
        raise InvalidContractError(f"{path.name}: regra de acesso ilegível ({type(error).__name__})") from error
