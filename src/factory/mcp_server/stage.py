"""A etapa do projeto e o próximo passo (B-01), decididos só por fatos que o código confere. Sem I/O.

Quem junta os fatos é a Desk. O modelo nunca escolhe a etapa: ele lê `next_step` e segue.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Final

from factory.contracts import (
    TERMINAL_STATES,
    ConstitutionState,
    NextStep,
    Project,
    ProjectStage,
    ProjectStatus,
    Run,
    RunState,
)

_COMMENT: Final = re.compile(r"<!--.*?-->", re.DOTALL)
_MARKER: Final = re.compile(r"\[[A-Z][A-Z0-9_]*\]")
_OLD_SPECS: Final = re.compile(r"^## Specs antigas[ \t]*$", re.MULTILINE)
# Pastas do spec-kit e das specs. Arquivo rastreado fora delas é código que existe, e pede o modo Study.
NOT_CODE: Final = (".specify/", ".claude/", "specs/")


@dataclass(frozen=True, slots=True)
class Facts:
    """O que a Desk leu do disco, do Git e do banco. None quer dizer "não há"."""

    has_commit: bool
    branch: str | None  # None: HEAD solto
    base_sha: str | None
    project: Project | None
    spec_kit: bool  # o preset está em commit na base
    existing_code: bool
    mapped: bool  # há done.json de um mapa deste projeto
    committed: bytes | None  # a constitution em commit na base, se é um arquivo comum
    on_disk: bytes | None  # a da pasta, se é um arquivo comum e sem link
    run: Run | None  # o run deste projeto fora de rascunho e não terminado
    draft: Run | None


def constitution_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def has_marker(content: bytes) -> bool:
    """Ainda é o modelo: sobra um espaço como [PROJECT_NAME] fora dos comentários."""
    return _MARKER.search(_COMMENT.sub("", content.decode("utf-8", "replace"))) is not None


def has_old_specs_rule(content: bytes) -> bool:
    """B-31: a constitution traz a regra das specs antigas."""
    return _OLD_SPECS.search(content.decode("utf-8", "replace")) is not None


def constitution_state(facts: Facts) -> ConstitutionState:
    if facts.committed is None:
        return ConstitutionState.MISSING
    if has_marker(facts.committed):
        return ConstitutionState.TEMPLATE
    approved = facts.project.constitution_sha256 if facts.project else None
    if approved is None:
        return ConstitutionState.WAITING
    if approved != constitution_sha256(facts.committed):
        return ConstitutionState.CHANGED
    return ConstitutionState.APPROVED


def project_status(facts: Facts) -> ProjectStatus:
    state = constitution_state(facts)
    uncommitted = facts.on_disk != facts.committed
    stage = ProjectStage.DEVELOPMENT if state is ConstitutionState.APPROVED else ProjectStage.ONBOARDING
    return ProjectStatus(
        project=facts.project,
        stage=stage,
        constitution=state,
        spec_kit=facts.spec_kit,
        existing_code=facts.existing_code,
        base_branch=facts.branch,
        uncommitted=uncommitted,
        next_step=_next_step(facts, state, uncommitted),
    )


def _next_step(facts: Facts, state: ConstitutionState, uncommitted: bool) -> NextStep:
    if not facts.has_commit:
        return NextStep.START_GIT
    if facts.branch is None:
        return NextStep.PICK_BRANCH
    if not facts.spec_kit:
        return NextStep.ADOPT_SPEC_KIT
    if facts.existing_code and not facts.mapped:
        return NextStep.STUDY
    if state in (ConstitutionState.MISSING, ConstitutionState.TEMPLATE):
        # A pessoa já escreveu e falta só o commit: mandar escrever de novo seria pedir o mesmo trabalho duas vezes.
        written = uncommitted and facts.on_disk is not None and not has_marker(facts.on_disk)
        return NextStep.COMMIT_CONSTITUTION if written else NextStep.WRITE_CONSTITUTION
    if uncommitted:
        return NextStep.COMMIT_CONSTITUTION
    if state is not ConstitutionState.APPROVED:
        return NextStep.SIGN_CONSTITUTION
    if facts.run is not None:
        return NextStep.BUILDING
    if facts.draft is not None:
        return NextStep.BUILDING if facts.draft.plan is not None else NextStep.PLAN
    return NextStep.NEW_FEATURE


def running(run: Run | None, project_id: str | None) -> Run | None:
    """O run ativo, se é deste projeto e já saiu do rascunho."""
    if run is None or run.project_id != project_id or run.state is RunState.DRAFT or run.state in TERMINAL_STATES:
        return None
    return run
