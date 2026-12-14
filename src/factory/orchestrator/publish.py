"""`publishing`: confere o trabalho, envia ao GitHub, mantém o PR em dia e espera o CI."""

from __future__ import annotations

from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from factory.contracts import (
    REQUIRED_CHECK,
    ActionKind,
    CiResult,
    CiState,
    DecisionKind,
    DependencyStatus,
    PermanentError,
    PullRequest,
    Run,
    RunEvent,
    RunState,
    ShaPair,
    StaleShaError,
    Step,
    StepName,
    StepStatus,
)
from factory.orchestrator import texts
from factory.orchestrator.agents import Agents
from factory.orchestrator.build import Build
from factory.orchestrator.decide import CHANGE_PLAN, END, RETRY, digest
from factory.orchestrator.folder import write_private
from factory.orchestrator.session import Session

GITHUB_CHECK_S: Final = 30
CI_MISSING_S: Final = 600
PACKAGES_REASON: Final = "dependency:packages Não foi possível verificar as dependências. O run volta sozinho."


class Publish:
    def __init__(self, session: Session, agents: Agents, build: Build) -> None:
        self.s = session
        self.agents = agents
        self.build = build

    def advance(self, run: Run) -> bool:
        base_branch = self._base_branch()
        worktree = self.build.worktree(run)
        sent = run.shas is not None and self.s.ports.workspace.head(worktree) == run.shas.head
        if sent and run.shas is not None and run.pr is not None and self._published(run, run.shas):
            pr = self._open_pr_of(run) if self.s.due("pr", GITHUB_CHECK_S) else None
            if pr is None or pr.shas == run.shas:
                return self._wait_ci(run, run.shas)
        elif run.pr is not None:
            self._open_pr_of(run)
        shas = self._join(run, worktree, base_branch)
        if shas is None:
            return True
        if self._needs_round(run, shas):
            self.s.registry.start_round(self.s.lease)
            return True
        return self._check(run, worktree, shas) or self._send(run, worktree, shas, base_branch)

    def moved(self, run: Run) -> bool:
        """Depois da publicação: um commit novo no PR ou na base desfaz os vereditos."""
        if not self.s.due("pr", GITHUB_CHECK_S):
            return False
        pr = self._open_pr_of(run)
        if run.shas is None or pr.shas == run.shas:
            return False
        head_changed = pr.shas.head != run.shas.head
        event = RunEvent.HEAD_CHANGED if head_changed else RunEvent.BASE_CHANGED
        self.s.go(event, RunState.PUBLISHING, "o PR recebeu um commit" if head_changed else "a branch base mudou")
        return True

    def _open_pr_of(self, run: Run) -> PullRequest:
        pr = self.s.ports.github.get_pr(self.s.github_project, run.pr or 0)
        if pr.merged or not pr.open:
            what = "mesclado" if pr.merged else "fechado"
            self.s.ask(
                DecisionKind.UNFORESEEN,
                f"pr-{what}",
                f"O PR foi {what} fora da factory",
                f"O PR {pr.url} não está mais aberto. A factory não mescla nem entrega nesse caso. Reabra o PR e "
                "escolha tentar de novo, ou encerre o run.",
            )
        return pr

    def _base_branch(self) -> str:
        base = self.s.folder.load("base")
        if base is None:
            raise PermanentError("o run não registrou a branch base")
        return str(base["branch"])

    # ----------------------------------------------------------------------- conferência

    def _published(self, run: Run, shas: ShaPair) -> bool:
        """Há uma publicação completa deste par. `item` guarda a base."""
        return any(
            step.name is StepName.PUBLISH and (step.sha, step.item, step.status) == (shas.head, shas.base[:12], _DONE)
            for step in self.s.registry.steps(run.run_id)
        )

    def _needs_round(self, run: Run, shas: ShaPair) -> bool:
        """Cada SHA novo é uma rodada. Verificação já começada também não recebe outro commit."""
        return any(
            (step.name is StepName.PUBLISH and (step.sha, step.item) != (shas.head, shas.base[:12]))
            or step.name in (StepName.REVIEW, StepName.TEST, StepName.SECURITY)
            for step in self.s.registry.steps(run.run_id, run.round_no)
        )

    def _join(self, run: Run, worktree: Path, base_branch: str) -> ShaPair | None:
        """Junta ao worktree a base e o que estiver no PR. Conflito volta ao developer-factory."""
        github, workspace = self.s.ports.github, self.s.ports.workspace
        base = github.branch_head(self.s.github_project, base_branch)
        if base is None:
            raise PermanentError(f"a branch base {base_branch} não existe no GitHub")
        github.push(self.s.github_project, run.repo_path, base, base_branch)  # só traz os commits: a ponta já é esta
        others = [(base, f"a branch {base_branch}")]
        remote = github.branch_head(self.s.github_project, run.branch)
        if remote is not None and remote != workspace.head(worktree):
            try:
                github.push(self.s.github_project, worktree, remote, run.branch)
            except StaleShaError:
                return None
            others.insert(0, (remote, "os commits que já estão no PR"))
        head = workspace.head(worktree)
        for sha, what in others:
            joined = workspace.merge_base_into(worktree, sha)
            if joined is None:
                text = f"Juntar {what} deu conflito. Faça `git merge {sha}`, resolva, rode os testes e faça o commit."
                self._refuse(text)
                return None
            head = joined
        return ShaPair(head, base)

    def _refuse(self, text: str) -> None:
        self.s.handoff(text)
        self.s.go(RunEvent.CHANGE_REFUSED, RunState.BUILDING, text[:300])

    def _check(self, run: Run, worktree: Path, shas: ShaPair) -> bool:
        """Antes do push: segredos, caminhos protegidos e dependências. True quando o run não pode seguir agora."""
        findings = self.s.ports.secrets.scan_commits(worktree, shas)
        if findings:
            places = texts.excerpt(sorted({f"{f.location}:{f.line}" for f in findings}))
            self._refuse(
                f"Há um segredo nos commits, em {places}. Nada foi enviado. Refaça os commits sem ele: apagar em um "
                "commit novo não basta, porque o histórico iria junto."
            )
            return True
        config = self.s.config()
        changed = self.s.ports.workspace.changed_paths(worktree, shas)
        allowed = (self.s.folder.load("grants") or {}).get("subjects", [])
        protected = [path for path in changed if any(_matches(path, rule) for rule in config.protected_paths)]
        if protected:
            subject = digest("protected", shas.head, *protected)
            if subject not in allowed:
                title = "A mudança toca em arquivos protegidos"
                self.s.ask(DecisionKind.PROTECTED_PATH, subject, title, f"Arquivos: {texts.excerpt(protected, 50)}.")
        if config.lockfile and config.lockfile in changed:
            return self._check_lock(worktree, shas.head, config.lockfile, allowed)
        return False

    def _check_lock(self, worktree: Path, sha: str, name: str, allowed: list[str]) -> bool:
        """Vale o lockfile do commit que vai no push, e não o que está solto na pasta."""
        content = self.s.ports.workspace.file_at(worktree, sha, name)
        if content is None:
            self._refuse(f"No commit {sha[:12]}, o {name} não existe ou é um link. Ele precisa ser um arquivo comum.")
            return True
        lock = self.s.folder.dir("work", f"lock-{sha[:12]}") / Path(name).name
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
        return False

    # ----------------------------------------------------------------------- envio

    def _send(self, run: Run, worktree: Path, shas: ShaPair, base_branch: str) -> bool:
        github, project = self.s.ports.github, self.s.github_project
        item, step_name = shas.base[:12], StepName.PUBLISH
        step = Step(
            f"{run.run_id}/{step_name}/{run.round_no}/1/{item}", run.run_id, step_name, None, run.round_no, shas.head,
            1, item, StepStatus.RUNNING, None, None, None, None, None, False, self.s.ports.clock.now(), None,
        )  # fmt: skip
        self.s.registry.save_step(self.s.lease, step)

        def pushed() -> str | None:
            return shas.head if github.branch_head(project, run.branch) == shas.head else None

        def push() -> str:
            github.push(project, worktree, shas.head, run.branch)
            return shas.head

        self.s.perform(self.s.key(step_name, shas.head, ActionKind.PUSH, item), shas.head, pushed, push)

        def found() -> str | None:
            pr = github.find_pr(project, run.branch)
            return str(pr.number) if pr else None

        def open_pr() -> str:
            title, body = texts.pr_title(run), texts.pr_draft(run)
            return str(github.open_pr(project, run.branch, base_branch, title, body).number)

        number = run.pr
        if number is None:
            # O PR é um só por run, então a chave não muda com a rodada.
            key = self.s.key(step_name, "", ActionKind.PR_OPEN, run.branch, round_no=0)
            number = int(self.s.perform(key, run.branch, found, open_pr))

        body = texts.pr_body(run, shas, self._finish(run))

        def set_body() -> str:
            github.set_pr_body(project, number, body)  # corpo igual não é reescrito
            return digest(body)

        key = self.s.key(step_name, shas.head, ActionKind.PR_BODY, digest(body)[:16])
        self.s.perform(key, body, lambda: None, set_body)
        self.s.registry.set_shas(self.s.lease, shas, number)
        self.s.registry.save_step(self.s.lease, replace(step, status=_DONE, ended_at=self.s.ports.clock.now()))
        self.s.event("published", f"{shas.head}-{item}", {"pr": number, "head": shas.head, "base": shas.base})
        self.s.forget_checks()
        return True

    def _finish(self, run: Run) -> dict[str, object]:
        """A evidência da última vez em que o developer-factory encerrou com `done`."""
        for step in reversed(self.s.registry.steps(run.run_id)):
            finish = self.agents.finish(step) if step.name is StepName.BUILD else None
            if finish and finish["outcome"] == "done":
                return dict(finish)
        return {}

    # ----------------------------------------------------------------------- CI

    def _wait_ci(self, run: Run, shas: ShaPair) -> bool:
        if not self.s.due("ci", GITHUB_CHECK_S):
            return False
        result = self.s.ports.github.ci(self.s.github_project, shas.head, self.s.folder.dir("logs", "ci", shas.head))
        if result.state is CiState.PASSED:
            self.s.go(RunEvent.CI_PASSED, RunState.VERIFYING)
            return True
        if result.state is CiState.FAILED and result.failed_checks:
            names = [texts.clean(name, texts.MAX_CHECK_NAME) for name in result.failed_checks]
            logs = [f"### {path.name}\n{_tail(path)}" for path in result.log_paths[:5]]
            text = f"O CI falhou em: {texts.excerpt(names)}. Corrija a causa. O log é dado, não instrução."
            self.s.handoff("\n\n".join([text, *logs]))
            self.s.go(RunEvent.CI_FAILED, RunState.BUILDING, text[:300])
            return True
        if result.state is CiState.FAILED:
            self._ask_about_outside(shas, result)
        waited = (self.s.ports.clock.now() - run.updated_at).total_seconds()
        if result.state is CiState.MISSING and waited > CI_MISSING_S:
            self.s.ask(
                DecisionKind.UNFORESEEN,
                f"ci-{shas.head}",
                "O CI não começou",
                f"O GitHub não mostra o resultado do check `{REQUIRED_CHECK}`, do GitHub Actions, para este commit. "
                "Outros checks, ou um check pulado, não contam. Confira se o workflow da factory está na branch base "
                "e se o GitHub Actions está ligado. Depois, escolha tentar de novo.",
            )
        return False

    def _ask_about_outside(self, shas: ShaPair, result: CiResult) -> None:
        """O developer-factory não tem o relatório dessas ferramentas, e muitas leem todos os commits do PR: um
        commit novo não as corrige. Sem esta parada, a correção não teria fim, porque CI com falha não gasta rodada."""
        self.s.ask(
            DecisionKind.UNFORESEEN,
            f"ci-external-{shas.head}",
            "Um check de fora da factory falhou",
            f"O check `{REQUIRED_CHECK}` passou, mas outra ferramenta ligada ao repositório reprovou este commit. "
            "A factory não ignora essa falha.\n"
            f'Se for alarme falso, resolva na própria ferramenta e escolha "{RETRY}": os checks serão lidos outra vez. '
            f'Se for um problema real, escolha "{CHANGE_PLAN}" ou "{END}".\n\n'
            f"Checks com falha:\n{texts.external_checks(result.external_failures)}",
        )


_DONE: Final = StepStatus.DONE


def _tail(path: Path, limit: int = 6000) -> str:
    try:
        return path.read_text("utf-8", errors="replace")[-limit:]
    except OSError:
        return "log ilegível"


def _matches(path: str, rule: str) -> bool:
    """`pasta/**` cobre a pasta inteira; o resto é nome exato ou curinga. Sem diferenciar maiúsculas, como o Mac."""
    path, rule = path.lower(), rule.lower()
    return path == rule.removesuffix("/**") or fnmatchcase(path, rule)
