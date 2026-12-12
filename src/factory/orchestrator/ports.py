"""As peças que o executor recebe prontas. Ele não cria nem conhece nenhum adaptador."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from factory.contracts import (
    AccessKind,
    AccessStatus,
    Clock,
    CommandRunner,
    DependencyGuard,
    ExecutorRegistry,
    ExtraAccess,
    GitHub,
    Harness,
    History,
    Orca,
    Redactor,
    SecretScanner,
    StepName,
    Verifier,
    Workspace,
)


@dataclass(frozen=True)
class Ports:
    home: Path
    assets: Path
    registry: ExecutorRegistry
    harnesses: Mapping[str, Harness]
    orca: Orca
    github: GitHub
    workspace: Workspace
    history: History
    clock: Clock
    verifiers: Mapping[StepName, Verifier]
    dependencies: DependencyGuard
    secrets: SecretScanner
    redactor: Redactor
    commands: CommandRunner
    access_rule: Callable[[AccessKind, str, Sequence[ExtraAccess]], AccessStatus]
