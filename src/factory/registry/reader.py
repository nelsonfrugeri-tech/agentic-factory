"""Leitura do registro, comum aos dois papéis que enxergam o run inteiro."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from factory.contracts import (
    AccessKind,
    AccessRequest,
    AccessStatus,
    AgentRole,
    DecisionKind,
    DecisionStatus,
    InvalidContractError,
    PendingDecision,
    PlanSnapshot,
    Run,
    RunState,
    ShaPair,
    Step,
    StepMeasurement,
    StepName,
    StepStatus,
    TimeKind,
    TimeSegment,
    Verdict,
    VerdictRecord,
    VerdictStatus,
)
from factory.registry.codec import load, parse_time, sha256
from factory.registry.database import Database

ISOLATION_SPECIALIST = "isolation_test"
# Nestes trechos nenhum agente trabalha, mesmo com a etapa em aberto.
_IDLE_KINDS = (TimeKind.PERSON, TimeKind.PAUSED, TimeKind.ASLEEP)


class Reader:
    def __init__(self, database: Database) -> None:
        self._db = database

    def get_run(self, run_id: str) -> Run | None:
        with self._db.read():
            row = self._db.maybe_one("SELECT * FROM runs WHERE run_id = ?", run_id)
            return None if row is None else self._run(row)

    def active_run(self) -> Run | None:
        with self._db.read():
            row = self._db.maybe_one("SELECT * FROM runs WHERE active_slot = 1")
            return None if row is None else self._run(row)

    def steps(self, run_id: str, round_no: int | None = None) -> Sequence[Step]:
        rows = self._db.all(
            "SELECT * FROM steps WHERE run_id = ? AND (? IS NULL OR round_no = ?) ORDER BY rowid",
            run_id,
            round_no,
            round_no,
        )
        return [_step(row) for row in rows]

    def verdict(self, run_id: str, kind: StepName, shas: ShaPair) -> VerdictRecord | None:
        row = self._db.maybe_one(
            "SELECT v.*, r.pr AS run_pr FROM verdicts v JOIN runs r USING (run_id)"
            " WHERE run_id = ? AND kind = ? AND v.head_sha = ? AND v.base_sha = ? AND status = 'valid'"
            " ORDER BY v.round_no DESC LIMIT 1",
            run_id,
            kind,
            shas.head,
            shas.base,
        )
        if row is None or sha256(row["verdict_json"]) != row["verdict_sha256"]:
            return None
        try:
            verdict = load(Verdict, row["verdict_json"])
        except InvalidContractError, ValueError:
            return None
        columns = (row["run_id"], row["kind"], row["run_pr"], shas, row["decision"], row["round_no"])
        if (verdict.run_id, verdict.kind, verdict.pr, verdict.shas, verdict.decision, verdict.round_no) != columns:
            return None
        return VerdictRecord(
            step_id=row["step_id"],
            status=VerdictStatus.VALID,
            reason=row["reason"],
            verdict=verdict,
            verdict_sha256=row["verdict_sha256"],
            raw_path=row["raw_path"],
            created_at=parse_time(row["created_at"]),
        )

    def open_decisions(self, run_id: str) -> Sequence[PendingDecision]:
        rows = self._db.all("SELECT * FROM decisions WHERE run_id = ? AND status = 'open' ORDER BY rowid", run_id)
        return [_decision(row) for row in rows]

    def access_requests(self, run_id: str) -> Sequence[AccessRequest]:
        rows = self._db.all("SELECT * FROM access_requests WHERE run_id = ? ORDER BY rowid", run_id)
        return [access_request(row) for row in rows]

    def measurements(self, run_id: str) -> Sequence[StepMeasurement]:
        rows = self._db.all(
            "SELECT measurement_json FROM measurements JOIN steps USING (step_id)"
            " WHERE run_id = ? ORDER BY measurements.rowid",
            run_id,
        )
        return [load(StepMeasurement, row[0]) for row in rows]

    def time_segments(self, run_id: str) -> Sequence[TimeSegment]:
        rows = self._db.all("SELECT * FROM time_segments WHERE run_id = ? ORDER BY started_at", run_id)
        return [
            TimeSegment(run_id, TimeKind(row["kind"]), parse_time(row["started_at"]), parse_time(row["ended_at"]))
            for row in rows
        ]

    def _run(self, row: sqlite3.Row) -> Run:
        run_id = row["run_id"]
        plan = self._db.maybe_one(
            "SELECT snapshot_json FROM plans WHERE run_id = ? AND revision = ?", run_id, row["plan_revision"]
        )
        rounds_used = self._db.one(
            "SELECT count(DISTINCT head_sha) FROM verdicts"
            " WHERE run_id = ? AND status = 'valid' AND kind IN ('review', 'test')",
            run_id,
        )[0]
        return Run(
            run_id=run_id,
            project_id=row["project_id"],
            repo_path=Path(row["repo_path"]),
            feature=row["feature"],
            goal=row["goal"],
            base_branch=row["base_branch"],
            state=RunState(row["state"]),
            resume_state=RunState(row["resume_state"]) if row["resume_state"] else None,
            state_reason=row["state_reason"],
            plan=None if plan is None else load(PlanSnapshot, plan[0]),
            branch=row["branch"],
            pr=row["pr"],
            shas=ShaPair(row["head_sha"], row["base_sha"]) if row["head_sha"] else None,
            round_no=row["round_no"],
            rounds_used=rounds_used,
            extra_rounds=row["extra_rounds"],
            extra_agent_minutes=row["extra_agent_minutes"],
            agent_ms=self._agent_ms(run_id),
            created_at=parse_time(row["created_at"]),
            updated_at=parse_time(row["updated_at"]),
        )

    def _agent_ms(self, run_id: str) -> int:
        """Tempo medido; sem medição, a duração de relógio da etapa, sem as pausas."""
        rows = self._db.all(
            "SELECT s.started_at, s.ended_at, m.agent_ms, s.step_id,"
            " (SELECT i.agent_ms FROM measurements i WHERE i.step_id = s.step_id AND i.specialist = ?) AS isolation_ms"
            " FROM steps s LEFT JOIN measurements m ON m.step_id = s.step_id AND m.specialist = ''"
            " WHERE s.run_id = ? AND s.role IS NOT NULL AND s.started_at IS NOT NULL",
            ISOLATION_SPECIALIST,
            run_id,
        )
        idle = [segment for segment in self.time_segments(run_id) if segment.kind in _IDLE_KINDS]
        total = 0
        for row in rows:
            if row["agent_ms"] is not None and row["ended_at"] is not None:
                total += row["agent_ms"] + (row["isolation_ms"] or 0)
                continue
            start = parse_time(row["started_at"])
            end = parse_time(row["ended_at"]) if row["ended_at"] else self._db.clock.now()
            total += _milliseconds(start, end) - sum(
                _milliseconds(max(start, segment.started_at), min(end, segment.ended_at)) for segment in idle
            )
        return total


def _milliseconds(start: datetime, end: datetime) -> int:
    return max(0, round((end - start).total_seconds() * 1000))


def _step(row: sqlite3.Row) -> Step:
    return Step(
        step_id=row["step_id"],
        run_id=row["run_id"],
        name=StepName(row["name"]),
        role=AgentRole(row["role"]) if row["role"] else None,
        round_no=row["round_no"],
        sha=row["sha"],
        attempt=row["attempt"],
        item=row["item"],
        status=StepStatus(row["status"]),
        session_id=row["session_id"],
        terminal_id=row["terminal_id"],
        harness=row["harness"],
        model_requested=row["model_requested"],
        effort=row["effort"],
        person_intervened=bool(row["person_intervened"]),
        started_at=parse_time(row["started_at"]) if row["started_at"] else None,
        ended_at=parse_time(row["ended_at"]) if row["ended_at"] else None,
    )


def _decision(row: sqlite3.Row) -> PendingDecision:
    return PendingDecision(
        decision_id=row["decision_id"],
        run_id=row["run_id"],
        kind=DecisionKind(row["kind"]),
        subject_sha256=row["subject_sha256"],
        title=row["title"],
        context=row["context"],
        options=load_options(row["options_json"]),
        status=DecisionStatus(row["status"]),
        created_at=parse_time(row["created_at"]),
    )


def load_options(text: str) -> tuple[str, ...]:
    return load(tuple[str, ...], text)


def access_request(row: sqlite3.Row) -> AccessRequest:
    return AccessRequest(
        request_id=row["request_id"],
        run_id=row["run_id"],
        step_id=row["step_id"],
        kind=AccessKind(row["kind"]),
        target=row["target"],
        reason=row["reason"],
        blocking=bool(row["blocking"]),
        status=AccessStatus(row["status"]),
        decision_id=row["decision_id"],
        created_at=parse_time(row["created_at"]),
    )
