"""Adoção do spec-kit no projeto da pessoa (B-14 a B-16): planeja só com leitura e entrega em uma branch local.

O `specify init` oficial roda numa pasta vazia da factory. Do que ele gera, só entram `.specify/` e as skills
`speckit-*` do Claude Code. Arquivo que já existe na base nunca é trocado: a diferença é mostrada.
"""

from __future__ import annotations

import contextlib
import difflib
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from factory.contracts import (
    ADOPTION_PREFIX,
    FACTORY_PRESET,
    AdoptionPlan,
    CheckItem,
    Clock,
    PermanentError,
    ProjectMap,
    Workspace,
)
from factory.setup.checks import machine_checks, project_checks
from factory.setup.commands import run
from factory.setup.files import REINSTALL, private_dir
from factory.setup.project import Tree, repository_root
from factory.setup.study import build_map, find_map
from factory.setup.tools import specify_path, specify_python

TITLE: Final = "Adota o spec-kit com o preset da factory"
_KEPT: Final = re.compile(r"\.specify/.+|\.claude/skills/speckit-[a-z0-9-]+/.+")
_TIMESTAMP: Final = re.compile(r'"20\d\d-\d\d-\d\dT[\d:.]+(?:\+00:00|Z)"')
_DIFF_LIMIT: Final = 400  # linhas por arquivo; o resto a pessoa vê no próprio git


class FactorySetup:
    """Implementa ProjectSetup."""

    def __init__(self, home: Path, assets: Path, workspace: Workspace, clock: Clock) -> None:
        self._home = home
        self._assets = assets
        self._workspace = workspace
        self._clock = clock

    # ----------------------------------------------------------------------- diagnóstico

    def diagnose(self, project_path: Path | None) -> Sequence[CheckItem]:
        return [*machine_checks(self._home, self._assets), *(project_checks(project_path) if project_path else [])]

    def speckit_env(self) -> Mapping[str, str]:
        return {"SPECKIT_PYTHON_EXECUTABLE": str(specify_python(self._home))}

    # ----------------------------------------------------------------------- mapa

    def project_map(self, project_id: str, base_sha: str | None) -> ProjectMap | None:
        return find_map(self._home, project_id, base_sha)

    def map_project(self, repo: Path, base_sha: str, project_id: str) -> ProjectMap:
        return build_map(self._home, repo, base_sha, project_id)

    # ----------------------------------------------------------------------- adoção

    def plan(self, project_path: Path) -> AdoptionPlan:
        root = repository_root(project_path)
        base_branch = self._workspace.current_branch(root)
        base_sha = self._workspace.branch_head(root, base_branch) if base_branch else None
        if base_branch is None or base_sha is None:
            raise PermanentError("O projeto precisa estar em uma branch com ao menos um commit. Nada mudou.")
        tree = Tree.load(root, base_sha)
        files: dict[str, bytes] = {}
        different: dict[str, str] = {}
        for path, content in self._spec_kit().items():
            if tree.locate(path) != path:
                different[path] = f"{path}: há um link, uma pasta ou outro arquivo nesse lugar; a factory não mexe.\n"
                continue
            current = tree.read(path)
            if current is None:
                files[path] = content
            elif current != content:
                different[path] = _diff(path, current, content)
        if FACTORY_PRESET not in files:
            raise PermanentError(f"{FACTORY_PRESET} já existe na branch {base_branch}, ou o lugar dele está ocupado.")
        return AdoptionPlan(root, base_branch, base_sha, f"{ADOPTION_PREFIX}{base_sha[:12]}", files, different)

    def apply(self, plan: AdoptionPlan) -> str:
        if not plan.files:
            raise PermanentError("Não há arquivo novo para adotar. Nada mudou.")
        return self._workspace.commit_files(plan.project_path, plan.base_sha, plan.files, plan.branch, TITLE)

    def _spec_kit(self) -> dict[str, bytes]:
        """`specify init --preset` numa pasta vazia, sem rede. Só o que o B-15 permite sai daqui."""
        specify = specify_path(self._home)
        preset = self._assets / "spec-factory" / "factory-cycle"
        if not specify.exists():
            raise PermanentError(f"Falta o spec-kit da factory. {REINSTALL}")
        if not (preset / "preset.yml").is_file():
            raise PermanentError(f"A instalação da factory está sem o preset do spec-kit. {REINSTALL}")
        private_dir(self._home / "setup")
        with tempfile.TemporaryDirectory(dir=self._home / "setup") as name:
            work, fake_home = Path(name) / "project", Path(name) / "home"
            work.mkdir()
            fake_home.mkdir()
            env = {
                "HOME": str(fake_home),
                "PATH": os.environ.get("PATH", os.defpath),
                "NO_COLOR": "1",
                "LC_ALL": "en_US.UTF-8",
                "SPECKIT_PYTHON_EXECUTABLE": str(specify_python(self._home)),
            }
            argv = [str(specify), "init", "--here", "--force", "--non-interactive", "--ignore-agent-tools"]
            argv += ["--integration", "claude", "--script", "sh", "--preset", str(preset)]
            result = run(argv, timeout=120, env=env, cwd=work)
            if not result.ok:
                raise PermanentError(f"O spec-kit falhou em `init`: {result.error}. {REINSTALL}")
            return _generated(work)


def _generated(work: Path) -> dict[str, bytes]:
    """Arquivos comuns de `.specify/` e das skills `speckit-*`. A hora da geração viraria mudança a cada pedido."""
    found = {}
    for path in sorted(work.rglob("*")):
        relative = path.relative_to(work).as_posix()
        if path.is_symlink() or not path.is_file() or not _KEPT.fullmatch(relative):
            continue
        content = path.read_bytes()
        with contextlib.suppress(UnicodeDecodeError):
            content = _TIMESTAMP.sub('"2026-12-08T00:00:00+00:00"', content.decode()).encode()
        found[relative] = content
    return found


def _diff(path: str, current: bytes, wanted: bytes) -> str:
    before = current.decode("utf-8", "replace").splitlines(keepends=True)
    after = wanted.decode("utf-8", "replace").splitlines(keepends=True)
    lines = list(difflib.unified_diff(before, after, f"a/{path} (o seu, fica)", f"b/{path} (o do spec-kit, não entra)"))
    if len(lines) > _DIFF_LIMIT:
        lines = [*lines[:_DIFF_LIMIT], f"... mais {len(lines) - _DIFF_LIMIT} linhas\n"]
    return "".join(line if line.endswith("\n") else f"{line}\n" for line in lines)
