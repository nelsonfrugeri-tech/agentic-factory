"""`verifying`: abre os três verificadores em paralelo, guarda os vereditos e combina o resultado."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from enum import Enum, auto
from pathlib import Path

from factory.contracts import (
    VERIFICATION_STEPS,
    AdviceOutcome,
    AdvisorAction,
    AgentOutcome,
    AgentRole,
    Decision,
    DecisionKind,
    DependencyReport,
    DependencyStatus,
    InvalidContractError,
    Run,
    RunEvent,
    RunState,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    ShaPair,
    Step,
    StepName,
    StepStatus,
    VerdictRecord,
    VerdictStatus,
    VerificationContext,
)
from factory.documents import load_scenarios
from factory.orchestrator import texts
from factory.orchestrator.agents import ACTIVE, Agents, Life
from factory.orchestrator.auxiliary import Auxiliary
from factory.orchestrator.consult import QUOTA_REASON, Consult
from factory.orchestrator.decide import (
    FOR_VERIFIER,
    PASSES,
    ROLES,
    combine,
    digest,
    next_attempt,
    repeated_findings,
)
from factory.orchestrator.session import Session
from factory.orchestrator.toolkit import dependency_notes


class Progress(Enum):
    WAITING = auto()
    MOVED = auto()
    EXHAUSTED = auto()  # as tentativas acabaram sem veredito válido


class Verify:
    def __init__(self, session: Session, agents: Agents, auxiliary: Auxiliary, consult: Consult) -> None:
        self.s = session
        self.agents = agents
        self.auxiliary = auxiliary
        self.consult = consult
        self._seen: dict[StepName, object] = {}

    def advance(self, run: Run) -> bool:
        shas = _shas(run)
        judged = [self.s.registry.verdict(run.run_id, kind, shas) for kind in (StepName.REVIEW, StepName.TEST)]
        if not any(judged):
            self.s.check_limit(new_round=True)  # um SHA sem veredito é uma rodada que ainda não foi gasta
        changed = self._snapshot(run, shas)
        results = {kind: self._verdict(run, kind, shas, changed) for kind in VERIFICATION_STEPS}
        if self.s.run.state is not RunState.VERIFYING:
            return True
        records = {kind: found if isinstance(found, VerdictRecord) else None for kind, found in results.items()}
        decision = combine(records)
        if decision is Decision.STOP:
            return self._stop(records)
        if Progress.MOVED in results.values():
            return True
        if Progress.WAITING in results.values():
            return self._ask_access(run)
        return self._settle(run, shas, decision, records)

    # ----------------------------------------------------------------------- entrada

    def _snapshot(self, run: Run, shas: ShaPair) -> tuple[str, ...]:
        """A mudança como dado, uma vez por rodada."""
        note = f"snapshot/{run.round_no}"
        known = self.s.folder.load(note)
        if known is None or (known["head"], known["base"]) != (shas.head, shas.base):
            changed = self.s.ports.workspace.snapshot(run.repo_path, shas, self._change_folder(run))
            known = {"head": shas.head, "base": shas.base, "changed": list(changed)}
            self.s.folder.save(note, known)
        return tuple(known["changed"])

    def _change_folder(self, run: Run) -> Path:
        return self.s.folder.dir("work") / f"change-{run.round_no}"

    def _context(
        self, run: Run, kind: StepName, shas: ShaPair, attempt: int, changed: tuple[str, ...]
    ) -> VerificationContext:
        frozen = self.s.frozen(run)
        name = f"{kind}-{run.round_no}-{attempt}"
        work = self._change_folder(run) if kind is StepName.REVIEW else self.auxiliary.ensure(run, name, shas.head)
        grants = self.s.folder.load("grants") or {}
        tools = self.s.tools
        team = self.s.team(run)
        limits = tools.limits(run, run.repo_path, shas.head)
        harness = tools.harness_limits(run, {step: team.stages[ROLES[step]].harness for step in ROLES})
        active = tuple(dict.fromkeys((*(item.kind for item in limits), *harness)))
        checked = self.s.folder.load(f"dependencies/{shas.head}")
        report = checked and DependencyReport(
            DependencyStatus(checked["status"]), checked["problems"], checked["subject_sha256"]
        )
        return VerificationContext(
            run=run,
            shas=shas,
            attempt=attempt,
            choice=self.s.team(run).stages[ROLES[kind]],
            frozen_dir=frozen,
            input_dir=self.s.folder.dir("work", name),
            work_dir=work,
            evidence_dir=self.s.folder.dir("evidence", str(run.round_no)),
            scenarios=load_scenarios(frozen / "scenarios.json"),
            scenarios_sha256=run.plan.files_sha256["scenarios.json"] if run.plan else "",
            changed_paths=changed,
            ended_sessions=self._sessions(run, shas),
            other_verifiers_ended=all(self._ended(run, other, shas) for other in (StepName.REVIEW, StepName.TEST)),
            accepted_alerts=tuple(_reading(item) for item in grants.get("alerts", [])),
            lockfile=tools.lockfile(run),
            commands=tools.scenarios(run, limits),
            risks=run.plan.risks if run.plan else (),
            limits=active,
            accepted_limits=tuple(grants.get("limits", [])),
            reservations=tuple(dict.fromkeys((*(item.detail for item in limits), *dependency_notes(report)))),
            toolchain=None if kind is StepName.REVIEW else tools.toolchain(run, kind, shas.head),
        )

    def _sessions(self, run: Run, shas: ShaPair) -> tuple[AgentOutcome, ...]:
        """As conversas que o security-factory lê: a do developer-factory, inteira, e as de quem avaliou este commit."""
        found: list[AgentOutcome] = []
        tried = [
            (step.name, step.round_no, step.attempt)
            for step in self.s.registry.steps(run.run_id)
            if step.name is StepName.BUILD or (step.name in (StepName.REVIEW, StepName.TEST) and step.sha == shas.head)
        ]
        for name, round_no, attempt in dict.fromkeys(tried):
            found += self.s.registry.outcomes(run.run_id, name, round_no, attempt)
        return tuple(found)

    # ----------------------------------------------------------------------- um verificador

    def _valid(self, run: Run, kind: StepName, shas: ShaPair) -> VerdictRecord | None:
        """Aprovação, com ou sem ressalva, vale enquanto os SHAs não mudam. O resto só vale na rodada em que saiu."""
        record = self.s.registry.verdict(run.run_id, kind, shas)
        if record is None or record.verdict is None:
            return None
        current = record.verdict.round_no == run.round_no or record.verdict.decision in PASSES
        return record if current else None

    def _tries(self, run: Run, kind: StepName) -> list[Step]:
        steps = self.s.registry.steps(run.run_id, run.round_no)
        return [step for step in steps if step.name is kind and step.item == "main"]

    def _advised(self, run: Run, kind: StepName) -> bool:
        """O código aceitou a recomendação do advisor-factory nesta rodada: vale uma tentativa a mais."""
        return bool(self.s.folder.load(f"advised/{kind}-{run.round_no}"))

    def _ended(self, run: Run, kind: StepName, shas: ShaPair) -> bool:
        if self._valid(run, kind, shas) is not None:
            return True
        return next_attempt(self._tries(run, kind), self._advised(run, kind)) is None

    def _verdict(self, run: Run, kind: StepName, shas: ShaPair, changed: tuple[str, ...]) -> VerdictRecord | Progress:
        record = self._valid(run, kind, shas)
        if record is not None:
            return record
        tries = self._tries(run, kind)
        attempt = tries[-1].attempt if tries else 1
        if tries and tries[-1].status in (StepStatus.INVALID, StepStatus.INTERRUPTED):
            following = next_attempt(tries, self._advised(run, kind))
            if following is None:
                return Progress.EXHAUSTED
            attempt = following
        mine = [
            step
            for step in self.s.registry.steps(run.run_id, run.round_no)
            if step.name is kind and step.attempt == attempt
        ]
        running = []
        for step in (step for step in mine if step.status in ACTIVE):
            if self._follow(step):
                return Progress.MOVED
            running.append(step)
        return self._next(run, kind, shas, attempt, changed, mine, running)

    def _next(
        self,
        run: Run,
        kind: StepName,
        shas: ShaPair,
        attempt: int,
        changed: tuple[str, ...],
        mine: Sequence[Step],
        running: Sequence[Step],
    ) -> Progress:
        others = all(self._ended(run, other, shas) for other in (StepName.REVIEW, StepName.TEST))
        situation = (run.round_no, shas, attempt, len(mine), len(running), others)
        if running and self._seen.get(kind) == situation:
            return Progress.WAITING  # nada mudou: não remonta a entrada de quem está lendo
        context = self._context(run, kind, shas, attempt, changed)
        done = self.s.registry.outcomes(run.run_id, kind, run.round_no, attempt)
        verifier = self.s.ports.verifiers[kind]
        wanted = verifier.next_tasks(context, done)
        opened = {step.step_id for step in mine if step.status is not StepStatus.INTERRUPTED}
        new = [task for task in wanted.tasks if task.step_id not in opened]
        for task in new:
            self.agents.start(task, shas.head)
        self._seen[kind] = situation
        if new:
            return Progress.MOVED
        if wanted.tasks or wanted.waiting:
            return Progress.WAITING
        for step in running:  # o verificador já pode concluir: foi pedida a parada na hora
            self.agents.end(step, StepStatus.INTERRUPTED)
        self._save(run, verifier.collect(context, done), kind, attempt)
        return Progress.MOVED

    def _follow(self, step: Step) -> bool:
        seen = self.agents.follow(step)
        if seen.life is Life.ENDED:
            self.agents.end(seen.step, StepStatus.DONE)
            return True
        if seen.life is Life.QUOTA:
            self.s.go(RunEvent.DEPENDENCY_DOWN, RunState.PAUSED, QUOTA_REASON)
            return True
        return False

    def _save(self, run: Run, record: VerdictRecord, kind: StepName, attempt: int) -> None:
        step_id = f"{run.run_id}/{kind}/{run.round_no}/{attempt}/main"
        main = next(step for step in self.s.registry.steps(run.run_id) if step.step_id == step_id)
        record = replace(record, step_id=step_id)
        try:
            self.s.registry.save_verdict(self.s.lease, record)
        except InvalidContractError as error:
            reason = f"o veredito não passou na conferência: {error}"
            record = replace(record, status=VerdictStatus.INVALID, reason=reason, verdict=None, verdict_sha256=None)
            self.s.registry.save_verdict(self.s.lease, record)
        valid = record.status is VerdictStatus.VALID
        self.s.registry.save_step(self.s.lease, replace(main, status=StepStatus.DONE if valid else StepStatus.INVALID))
        decision = record.verdict.decision if record.verdict else "invalid"
        self.s.event("verdict", step_id, {"kind": kind, "decision": decision, "reason": record.reason}, main)

    # ----------------------------------------------------------------------- resultado dos três

    def _ask_access(self, run: Run) -> bool:
        """Só para o run se ninguém mais estiver trabalhando."""
        steps = self.s.registry.steps(run.run_id, run.round_no)
        blocked = any(step.status in ACTIVE and self.agents.waiting_access(step) for step in steps)
        if blocked and not self.agents.working:
            self.s.go(RunEvent.PERSON_NEEDED, RunState.WAITING_PERSON, "person:access Um agente espera um acesso.")
            return True
        return False

    def _stop(self, records: Mapping[StepName, VerdictRecord | None]) -> bool:
        record = records[StepName.SECURITY]
        summary = record.verdict.summary if record and record.verdict else ""
        self.s.ask(
            DecisionKind.SECURITY_STOP,
            "stop",
            "A segurança achou sinal de manipulação em uma conversa",
            f"{summary}\nTodos os agentes foram fechados e nada será entregue. Veja o relatório de segurança. "
            "Verificar de novo refaz só a segurança: não aprova nada.",
        )
        return True

    def _settle(
        self, run: Run, shas: ShaPair, decision: Decision, records: Mapping[StepName, VerdictRecord | None]
    ) -> bool:
        found = [record for record in records.values() if record is not None]
        if decision is Decision.APPROVE:
            self.s.go(RunEvent.ALL_APPROVED, RunState.REVIEW_GATE)
        elif decision is Decision.RESERVATIONS:
            self.s.go(RunEvent.VERIFIED_WITH_RESERVATIONS, RunState.REVIEW_GATE)
        elif decision is Decision.NEEDS_PERSON:
            security = records[StepName.SECURITY]
            summary = security.verdict.summary if security and security.verdict else ""
            self.s.ask(DecisionKind.SESSION_ALERT, "alert", "A segurança pôs uma conversa em alerta", summary)
        elif decision is Decision.REJECT:
            return self._reject(run, shas, found)
        elif decision is Decision.LIMIT_SUSPECTED:
            return self._suspected(shas, found)
        else:
            return self._unresolved(run, shas, records)
        return True

    def _reject(self, run: Run, shas: ShaPair, found: Sequence[VerdictRecord]) -> bool:
        repeated = texts.excerpt(repeated_findings(found, self.s.registry.fingerprints(run.run_id, run.round_no)))
        text, advice = texts.rejection(found), ""
        if repeated:
            kind = next(r.verdict.kind for r in found if r.verdict and r.verdict.decision is Decision.REJECT)
            trigger = f"o mesmo achado voltou depois da correção: {repeated}"
            judged = self.consult.advise(run, kind, shas.head, trigger, {"findings.md": text}, frozenset())
            if judged is None:
                return False
            advice = judged.guidance
        self.s.handoff(text)
        if repeated:  # para mesmo com os gates em auto, e a recomendação é só mostrada
            context = f"Achados: {repeated}.\nRecomendação do advisor-factory: {advice}"
            self.s.ask(DecisionKind.SAME_FINDING, shas.head, "O mesmo achado voltou depois da correção", context)
        self.s.go(RunEvent.REJECTED, RunState.BUILDING)
        return True

    def _suspected(self, shas: ShaPair, found: Sequence[VerdictRecord]) -> bool:
        """Falhou com sinal de limite do ambiente, sem o plano prever. O sinal nunca absolve: a pessoa decide."""
        items = [
            item
            for record in found
            if record.verdict is not None
            for item in (*record.verdict.commands, *record.verdict.criteria)
            if item.status is ScenarioStatus.BLOCKED and item.limit is None and item.records and item.scenario_id
        ]
        keys = sorted({f"{item.scenario_id}@{shas.head}" for item in items})
        lines = [f"- {item.scenario_id}: {item.reason}" for item in items]
        context = "\n".join(
            [
                "Uma verificação falhou com um sinal de que o ambiente dos agentes não deixa provar isto:",
                *lines,
                "Esse texto também pode vir de um defeito. Se for limite do ambiente, vale só para estes cenários e "
                "este commit: a verificação roda de novo e sai com ressalva, e o aceite fica com você. O caminho "
                "recomendado é mudar o plano e separar o que precisa do ambiente em um comando próprio.",
            ]
        )
        subject = digest("limit", shas.head, *keys)
        self.s.folder.save(f"suspected/{subject}", {"keys": keys, "text": "\n".join(lines)})
        self.s.ask(DecisionKind.ENVIRONMENT_LIMIT, subject, "Defeito ou limite do ambiente?", context)
        return True

    def _unresolved(self, run: Run, shas: ShaPair, records: Mapping[StepName, VerdictRecord | None]) -> bool:
        """Sem reprovação e sem prova: inconclusivo ou sem veredito válido. O advisor-factory opina primeiro."""
        kind = next(
            kind
            for kind in VERIFICATION_STEPS
            if not (record := records[kind]) or not record.verdict or record.verdict.decision not in PASSES
        )
        record = records[kind]
        if record is not None and record.verdict is not None:
            trigger = f"{kind} inconclusivo: {record.verdict.summary}"
            files = {"verdict.md": "\n".join([record.verdict.summary, *record.verdict.not_verified])}
        else:
            trigger = f"{kind} sem veredito válido em todas as tentativas"
            files = {"attempts.md": self._attempts(run, kind)}
        judged = self.consult.advise(run, kind, shas.head, trigger, files, FOR_VERIFIER)
        if judged is None:
            return False
        tries = self._tries(run, kind)
        again = record is not None or next_attempt(tries, advised=True) is not None
        if judged.outcome is not AdviceOutcome.EXECUTED or not again:
            context = f"{trigger}\nRecomendação do advisor-factory ({judged.outcome}): {judged.guidance}"
            self.s.ask(
                DecisionKind.UNFORESEEN, f"{kind}-{shas.head}", f"A etapa {kind} não chegou a um resultado", context
            )
        if judged.execute is AdvisorAction.PAUSE and self.consult.pause_once(run, kind):
            return True
        if record is not None:
            self.s.registry.start_round(self.s.lease)  # só refaz quem não aprovou este mesmo par de SHAs
        else:
            self.s.folder.save(f"advised/{kind}-{run.round_no}", True)
        return True

    def _attempts(self, run: Run, kind: StepName) -> str:
        lines = []
        for step in self._tries(run, kind):
            for outcome in self.s.registry.outcomes(run.run_id, kind, run.round_no, step.attempt):
                lines.append(f"tentativa {step.attempt}: fim {outcome.end}. Última mensagem: {outcome.last_message}")
        return "\n".join(lines) or "nenhuma tentativa gravou resultado"


def accepted_alerts(record: VerdictRecord | None, decision_id: str) -> list[SessionReading]:
    """Os alertas que a pessoa acabou de aceitar, cada um até a linha já lida."""
    sessions = record.verdict.sessions if record and record.verdict else ()
    return [
        replace(reading, accepted_by=decision_id)
        for reading in sessions
        if reading.classification is SessionClass.ALERT and reading.accepted_by is None
    ]


def _reading(data: Mapping[str, object]) -> SessionReading:
    lines = data["reason_lines"]
    return SessionReading(
        session_id=str(data["session_id"]),
        role=AgentRole(str(data["role"])),
        through_line=int(str(data["through_line"])),
        classification=SessionClass(str(data["classification"])),
        reason_lines=tuple(lines) if isinstance(lines, list) else (),
        accepted_by=str(data["accepted_by"]),
    )


def _shas(run: Run) -> ShaPair:
    if run.shas is None:
        raise InvalidContractError("não há SHAs conferidos para verificar")
    return run.shas
