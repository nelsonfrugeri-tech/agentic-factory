"""`building`: prepara o worktree, conduz o developer-factory e confere que ele entregou um commit novo."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Any

from factory.contracts import (
    AccessKind,
    AdviceOutcome,
    AdvisorAction,
    AgentFinish,
    AgentRole,
    AgentTask,
    DecisionKind,
    FetchStatus,
    LaunchMode,
    PermanentError,
    Run,
    RunEvent,
    RunState,
    Step,
    StepName,
    StepStatus,
)
from factory.orchestrator import texts
from factory.orchestrator.agents import ACTIVE, Agents, Life, new_session
from factory.orchestrator.consult import QUOTA_REASON, Consult
from factory.orchestrator.decide import FOR_DEVELOPER, needs_round, next_attempt
from factory.orchestrator.folder import slug
from factory.orchestrator.session import Session
from factory.orchestrator.toolkit import PACKAGES_REASON


class Build:
    def __init__(self, session: Session, agents: Agents, consult: Consult) -> None:
        self.s = session
        self.agents = agents
        self.consult = consult

    def advance(self, run: Run) -> bool:
        """Faz só o próximo passo. True quando algo mudou e vale olhar de novo agora."""
        steps = self.s.registry.steps(run.run_id, run.round_no)
        if needs_round(run, steps):
            self.s.check_limit(new_round=True)
            self.s.registry.start_round(self.s.lease)
            return True
        worktree = self.worktree(run)
        builds = [step for step in steps if step.name is StepName.BUILD]
        current = builds[-1] if builds else None
        if current is None or current.status in (StepStatus.INVALID, StepStatus.INTERRUPTED):
            return self._open_attempt(run, builds, worktree)
        if current.status in ACTIVE:
            return self._follow(current)
        return self._judge(run, current, worktree)

    # ----------------------------------------------------------------------- preparação

    def worktree(self, run: Run) -> Path:
        """Uma vez por run. Tudo o que vem da base é copiado antes de o developer-factory poder escrever."""
        plan = run.plan
        if plan is None:
            raise PermanentError("o run não tem plano aprovado")
        place = self.s.folder.load("worktree")
        if place is None:
            place = {"path": str(self._create_worktree(run))}
            self.s.folder.save("worktree", place)
        path = Path(place["path"])
        if not path.is_dir():
            raise PermanentError(
                f"a pasta de trabalho do run, {path}, não existe mais. A branch `{run.branch}` continua no "
                "repositório. Traga a pasta de volta com `git worktree prune` e "
                f"`git worktree add {path} {run.branch}`, e escolha tentar de novo."
            )
        if place.get("revision") != plan.revision:
            frozen = {name: self.s.frozen(run) / name for name in plan.files_sha256}
            for name, file in frozen.items():
                if _digest_file(file) != plan.files_sha256[name]:
                    raise PermanentError(f"a cópia aprovada de {name} mudou depois da confirmação")
            files = {f"specs/{run.feature}/{name}": file for name, file in frozen.items()}
            self.s.ports.workspace.commit_frozen_spec(path, files)
            self.s.folder.save("worktree", place | {"revision": plan.revision})
        return path

    def _create_worktree(self, run: Run) -> Path:
        """A nota `base` só existe depois de conferido que o nome da branch está livre: com ela, a branch é nossa."""
        workspace = self.s.ports.workspace
        base = self.s.folder.load("base")
        if base is None:
            sha = workspace.branch_head(run.repo_path, run.base_branch)
            if sha is None:
                raise PermanentError(f"a branch base `{run.base_branch}` não existe neste repositório")
            parent = run.branch.partition("/")[0]
            if workspace.branch_head(run.repo_path, parent) is not None:
                raise PermanentError(
                    f"há uma branch chamada `{parent}`, e o Git não aceita `{run.branch}` junto com ela. "
                    "Renomeie a sua e escolha tentar de novo."
                )
            if workspace.branch_head(run.repo_path, run.branch) is not None:
                raise PermanentError(
                    f"a branch `{run.branch}` já existe, e não foi este run que a criou. A factory não a reescreve. "
                    "Renomeie essa branch e escolha tentar de novo."
                )
            base = {"branch": run.base_branch, "sha": sha}
            self.s.folder.save("base", base)
        name = f"{run.run_id}-build"
        return self.s.ports.orca.ensure_worktree(run.repo_path, run.branch, base["sha"], name)

    # ----------------------------------------------------------------------- tentativa

    def _open_attempt(self, run: Run, builds: list[Step], worktree: Path) -> bool:
        head = self.s.ports.workspace.head(worktree)
        reason = self.s.folder.load(f"reason/{slug(builds[-1].step_id)}") if builds else None
        advised = any(
            step.name is StepName.ADVISE and step.item == StepName.BUILD and step.status is StepStatus.DONE
            for step in self.s.registry.steps(run.run_id, run.round_no)
        )
        attempt = next_attempt(builds, advised=False)
        guidance, fresh = "", False
        if attempt is None or (reason or {}).get("blocked") or advised:
            trigger = (reason or {}).get("text") or "duas tentativas do developer-factory falharam"
            judged = self.consult.advise(run, StepName.BUILD, builds[0].sha, trigger, self._logs(builds), FOR_DEVELOPER)
            if judged is None:
                return False
            attempt = next_attempt(builds, advised=True)
            if judged.outcome is not AdviceOutcome.EXECUTED or attempt is None:
                text = f"{trigger}\nRecomendação do advisor-factory ({judged.outcome}): {judged.guidance}"
                self.s.ask(
                    DecisionKind.UNFORESEEN, builds[-1].step_id, "O developer-factory não conseguiu concluir", text
                )
            elif judged.execute is AdvisorAction.PAUSE and self.consult.pause_once(run, StepName.BUILD):
                return True
            guidance, fresh = judged.guidance, judged.execute is AdvisorAction.RESTART_WITH_HANDOFF
        if attempt is None:
            return True
        if not self._dependencies(run, worktree, head):
            return True
        self.agents.start(self._task(run, attempt, worktree, guidance, reason, fresh), head)
        return True

    def _dependencies(self, run: Run, worktree: Path, head: str) -> bool:
        """Antes de abrir o developer-factory, o código baixa o que o manifesto deste commit pede (Go).

        Servidor fora do ar pausa e volta sozinho. Recusa pergunta à pessoa: tentar, mudar o plano ou encerrar.
        """
        fetched = self.s.tools.fetch(run, worktree, head)
        if fetched is None or fetched.status is FetchStatus.READY:
            return True
        if fetched.status is FetchStatus.OFFLINE:
            self.s.go(RunEvent.DEPENDENCY_DOWN, RunState.PAUSED, PACKAGES_REASON)
            return False
        title = "O download das dependências do projeto foi recusado"
        self.s.ask(DecisionKind.UNFORESEEN, f"deps-{head}-{fetched.manifest_sha256}", title, fetched.log)
        return False

    def _task(self, run: Run, attempt: int, worktree: Path, guidance: str, reason: Any, fresh: bool) -> AgentTask:
        step_id = f"{run.run_id}/{StepName.BUILD}/{run.round_no}/{attempt}/main"
        handoff = self.s.folder.load("handoff") or {"text": "", "fresh": False, "comment": ""}
        team = self.s.team(run)
        brief, skills = self.agents.role_brief(AgentRole.DEVELOPER)
        session_id = None if fresh or (handoff["fresh"] and attempt == 1) else self._last_session(run)
        parts = []
        if session_id is None:
            parts = [brief, texts.developer_task(run, team, self.s.tools.commands(run), self.s.frozen(run))]
        parts += [f"# Correção pedida\n\n{handoff['text']}" if handoff["text"] else ""]
        parts += [f"A pessoa escreveu: {handoff['comment']}" if handoff["comment"] else ""]
        parts += [f"A tentativa anterior não valeu: {reason['text']}" if reason else ""]
        parts += [f"Orientação do advisor-factory: {guidance}" if guidance else ""]
        parts += [f"Rodada {run.round_no}, tentativa {attempt}. Encerre com a ferramenta finish_step."]
        return AgentTask(
            step_id=step_id,
            role=AgentRole.DEVELOPER,
            mode=LaunchMode.INTERACTIVE,
            choice=team.stages[AgentRole.DEVELOPER],
            prompt="\n\n".join(part for part in parts if part),
            skills=skills,
            output_schema=None,
            work_dir=worktree,
            read_dirs=(self.s.frozen(run),),
            tools=("read", "search", "edit", "shell", "web", "factory"),
            extra_access=self.agents.granted(AgentRole.DEVELOPER),
            session_id=session_id or new_session(step_id),
            resume=session_id is not None,
            toolchain=self.s.tools.toolchain(
                run, StepName.BUILD, self.s.ports.workspace.head(worktree), self._online()
            ),
        )

    def _online(self) -> bool:
        """Só o developer-factory, e só depois de a pessoa liberar um registro de pacotes, baixa dependência nova."""
        return any(item.kind is AccessKind.REGISTRY for item in self.agents.granted(AgentRole.DEVELOPER))

    def _last_session(self, run: Run) -> str | None:
        """A conversa do developer-factory é uma só no run, se ela chegou a existir."""
        builds = [step for step in self.s.registry.steps(run.run_id) if step.name is StepName.BUILD]
        for step in reversed(builds):
            for outcome in self.s.registry.outcomes(run.run_id, StepName.BUILD, step.round_no, step.attempt):
                if outcome.transcript_path is not None:
                    return outcome.session_id
        return None

    def _logs(self, builds: list[Step]) -> dict[str, str]:
        files = {}
        for step in builds:
            finish = self.agents.finish(step)
            if finish:
                files[f"finish-{step.attempt}.md"] = str(finish["summary"])
            for outcome in self.s.registry.outcomes(step.run_id, step.name, step.round_no, step.attempt):
                denied = "\n".join(outcome.denials)
                files[f"attempt-{step.attempt}.md"] = (
                    f"Fim do turno: {outcome.end}\nÚltima mensagem: {outcome.last_message}\nNegado:\n{denied}\n"
                )
        return files

    # ----------------------------------------------------------------------- resultado

    def _follow(self, step: Step) -> bool:
        seen = self.agents.follow(step)
        if seen.life is Life.ENDED:
            self.agents.end(seen.step, StepStatus.COLLECTING)
            return True
        if seen.life is Life.QUOTA:
            self.s.go(RunEvent.DEPENDENCY_DOWN, RunState.PAUSED, QUOTA_REASON)
            return True
        if seen.life is Life.IDLE and self.agents.waiting_access(step):
            self.s.go(
                RunEvent.PERSON_NEEDED, RunState.WAITING_PERSON, "person:access O developer-factory espera um acesso."
            )
            return True
        return False

    def _judge(self, run: Run, step: Step, worktree: Path) -> bool:
        finish = self.agents.finish(step)
        head = self.s.ports.workspace.head(worktree)
        if finish is None:
            return self._fail(step, "o agente parou, ou passou do tempo, sem chamar finish_step")
        if finish["outcome"] == AgentFinish.CRITICAL_POINT:
            title = "O developer-factory encontrou um ponto crítico fora do plano"
            self.s.ask(DecisionKind.CRITICAL_POINT, step.step_id, title, str(finish["summary"]))
        if finish["outcome"] == AgentFinish.BLOCKED:
            return self._fail(step, f"o developer-factory disse que está bloqueado: {finish['summary']}", blocked=True)
        loose = self.s.ports.workspace.uncommitted(worktree)
        if loose:
            files = texts.excerpt(loose)
            return self._fail(step, f"há mudança sem commit em: {files}. Faça o commit ou desfaça, e encerre de novo")
        if head == step.sha:
            return self._fail(step, "o developer-factory encerrou sem nenhum commit novo")
        self.s.go(RunEvent.DEVELOPER_DONE, RunState.CHECKING)
        return True

    def _fail(self, step: Step, text: str, blocked: bool = False) -> bool:
        self.s.folder.save(f"reason/{slug(step.step_id)}", {"text": text, "blocked": blocked})
        self.s.registry.save_step(self.s.lease, replace(step, status=StepStatus.INVALID))
        return True


def _digest_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as error:
        raise PermanentError(f"a cópia aprovada de {path.name} não pôde ser lida") from error
