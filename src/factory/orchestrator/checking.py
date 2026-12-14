"""`checking`: junta a base local, confere o trabalho antes dos verificadores e vigia a base e a branch até o aceite."""

from __future__ import annotations

from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from factory.contracts import (
    POLL_SECONDS,
    PROTECTED_PATHS,
    VERIFICATION_STEPS,
    DecisionKind,
    DependencyStatus,
    InvalidContractError,
    PermanentError,
    Run,
    RunEvent,
    RunState,
    ShaPair,
    Step,
    StepName,
    StepStatus,
)
from factory.orchestrator import texts
from factory.orchestrator.build import Build
from factory.orchestrator.decide import digest
from factory.orchestrator.folder import write_private
from factory.orchestrator.session import Session

PACKAGES_REASON: Final = "dependency:packages Não foi possível verificar as dependências. O run volta sozinho."


class Checking:
    def __init__(self, session: Session, build: Build) -> None:
        self.s = session
        self.build = build

    def advance(self, run: Run) -> bool:
        """Repetir depois de uma queda é seguro: a junção desfaz a sobra dela, e a etapa CHECK marca o que já passou."""
        worktree = self.build.worktree(run)
        workspace = self.s.ports.workspace
        if workspace.current_branch(worktree) != run.branch:
            return self._refuse(
                f"A pasta de trabalho saiu da branch `{run.branch}`, e só o que está nela é entregue. Volte a ela, "
                "leve os seus commits e encerre de novo."
            )
        base = self._tip(run, run.base_branch)
        head = workspace.merge_base_into(worktree, base)
        if head is None:
            return self._refuse(
                f"Juntar a branch `{run.base_branch}` deu conflito. Faça `git merge {base}`, resolva, rode os testes e "
                "faça o commit."
            )
        shas = ShaPair(head, base)
        if self._needs_round(run, shas):
            self.s.registry.start_round(self.s.lease)
            return True
        if not self._checked(run, shas):
            if self._stopped(worktree, shas):
                return True
            self._mark(run, shas)
        self.s.registry.set_shas(self.s.lease, shas)
        self.s.go(RunEvent.CHECKED, RunState.VERIFYING)
        return True

    def moved(self, run: Run) -> bool:
        """Um commit novo na branch do run ou na base desfaz a verificação e as respostas dos gates."""
        if run.shas is None:
            raise InvalidContractError("não há SHAs conferidos para vigiar")
        if not self.s.due("watch", POLL_SECONDS):
            return False
        if self._tip(run, run.branch) != run.shas.head:
            self.s.go(RunEvent.HEAD_CHANGED, RunState.CHECKING, "A branch do run recebeu um commit.")
            return True
        if self._tip(run, run.base_branch) != run.shas.base:
            self.s.go(RunEvent.BASE_CHANGED, RunState.CHECKING, f"A branch {run.base_branch} mudou.")
            return True
        return False

    def _tip(self, run: Run, branch: str) -> str:
        sha = self.s.ports.workspace.branch_head(run.repo_path, branch)
        if sha is None:
            raise PermanentError(
                f"A branch `{branch}` não existe mais neste repositório, e o run depende dela. Crie a branch de novo "
                "com este nome e escolha tentar de novo, ou encerre."
            )
        return sha

    # ----------------------------------------------------------------------- rodadas

    def _checked(self, run: Run, shas: ShaPair) -> bool:
        """Este par já passou pela conferência inteira. `item` guarda a base."""
        return any(
            step.name is StepName.CHECK and (step.sha, step.item) == (shas.head, shas.base[:12])
            for step in self.s.registry.steps(run.run_id)
        )

    def _needs_round(self, run: Run, shas: ShaPair) -> bool:
        """Cada par novo é uma rodada: a verificação já começada não recebe outro commit."""
        return any(
            (step.name is StepName.CHECK and (step.sha, step.item) != (shas.head, shas.base[:12]))
            or (step.name in VERIFICATION_STEPS and run.shas != shas)
            for step in self.s.registry.steps(run.run_id, run.round_no)
        )

    def _mark(self, run: Run, shas: ShaPair) -> None:
        item, name, now = shas.base[:12], StepName.CHECK, self.s.ports.clock.now()
        step = Step(
            f"{run.run_id}/{name}/{run.round_no}/1/{item}", run.run_id, name, None, run.round_no, shas.head, 1, item,
            StepStatus.DONE, None, None, None, None, None, False, now, now,
        )  # fmt: skip
        self.s.registry.save_step(self.s.lease, step)

    # ----------------------------------------------------------------------- conferência

    def _refuse(self, text: str) -> bool:
        self.s.handoff(text)
        self.s.go(RunEvent.CHANGE_REFUSED, RunState.BUILDING, text[:300])
        return True

    def _stopped(self, worktree: Path, shas: ShaPair) -> bool:
        """Segredos, caminhos protegidos e dependências. True quando o run não pode seguir agora."""
        findings = self.s.ports.secrets.scan_commits(worktree, shas)
        if findings:
            places = texts.excerpt(sorted({f"{f.location}:{f.line}" for f in findings}))
            return self._refuse(
                f"Há um segredo nos commits, em {places}. Refaça os commits sem ele: apagar em um commit novo não "
                "basta, porque o histórico iria junto."
            )
        changed = self.s.ports.workspace.changed_paths(worktree, shas)
        allowed = (self.s.folder.load("grants") or {}).get("subjects", [])
        protected = [path for path in changed if any(_matches(path, rule) for rule in PROTECTED_PATHS)]
        if protected:
            subject = digest("protected", shas.head, *protected)
            if subject not in allowed:
                title = "A mudança toca em arquivos protegidos"
                self.s.ask(DecisionKind.PROTECTED_PATH, subject, title, f"Arquivos: {texts.excerpt(protected, 50)}.")
        lockfile = self.s.config().lockfile
        return lockfile in changed and self._check_lock(worktree, shas, lockfile, allowed)

    def _check_lock(self, worktree: Path, shas: ShaPair, name: str, allowed: list[str]) -> bool:
        """Vale o lockfile do commit, e não o que está solto na pasta."""
        content = self.s.ports.workspace.file_at(worktree, shas.head, name)
        if content is None:
            return self._refuse(
                f"No commit {shas.head[:12]}, o {name} não existe ou é um link. Ele precisa ser um arquivo comum."
            )
        lock = self.s.folder.dir("work", f"lock-{shas.head[:12]}") / Path(name).name
        write_private(lock, content)
        base = self.s.folder.root / "base" / "lockfile"
        report = self.s.ports.dependencies.check(lock, base if base.is_file() else None)
        if report.status is DependencyStatus.UNVERIFIABLE:
            self.s.go(RunEvent.DEPENDENCY_DOWN, RunState.PAUSED, PACKAGES_REASON)
            return True
        subject = digest("dependency", report.subject_sha256)
        if report.status is DependencyStatus.VIOLATION and subject not in allowed:
            lines = [f"- {package}: {'; '.join(reasons)}" for package, reasons in report.problems.items()]
            title = "Uma dependência nova não passou na regra"
            self.s.ask(DecisionKind.DEPENDENCY, subject, title, "\n".join(lines))
        self.s.folder.save(f"dependencies/{shas.head}", report)
        return False


def _matches(path: str, rule: str) -> bool:
    """`pasta/**` cobre a pasta inteira; o resto é nome exato ou curinga. Sem diferenciar maiúsculas, como o Mac."""
    path, rule = path.lower(), rule.lower()
    return path == rule.removesuffix("/**") or fnmatchcase(path, rule)
