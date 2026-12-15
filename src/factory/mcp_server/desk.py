"""O trabalho por trás das tools da pessoa, sem nada de MCP."""

import logging
import os
import re
import unicodedata
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

import yaml

from factory.contracts import (
    CONSTITUTION_PATH,
    FACTORY_PRESET,
    TERMINAL_STATES,
    Clock,
    ErrorCode,
    ExecutorLauncher,
    FactoryError,
    Gates,
    Harness,
    HarnessInfo,
    History,
    InvalidContractError,
    Orca,
    PendingDecision,
    PermanentError,
    PersonRegistry,
    PlanSnapshot,
    ProjectSetup,
    Run,
    RunState,
    TeamBuild,
    Workspace,
)
from factory.documents import check_feature, load_team_build, plan_snapshot
from factory.mcp_server.envelope import ToolFailure, wrong_state
from factory.mcp_server.stage import NOT_CODE, Facts, running

PROBE_CACHE_MS: Final = 60_000
PLAN_FILES: Final = ("spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json")
_LOG: Final = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PlanSubject:
    """O plano exatamente como a pessoa vai ver. O conteúdo está congelado na pasta do run."""

    run: Run
    folder: Path
    snapshot: PlanSnapshot
    team: TeamBuild
    decision: PendingDecision


@dataclass(slots=True)
class Desk:
    home: Path
    assets: Path
    registry: PersonRegistry
    launcher: ExecutorLauncher
    harnesses: Mapping[str, Harness]
    orca: Orca
    history: History
    setup: ProjectSetup
    workspace: Workspace
    clock: Clock
    _probed: tuple[int, tuple[HarnessInfo, ...]] | None = field(default=None, init=False)

    # ----------------------------------------------------------------------- executor

    def wake(self, run_id: str | None = None) -> None:
        """Religa o executor que morreu."""
        try:
            run = self.registry.active_run()
            if run is None and run_id is not None:  # plano confirmado que nenhum executor leu ainda
                named = self.registry.get_run(run_id)
                run = named if named and named.state is RunState.DRAFT and named.plan else None
        except FactoryError as error:
            _LOG.warning("não foi possível consultar o run: %s", error)
            return
        if run is not None:
            self.start(run.run_id)

    def start(self, run_id: str) -> bool:
        """Nunca levanta: a resposta da pessoa já está gravada, e a próxima tool tenta de novo."""
        try:
            return self.launcher.ensure_running(run_id)
        except Exception:
            _LOG.exception("não foi possível abrir o executor")
            return False

    # ----------------------------------------------------------------------- consulta

    def run(self, run_id: str) -> Run:
        run = self.registry.get_run(run_id)
        if run is None:
            raise ToolFailure(ErrorCode.NOT_FOUND, f"Não encontrei o run {run_id}.")
        return run

    def run_or_active(self, run_id: str | None) -> Run:
        if run_id is not None:
            return self.run(run_id)
        run = self.registry.active_run()
        if run is None:
            text = "Não há run em andamento. Para ver um rascunho ou um run antigo, diga o número dele."
            raise ToolFailure(ErrorCode.NOT_FOUND, text)
        return run

    def unfinished(self, run_id: str) -> Run:
        run = self.run(run_id)
        if run.state in TERMINAL_STATES:
            raise ToolFailure(ErrorCode.WRONG_STATE, f"O run {run_id} já terminou ({run.state.value}).")
        return run

    def harness_infos(self) -> tuple[HarnessInfo, ...]:
        now = self.clock.monotonic_ms()
        if self._probed is None or now - self._probed[0] > PROBE_CACHE_MS:
            with ThreadPoolExecutor() as pool:
                self._probed = (now, tuple(pool.map(lambda harness: harness.probe(), self.harnesses.values())))
        return self._probed[1]

    def access_version(self) -> int:
        try:
            data: Any = yaml.safe_load((self.assets / "defaults" / "access.yml").read_text(encoding="utf-8"))
            return int(data["version"])
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
            raise InvalidContractError("access.yml da factory está ilegível; reinstale a factory") from error

    def report_page(self, run: Run, round_no: int | None) -> Path | None:
        folder = self.home / "runs" / run.run_id / "reports" / "security"
        rounds = [round_no] if round_no is not None else range(run.round_no, -1, -1)
        pages = (folder / str(number) / "index.html" for number in rounds)
        return next((page for page in pages if page.is_file()), None)

    # ----------------------------------------------------------------------- projeto

    def facts(self, folder: Path) -> tuple[Path, str, Facts]:
        """(raiz, primeiro commit, fatos). Só lê: nada aqui grava no projeto nem no banco."""
        located = self._locate(folder)
        if located is None or not located[1]:
            root = folder if located is None else located[0]
            return root, "", Facts(False, None, None, None, False, False, False, None, None, None, None)
        root, first = located
        project = self.registry.find_project(root, first)
        branch = self.workspace.current_branch(root)
        base = self.workspace.branch_head(root, branch) if branch else None
        if branch is None or base is None:
            return root, first, Facts(True, None, None, project, False, False, False, None, None, None, None)
        files = self.workspace.files_at(root, base)
        project_id = project.project_id if project else None
        facts = Facts(
            has_commit=True,
            branch=branch,
            base_sha=base,
            project=project,
            spec_kit=self.workspace.file_at(root, base, FACTORY_PRESET) is not None,
            existing_code=any(not path.startswith(NOT_CODE) for path in files),
            mapped=project_id is not None and self.setup.project_map(project_id, None) is not None,
            committed=self.workspace.file_at(root, base, CONSTITUTION_PATH),
            on_disk=_regular_file(root, CONSTITUTION_PATH),
            run=running(self.registry.active_run(), project_id),
            draft=self.registry.draft_of(project_id) if project_id else None,
        )
        return root, first, facts

    def _locate(self, folder: Path) -> tuple[Path, str] | None:
        """None: a pasta não é de um repositório. Subpasta de outro, ou Git com defeito, é recusada com a explicação."""
        try:
            return self.workspace.locate_project(folder)
        except PermanentError:
            if any(os.path.lexists(path / ".git") for path in (folder, *folder.parents)):
                raise
            return None

    def write_private(self, path: Path, content: bytes) -> None:
        _write_private(path, content)

    # ----------------------------------------------------------------------- discovery

    def next_feature(self, project: Path, idea: str) -> str:
        """NNN-nome, com o número seguinte ao maior que já existe em specs/."""
        taken = [int(found[1]) for item in project.glob("specs/*") if (found := re.match(r"(\d{3})-", item.name))]
        words = unicodedata.normalize("NFKD", idea).encode("ascii", "ignore").decode().lower()
        slug = "-".join(re.findall(r"[a-z0-9]+", words)[:5])[:40].strip("-")
        return f"{max(taken, default=0) + 1:03d}-{slug or 'feature'}"

    def last_team(self, project_id: str) -> TeamBuild | None:
        """O time do último plano aprovado neste projeto, lido da cópia congelada."""
        for folder in sorted((self.home / "runs").glob("r-*"), reverse=True):
            run = self.registry.get_run(folder.name)
            if run is None or run.project_id != project_id or run.plan is None:
                continue
            try:
                return load_team_build(self.frozen(run.run_id, run.plan.revision) / "team-build.md")
            except InvalidContractError:
                continue
        return None

    # ----------------------------------------------------------------------- plano

    def feature_folder(self, run: Run) -> Path:
        return run.repo_path / "specs" / run.feature

    def frozen(self, run_id: str, revision: int) -> Path:
        return self.home / "runs" / run_id / "frozen" / str(revision)

    def draft(self, run_id: str) -> Run:
        run = self.run(run_id)
        if run.state is not RunState.DRAFT:
            text = f"O plano do run {run_id} já foi aprovado. Para mudar o plano, é preciso decidir isso no run."
            raise ToolFailure(ErrorCode.WRONG_STATE, text)
        return run

    def plan_problems(self, folder: Path) -> tuple[str, ...]:
        problems = check_feature(folder, self.harness_infos())
        if problems:
            return problems
        chosen, current = load_team_build(folder / "team-build.md").access_version, self.access_version()
        if chosen == current:
            return ()
        return (f"team-build.md: access.inherits usa a versão {chosen}; troque por factory-defaults@{current}.",)

    def plan_subject(self, run_id: str) -> PlanSubject:
        """Congela os arquivos e abre a decisão sobre a cópia. Assim, o que é mostrado é o que é aprovado."""
        run = self.draft(run_id)
        folder = self.feature_folder(run)
        if problems := self.plan_problems(folder):
            text = "O plano ainda não pode ser aprovado:\n- " + "\n- ".join(problems)
            raise ToolFailure(ErrorCode.INVALID_INPUT, text)
        revision = run.plan.revision + 1 if run.plan else 1
        frozen = self.frozen(run_id, revision)
        _copy_private(folder, frozen)
        snapshot = replace(plan_snapshot(frozen, revision, Gates()), goal=run.goal, base_branch=run.base_branch)
        with wrong_state():
            decision = self.registry.open_plan_decision(run_id, snapshot)
        return PlanSubject(run, folder, snapshot, load_team_build(frozen / "team-build.md"), decision)

    def plan_changed(self, subject: PlanSubject) -> bool:
        now = plan_snapshot(subject.folder, subject.snapshot.revision, Gates())
        return now.files_sha256 != subject.snapshot.files_sha256


def _copy_private(source: Path, target: Path) -> None:
    for name in PLAN_FILES:
        try:
            content = (source / name).read_bytes()
        except OSError as error:
            raise InvalidContractError(f"{name}: não foi possível ler o arquivo") from error
        _write_private(target / name, content)


def _regular_file(root: Path, relative: str) -> bytes | None:
    """O arquivo da pasta, sem seguir link em nenhuma parte do caminho."""
    path = root
    for part in relative.split("/"):
        path = path / part
        if path.is_symlink():
            return None
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


def _write_private(path: Path, content: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
        file.write(content)
    temporary.replace(path)
