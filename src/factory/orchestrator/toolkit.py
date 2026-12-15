"""Comandos confirmados, dependências, limites do ambiente e o ambiente de cada agente. Nenhuma linguagem aqui.

O que depende de linguagem fica na tabela de pacotes (`Ports.packages`). Este módulo só lê o commit, guarda em disco o
que já foi conferido e monta o pedido. A pasta `cache/<run>` é do run: sai quando ele termina.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Final

from factory.contracts import (
    VERIFICATION_STEPS,
    DependencyReport,
    DependencyStatus,
    FetchResult,
    FetchStatus,
    Limit,
    LimitKind,
    ProjectCommands,
    Run,
    Scenario,
    StepName,
    Toolchain,
)
from factory.documents import command_scenarios, program_limits
from factory.documents.commands import all_programs
from factory.orchestrator.folder import RunFolder
from factory.orchestrator.ports import Ports

_LOG = logging.getLogger(__name__)

NO_COMMANDS: Final = ProjectCommands(None, (), (), ())
MAX_ROOT_FILES: Final = 300
MAX_ROOT_BYTES: Final = 2_000_000
PACKAGES_REASON: Final = "dependency:packages Não foi possível baixar ou conferir as dependências. O run volta sozinho."
_RUN_ID: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class Toolkit:
    def __init__(self, ports: Ports, folder: RunFolder) -> None:
        self.ports = ports
        self.folder = folder

    # ----------------------------------------------------------------------- comandos

    @staticmethod
    def commands(run: Run) -> ProjectCommands:
        """Os do plano aprovado. Plano sem eles: nenhum, e o teste do projeto fica "não verificado"."""
        return run.plan.commands if run.plan is not None and run.plan.commands is not None else NO_COMMANDS

    def program(self, run: Run) -> str | None:
        install = self.commands(run).install
        return install.argv[0] if install is not None else None

    def scenarios(self, run: Run, limits: tuple[Limit, ...]) -> tuple[Scenario, ...]:
        """Os comandos como cenários. Sem as dependências preparadas ou sem um programa, nenhum comando prova nada."""
        common = tuple(dict.fromkeys(item.kind for item in limits if item.kind is not LimitKind.LOCAL_PORT))
        return tuple(
            replace(item, needs=tuple(dict.fromkeys((*item.needs, *common))))
            for item in command_scenarios(self.commands(run))
        )

    # ----------------------------------------------------------------------- limites

    def limits(self, run: Run, repo: Path, sha: str) -> tuple[Limit, ...]:
        """Os limites deste commit, com o motivo. Guardado por SHA: mudar o plano não muda o commit."""
        note = f"limits/{sha}"
        known = self.folder.load(note)
        if known is None:
            commands = self.commands(run)
            found = [
                *self.ports.packages.limits(commands, list(self.ports.workspace.files_at(repo, sha))),
                *program_limits(commands, reachable=(self.ports.home / "tools",)),
            ]
            known = [{"kind": item.kind, "detail": item.detail} for item in found]
            self.folder.save(note, known)
        return tuple(Limit(LimitKind(item["kind"]), str(item["detail"])) for item in known)

    def harness_limits(self, run: Run, roles: Mapping[StepName, str]) -> tuple[LimitKind, ...]:
        """O que a proteção de cada harness em uso não deixa provar. Uma consulta por run."""
        known = self.folder.load("harness-limits")
        if known is None:
            found: list[str] = []
            for name in dict.fromkeys(roles[kind] for kind in VERIFICATION_STEPS if kind in roles):
                harness = self.ports.harnesses.get(name)
                if harness is not None:
                    found += [kind.value for kind in harness.probe().limits]
            known = list(dict.fromkeys(found))
            self.folder.save("harness-limits", known)
        return tuple(LimitKind(item) for item in known)

    # ----------------------------------------------------------------------- dependências

    def fetch(self, run: Run, repo: Path, sha: str) -> FetchResult | None:
        """O código baixa, fora do sandbox, só o que o manifesto do commit pede. None: não há comando de instalar."""
        program = self.program(run)
        if program is None:
            return None
        # Repetir é barato: a pasta já pronta para o mesmo manifesto volta sem baixar de novo.
        result = self.ports.packages.fetch(program, self.root_files(repo, sha), self.cache(run.run_id) / "deps")
        if result.status is FetchStatus.READY:
            self.folder.save(f"deps/{sha}", {"deps": result.deps, "manifest_sha256": result.manifest_sha256})
        return result

    def check(self, run: Run, repo: Path, head: str, base: str) -> DependencyReport | None:
        program = self.program(run)
        if program is None:
            return None
        return self.ports.packages.check(program, self.root_files(repo, head), self.root_files(repo, base))

    def lockfile(self, run: Run) -> str:
        program = self.program(run)
        return (self.ports.packages.lockfile(program) or "") if program else ""

    def root_files(self, repo: Path, sha: str) -> dict[str, bytes]:
        """Os arquivos da raiz do commit, que é onde ficam os manifestos. Grande demais fica de fora."""
        workspace = self.ports.workspace
        names = [name for name in workspace.files_at(repo, sha) if "/" not in name][:MAX_ROOT_FILES]
        found: dict[str, bytes] = {}
        for name in names:
            content = workspace.file_at(repo, sha, name)
            if content is not None and len(content) <= MAX_ROOT_BYTES:
                found[name] = content
        return found

    # ----------------------------------------------------------------------- ambiente do agente

    def toolchain(self, run: Run, step: StepName, sha: str, online: bool = False) -> Toolchain:
        """Um cache por etapa: o Go guarda resultado de teste no cache, e o developer não pode influir no tester."""
        known = self.folder.load(f"deps/{sha}")
        deps = Path(known["deps"]) if known and known.get("deps") else None
        cache = self.cache(run.run_id) / "steps" / step.value
        return self.ports.packages.toolchain(all_programs(self.commands(run)), deps, cache, online)

    def cache(self, run_id: str) -> Path:
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError("run_id inválido")
        return self.ports.home / "cache" / run_id

    def clean(self, run_id: str) -> None:
        """Apaga `cache/<run>` inteira. O módulo do Go fica só de leitura: a permissão volta antes de apagar."""
        root = self.cache(run_id)
        if not root.is_dir() or root.is_symlink():
            return
        try:
            os.chmod(root, stat.S_IRWXU)
            for folder, names, _ in os.walk(root):
                for name in names:
                    path = os.path.join(folder, name)
                    if not os.path.islink(path):
                        os.chmod(path, stat.S_IRWXU)
            shutil.rmtree(root)
        except OSError as error:
            _LOG.warning("o cache do run %s não saiu inteiro: %s", run_id, error)


def dependency_notes(report: DependencyReport | None) -> tuple[str, ...]:
    """O que a regra de dependências não cobre vira ressalva: nunca aprovação."""
    if report is None or report.status is not DependencyStatus.NOT_COVERED:
        return ()
    return tuple(f"dependências: {reason}" for reasons in report.problems.values() for reason in reasons)
