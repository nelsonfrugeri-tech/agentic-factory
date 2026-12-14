"""Agentes que só leem e opinam: o advisor-factory, diante do imprevisto, e o deployer, quando a entrega falha."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from factory.contracts import (
    Advice,
    AdviceOutcome,
    AdvisorAction,
    AgentOutcome,
    AgentRole,
    AgentTask,
    LaunchMode,
    Run,
    RunEvent,
    RunState,
    StepName,
    StepStatus,
)
from factory.orchestrator.agents import ACTIVE, Agents, Life, new_session
from factory.orchestrator.decide import ADVICE_SCHEMA, Judged, judge_advice
from factory.orchestrator.folder import write_private
from factory.orchestrator.session import Session

EXPLANATION_SCHEMA: Final[Mapping[str, object]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["what_failed", "evidence", "likely_cause", "next_step"],
    "properties": {
        name: {"type": "string", "minLength": 1, "maxLength": 1000}
        for name in ("what_failed", "evidence", "likely_cause", "next_step")
    },
}
_MAX_FILE: Final = 200_000


class Consult:
    def __init__(self, session: Session, agents: Agents) -> None:
        self.s = session
        self.agents = agents

    def advise(
        self,
        run: Run,
        about: StepName,
        sha: str,
        trigger: str,
        files: Mapping[str, str],
        executable: frozenset[AdvisorAction],
    ) -> Judged | None:
        """None enquanto o advisor-factory trabalha. Uma consulta por etapa e rodada, e uma só por commit."""
        if self.consulted_before(run, about, sha):
            return Judged(
                AdviceOutcome.SHOWN_TO_PERSON, "", "O advisor-factory já foi ouvido sobre este mesmo commit.", ()
            )
        step_id = f"{run.run_id}/{StepName.ADVISE}/{run.round_no}/1/{about}"
        summary = f"Etapa: {about}\nRodada: {run.round_no}\nCommit: {sha}\nO que aconteceu: {trigger}\n"
        outcome = self._ask(run, step_id, AgentRole.ADVISOR, sha, ADVICE_SCHEMA, {"summary.md": summary, **files})
        if outcome is None:
            return None
        judged = judge_advice(outcome.output, executable)
        redact = self.s.ports.redactor.redact
        advice = Advice(
            advice_id=step_id,
            run_id=run.run_id,
            step_id=step_id,
            trigger=redact(trigger),
            action=redact(judged.action),
            guidance=redact(judged.guidance),
            evidence=tuple(redact(item) for item in judged.evidence),
            outcome=judged.outcome,
            created_at=self.s.ports.clock.now(),
        )
        self.s.registry.save_advice(self.s.lease, advice)
        return judged

    def consulted_before(self, run: Run, about: StepName, sha: str) -> bool:
        return any(
            step.name is StepName.ADVISE and step.item == about and step.sha == sha and step.round_no != run.round_no
            for step in self.s.registry.steps(run.run_id)
        )

    def pause_once(self, run: Run, about: StepName) -> bool:
        """A pausa pedida pelo advisor-factory acontece uma vez. Depois que a pessoa retoma, a etapa é refeita."""
        note = f"advisor-pause/{about}-{run.round_no}"
        if self.s.folder.load(note):
            return False
        self.s.folder.save(note, True)
        self.s.go(RunEvent.PAUSE_REQUESTED, RunState.PAUSED, "advisor O advisor-factory recomendou uma pausa.")
        return True

    def explain_delivery(self, run: Run, attempt: int, sha: str, files: Mapping[str, str]) -> str | None:
        """Texto do deployer. Sem resposta boa, a pessoa decide com os logs: a explicação nunca trava o run."""
        step_id = f"{run.run_id}/{StepName.DELIVER}/{run.round_no}/{attempt}/explain"
        outcome = self._ask(run, step_id, AgentRole.DEPLOYER, sha, EXPLANATION_SCHEMA, files)
        if outcome is None:
            return None
        output = outcome.output or {}
        labels = {
            "what_failed": "O que falhou",
            "evidence": "Evidência",
            "likely_cause": "Causa provável (hipótese)",
            "next_step": "Próximo passo",
        }
        lines = [f"{label}: {output[name]}" for name, label in labels.items() if isinstance(output.get(name), str)]
        return "\n".join(lines) or "O deployer não conseguiu explicar a falha."

    def _ask(
        self,
        run: Run,
        step_id: str,
        role: AgentRole,
        sha: str,
        schema: Mapping[str, object],
        files: Mapping[str, str],
    ) -> AgentOutcome | None:
        name, round_no, attempt, item = step_id.split("/")[1:]
        step = next((s for s in self.s.registry.steps(run.run_id) if s.step_id == step_id), None)
        if step is None or step.status is StepStatus.INTERRUPTED:
            folder = self.s.folder.dir("work", f"{name}-{round_no}-{attempt}-{item}")
            for file, text in files.items():
                write_private(folder / file, self.s.ports.redactor.redact(text)[-_MAX_FILE:].encode())
            brief, skills = self.agents.role_brief(role)
            task = AgentTask(
                step_id=step_id,
                role=role,
                mode=LaunchMode.HEADLESS,
                choice=self.s.team(run).stages[role],
                prompt=f"{brief}\n\n# Your task\n\nRead the files in {folder} and answer in the format you were given.",
                skills=skills,
                output_schema=schema,
                work_dir=folder,
                read_dirs=(),
                tools=("read", "search"),
                extra_access=(),
                session_id=new_session(step_id),
                resume=False,
            )
            self.agents.start(task, sha)
            return None
        if step.status in ACTIVE:
            seen = self.agents.follow(step)
            if seen.life is Life.QUOTA:
                self.s.go(RunEvent.DEPENDENCY_DOWN, RunState.PAUSED, QUOTA_REASON)
            elif seen.life is Life.ENDED:
                self.agents.end(seen.step, StepStatus.DONE)
            return None
        done = self.s.registry.outcomes(run.run_id, StepName(name), int(round_no), int(attempt))
        return next(outcome for outcome in done if outcome.step_id == step_id)


QUOTA_REASON: Final = "dependency:quota A cota do harness acabou. O run volta sozinho."
