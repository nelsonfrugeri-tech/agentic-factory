"""O que um agente pode gravar: pedidos de acesso e o fim da própria etapa. Nada aqui aprova."""

from __future__ import annotations

from collections.abc import Sequence

from factory.contracts import (
    AccessKind,
    AccessRequest,
    AgentFinish,
    CriterionEvidence,
    InboxKind,
    InboxOrigin,
    InvalidContractError,
    PermanentError,
    StepStatus,
)
from factory.registry.codec import dump
from factory.registry.database import Database
from factory.registry.reader import access_request

_OPEN = (StepStatus.PENDING, StepStatus.RUNNING)


class SqliteAgentRegistry:
    def __init__(self, database: Database, step_id: str) -> None:
        self._db = database
        self._step_id = step_id
        row = self._db.maybe_one("SELECT run_id FROM steps WHERE step_id = ?", step_id)
        if row is None:
            raise PermanentError(f"etapa desconhecida: {step_id}")
        self._run_id: str = row["run_id"]

    @property
    def step_id(self) -> str:
        return self._step_id

    def request_access(self, kind: AccessKind, target: str, reason: str, blocking: bool) -> AccessRequest:
        """Sempre nasce pendente. A regra e a pessoa respondem pelo executor."""
        with self._db.write():
            self._require_open()
            repeated = self._db.maybe_one(
                "SELECT * FROM access_requests WHERE step_id = ? AND kind = ? AND target = ? AND blocking = ?",
                self._step_id,
                kind,
                target,
                int(blocking),
            )
            if repeated is not None:
                return access_request(repeated)
            number = self._db.one("SELECT count(*) + 1 FROM access_requests")[0]
            request_id = f"acc-{number:04d}"
            self._db.execute(
                "INSERT INTO access_requests (request_id, run_id, step_id, kind, target, reason, blocking, status,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending_person', ?)",
                request_id,
                self._run_id,
                self._step_id,
                kind,
                target,
                reason,
                int(blocking),
                self._db.now(),
            )
            return access_request(self._db.one("SELECT * FROM access_requests WHERE request_id = ?", request_id))

    def access_status(self, request_id: str) -> AccessRequest | None:
        row = self._db.maybe_one(
            "SELECT * FROM access_requests WHERE request_id = ? AND step_id = ?", request_id, self._step_id
        )
        return None if row is None else access_request(row)

    def finish(self, outcome: AgentFinish, summary: str, evidence: Sequence[CriterionEvidence]) -> None:
        with self._db.write():
            self._require_open()
            waiting = self._db.maybe_one(
                "SELECT 1 FROM inbox WHERE step_id = ? AND kind = ? AND consumed_at IS NULL",
                self._step_id,
                InboxKind.AGENT_FINISH,
            )
            if waiting is not None:
                return
            self._db.execute(
                "INSERT INTO inbox (run_id, origin, step_id, kind, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                self._run_id,
                InboxOrigin.AGENT,
                self._step_id,
                InboxKind.AGENT_FINISH,
                dump({"outcome": outcome, "summary": summary, "evidence": evidence}),
                self._db.now(),
            )

    def _require_open(self) -> None:
        if self._db.one("SELECT status FROM steps WHERE step_id = ?", self._step_id)[0] not in _OPEN:
            raise InvalidContractError("esta etapa já terminou")
