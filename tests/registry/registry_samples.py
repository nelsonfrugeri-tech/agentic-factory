"""Peças prontas para os testes do registro."""

from __future__ import annotations

import hashlib
import json
import multiprocessing.synchronize
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from factory.contracts import (
    MEASUREMENT_SCHEMA,
    VERDICT_SCHEMA,
    AgentOutcome,
    AgentRegistry,
    AgentRole,
    Decision,
    DecisionKind,
    DecisionStatus,
    ExecutorRegistry,
    Finding,
    GateMode,
    Gates,
    Lease,
    Limits,
    PendingDecision,
    PersonAnswer,
    PersonRegistry,
    PlanSnapshot,
    Run,
    RunEvent,
    RunState,
    Severity,
    ShaPair,
    Step,
    StepMeasurement,
    StepName,
    StepStatus,
    TokenUsage,
    TurnEnd,
    Verdict,
    VerdictRecord,
    VerdictStatus,
)
from factory.registry import open_agent_registry, open_executor_registry, open_person_registry

HEAD, BASE, OTHER, ROOT = "a" * 40, "b" * 40, "c" * 40, "f" * 40
SHAS = ShaPair(HEAD, BASE)
PR = 7


class FakeClock:
    def __init__(self) -> None:
        self.time = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.time

    def monotonic_ms(self) -> int:
        return int(self.time.timestamp() * 1000)

    def sleep(self, seconds: float) -> None:
        self.time += timedelta(seconds=seconds)


def plan(revision: int = 1, gates: Gates | None = None) -> PlanSnapshot:
    files = {name: "0" * 64 for name in ("spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json")}
    return PlanSnapshot(revision, files, 3, gates or Gates(), Limits())


@dataclass
class World:
    home: Path
    clock: FakeClock
    person: PersonRegistry
    executor: ExecutorRegistry

    def agent(self, step_id: str) -> AgentRegistry:
        return open_agent_registry(self.home, step_id, self.clock)

    def draft(self, feature: str = "003-listar-runs") -> Run:
        project = self.person.save_project(Path("/repo"), ROOT)
        return self.person.create_draft(project.project_id, project.path, feature, "listar os runs", "main")

    def approve(self, run_id: str, **gates: str) -> PersonAnswer:
        decision = self.person.open_plan_decision(run_id, plan())
        return self.reply(decision, "aprovar", **gates)

    def reply(self, decision: PendingDecision, option: str, **fields: str) -> PersonAnswer:
        answer = PersonAnswer(
            decision.decision_id, decision.subject_sha256, option, fields, "cliente", self.clock.now()
        )
        self.person.answer(answer)
        return answer

    def building(self, **gates: str) -> Lease:
        """Run aprovado, com trava, em `building`."""
        run = self.draft()
        self.approve(run.run_id, **gates)
        lease = self.executor.acquire(run.run_id)
        self.executor.transition(lease, RunState.DRAFT, RunEvent.PLAN_CONFIRMED, RunState.BUILDING, None)
        self.executor.start_round(lease)
        return lease

    def verifying(self, shas: ShaPair = SHAS, **gates: str) -> Lease:
        lease = self.building(**gates)
        self.executor.transition(lease, RunState.BUILDING, RunEvent.DEVELOPER_DONE, RunState.PUBLISHING, None)
        self.executor.set_shas(lease, shas, PR)
        self.executor.transition(lease, RunState.PUBLISHING, RunEvent.CI_PASSED, RunState.VERIFYING, None)
        return lease

    def save_verdict(
        self,
        lease: Lease,
        kind: StepName,
        decision: Decision = Decision.APPROVE,
        findings: tuple[Finding, ...] = (),
        attempt: int = 1,
        round_no: int | None = None,
    ) -> VerdictRecord:
        run = self.run(lease)
        assert run.shas is not None
        found = step(run.run_id, kind, AgentRole.TESTER, round_no or run.round_no, attempt, sha=run.shas.head)
        self.executor.save_step(lease, found)
        record = verdict_record(found, run.shas, decision, findings)
        self.executor.save_verdict(lease, record)
        return record

    def run(self, lease: Lease) -> Run:
        run = self.executor.get_run(lease.run_id)
        assert run is not None
        return run


def open_world(home: Path, clock: FakeClock) -> World:
    return World(home, clock, open_person_registry(home, clock), open_executor_registry(home, clock))


def step(
    run_id: str,
    name: StepName = StepName.BUILD,
    role: AgentRole | None = AgentRole.DEVELOPER,
    round_no: int = 1,
    attempt: int = 1,
    item: str = "main",
    sha: str = HEAD,
    status: StepStatus = StepStatus.RUNNING,
) -> Step:
    return Step(
        step_id=f"{run_id}/{name}/{round_no}/{attempt}/{item}",
        run_id=run_id,
        name=name,
        role=role,
        round_no=round_no,
        sha=sha,
        attempt=attempt,
        item=item,
        status=status,
        session_id=None,
        terminal_id=None,
        harness="falso",
        model_requested="grande",
        effort="high",
        person_intervened=False,
        started_at=None,
        ended_at=None,
    )


def finding(criterion: str = "AC-01", location: str = "src/app.py", blocking: bool = True) -> Finding:
    severity = Severity.BLOCKING if blocking else Severity.NON_BLOCKING
    print_of = hashlib.sha256(f"{criterion}\n{location}".encode()).hexdigest()
    return Finding(severity, criterion, location, 1, "título", "corpo", print_of)


def verdict_record(
    step: Step, shas: ShaPair, decision: Decision = Decision.APPROVE, findings: tuple[Finding, ...] = ()
) -> VerdictRecord:
    verdict = Verdict(
        VERDICT_SCHEMA, step.name, step.run_id, step.round_no, PR, shas, decision, "ação", findings, (), (), ("nada",)
    )
    # O hash é recalculado aqui, sem usar o código do registro.
    plain = {
        "schema": VERDICT_SCHEMA,
        "kind": step.name.value,
        "run_id": step.run_id,
        "round_no": step.round_no,
        "pr": PR,
        "shas": {"head": shas.head, "base": shas.base},
        "decision": decision.value,
        "summary": "ação",
        "findings": [
            {
                "severity": f.severity.value,
                "criterion": f.criterion,
                "location": f.location,
                "line": f.line,
                "title": f.title,
                "body": f.body,
                "fingerprint": f.fingerprint,
            }
            for f in findings
        ],
        "criteria": [],
        "sessions": [],
        "not_verified": ["nada"],
        "commands": [],
        "risks": [],
    }
    digest = hashlib.sha256((json.dumps(plain, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode())
    now = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
    return VerdictRecord(step.step_id, VerdictStatus.VALID, None, verdict, digest.hexdigest(), "raw.json", now)


def outcome(step: Step, agent_ms: int | None, specialists: tuple[StepMeasurement, ...] = ()) -> AgentOutcome:
    return AgentOutcome(
        step_id=step.step_id,
        item=step.item,
        session_id="s",
        end=TurnEnd.COMPLETED,
        output={"a": [1, None]},
        last_message=None,
        transcript_path=Path("/x/y.jsonl"),
        transcript_lines=3,
        denials=(),
        user_message_sha256=("0" * 64,),
        measurement=measurement(step, agent_ms),
        specialists=specialists,
    )


def measurement(step: Step, agent_ms: int | None, specialist: str | None = None) -> StepMeasurement:
    return StepMeasurement(
        MEASUREMENT_SCHEMA, step.step_id, AgentRole.DEVELOPER, specialist, step.round_no, "falso", "grande", None,
        "high", agent_ms, None, TokenUsage(None, None, None, None), None,
    )  # fmt: skip


def decision(run_id: str, kind: DecisionKind, subject: str, options: tuple[str, ...]) -> PendingDecision:
    now = datetime(2026, 12, 12, 14, 30, tzinfo=UTC)
    name = f"{run_id}/{kind}/{subject[:12]}"
    return PendingDecision(name, run_id, kind, subject, "título", "contexto", options, DecisionStatus.OPEN, now)


def gate_subject(kind: DecisionKind, shas: ShaPair = SHAS) -> str:
    return hashlib.sha256(f"{kind.value}\n{shas.head}\n{shas.base}".encode()).hexdigest()


def ended(step: Step, clock: FakeClock, seconds: float) -> Step:
    start = clock.now()
    return replace(step, status=StepStatus.DONE, started_at=start, ended_at=start + timedelta(seconds=seconds))


AUTO = {"review_gate": GateMode.AUTO.value, "uat_gate": GateMode.AUTO.value}


def hold_lock(home: Path, run_id: str, ready: multiprocessing.synchronize.Event) -> None:
    """Corpo de um processo que segura a trava até morrer."""
    open_executor_registry(home, FakeClock()).acquire(run_id)
    ready.set()
    time.sleep(60)
