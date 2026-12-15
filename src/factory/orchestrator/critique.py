"""A crítica da spec no rascunho (B-13): o advisor-factory lê a cópia congelada e responde. Informa e não bloqueia.

A conversa congela os arquivos e grava o pedido em `runs/<run>/critique/<chave>/`. Aqui, o executor abre o
advisor-factory do time da própria cópia, acompanha até ele terminar e grava `result.json`. O run continua em rascunho:
nada aqui muda o estado dele. Se o advisor-factory falhar, o resultado diz isso, e a pessoa pede de novo.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from factory.contracts import (
    AgentRole,
    AgentTask,
    InvalidContractError,
    LaunchMode,
    Run,
    Step,
    StepName,
    StepStatus,
)
from factory.documents import critique as critiques
from factory.documents import feature_files, load_team_build
from factory.orchestrator.agents import ACTIVE, Agents, Life, new_session
from factory.orchestrator.folder import write_private
from factory.orchestrator.session import Session

_MAX_FILE: Final = 200_000


class Critique:
    def __init__(self, session: Session, agents: Agents) -> None:
        self.s = session
        self.agents = agents

    def pending(self) -> list[Path]:
        """As cópias pedidas que ainda não têm resultado, da mais antiga para a mais nova."""
        found = []
        for place in sorted((self.s.folder.root / "critique").glob("*"), key=lambda item: item.stat().st_mtime):
            if critiques.asked_key(place) is not None and not (place / critiques.RESULT).exists():
                found.append(place)
        return found

    def advance(self, run: Run) -> bool:
        """True enquanto há crítica para fazer. Um pedido por vez."""
        places = self.pending()
        if not places:
            return False
        place = places[0]
        key = critiques.asked_key(place) or ""
        item = critiques.STEP_PREFIX + key[: critiques.KEY_LENGTH]
        attempt = critiques.request_no(place)  # pedido novo, etapa nova: a resposta da falha não é relida
        step_id = f"{run.run_id}/{StepName.ADVISE}/{run.round_no}/{attempt}/{item}"
        step = next((item for item in self.s.registry.steps(run.run_id) if item.step_id == step_id), None)
        if step is None or step.status is StepStatus.INTERRUPTED:
            try:
                self.agents.start(self._task(run, place, step_id), key)
            except InvalidContractError as error:
                self._finish(place, critiques.failed(key, f"a cópia da spec está incompleta: {error}"))
            return True
        if step.status in ACTIVE:
            self._follow(step, place, key)
            return True
        done = self.s.registry.outcomes(run.run_id, StepName.ADVISE, step.round_no, step.attempt)
        outcome = next((item for item in done if item.step_id == step_id), None)
        output = outcome.output if outcome is not None else None
        self._finish(place, critiques.from_output(key, output))
        return True

    def give_up(self, reason: str) -> None:
        """O pedido mais antigo vira crítica falha: a pessoa vê o motivo em review_spec e pede de novo."""
        places = self.pending()
        if places:
            key = critiques.asked_key(places[0]) or ""
            self._finish(places[0], critiques.failed(key, reason))

    def _follow(self, step: Step, place: Path, key: str) -> None:
        seen = self.agents.follow(step)
        if seen.life is Life.QUOTA:  # no rascunho, a cota não pausa nada: a crítica falha e a pessoa pede de novo
            self.agents.end(seen.step, StepStatus.INTERRUPTED)
            self._finish(place, critiques.failed(key, "a cota do harness acabou; peça a crítica de novo mais tarde"))
        elif seen.life is Life.ENDED:
            self.agents.end(seen.step, StepStatus.DONE)

    def _task(self, run: Run, place: Path, step_id: str) -> AgentTask:
        files = place / critiques.FILES
        team = load_team_build(files / "team-build.md")
        work = self.s.folder.dir("work", step_id.split("/", 1)[1].replace("/", "-"))
        redact = self.s.ports.redactor.redact
        write_private(work / "task.md", critiques.TASK.encode())
        for name, path in feature_files(files).items():
            text = path.read_text(encoding="utf-8", errors="replace")
            write_private(work / "files" / name, redact(text)[-_MAX_FILE:].encode())
        brief, skills = self.agents.role_brief(AgentRole.ADVISOR)
        return AgentTask(
            step_id=step_id,
            role=AgentRole.ADVISOR,
            mode=LaunchMode.HEADLESS,
            choice=team.stages[AgentRole.ADVISOR],
            prompt=f"{brief}\n\n# Your task\n\nRead task.md in {work} and follow it. Answer in your format.",
            skills=skills,
            output_schema=critiques.CRITIQUE_SCHEMA,
            work_dir=work,
            read_dirs=(),
            tools=("read", "search"),
            extra_access=(),
            session_id=new_session(step_id),
            resume=False,
        )

    def _finish(self, place: Path, result: critiques.Result) -> None:
        redact = self.s.ports.redactor.redact
        safe = critiques.Result(
            result.files_sha256,
            result.status,
            redact(result.summary),
            tuple(
                critiques.Finding(item.severity, redact(item.file), redact(item.problem), redact(item.suggestion))
                for item in result.findings
            ),
            None if result.error is None else redact(result.error),
        )
        write_private(place / critiques.RESULT, critiques.dump_result(safe))
        self.s.event("spec_critique", place.name, {"status": safe.status.value, "findings": len(safe.findings)})
