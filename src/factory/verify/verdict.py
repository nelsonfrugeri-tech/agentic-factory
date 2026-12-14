"""Montagem, serialização e hash do veredito. Tudo aqui é código: o texto do agente só entra depois de validado."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from factory.contracts import (
    AgentOutcome,
    CriterionEvidence,
    EvidenceRecord,
    Finding,
    Redactor,
    SessionReading,
    StepName,
    TurnEnd,
    Verdict,
    VerdictRecord,
    VerdictStatus,
    VerificationContext,
)

Now = Callable[[], datetime]


class Invalid(Exception):
    """A saída do agente ou a evidência fora do contrato. O motivo vai para o registro."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def fingerprint(criterion: str | None, location: str) -> str:
    return hashlib.sha256(f"{criterion or 'none'}\n{location}".encode()).hexdigest()


def step_id_of(ctx: VerificationContext, name: StepName) -> str:
    return f"{ctx.run.run_id}/{name.value}/{ctx.run.round_no}/{ctx.attempt}/main"


def session_id_of(step_id: str) -> str:
    """Determinístico: repetir next_tasks dá a mesma tarefa."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"factory:{step_id}"))


def change_of(ctx: VerificationContext) -> str:
    """O que o agente verifica, nas palavras do pedido: o PR ou, sem ele, a branch do run e o par de SHAs."""
    if ctx.run.pr is not None:
        return f"pull request {ctx.run.pr} at commit {ctx.shas.head}"
    return f"the change from base {ctx.shas.base} to commit {ctx.shas.head} on branch {ctx.run.branch}"


def pick_outcome(step_id: str, done: Sequence[AgentOutcome]) -> AgentOutcome:
    if not done:
        raise Invalid("nenhuma saída do agente")
    mine = [o for o in done if o.step_id == step_id]
    if not mine:
        raise Invalid("saída de outra etapa ou de outro run")
    if len(mine) > 1:
        raise Invalid("mais de uma saída para a mesma etapa")
    outcome = mine[0]
    if outcome.end is not TurnEnd.COMPLETED:
        raise Invalid(f"o turno terminou como {outcome.end.value}")
    return outcome


def _finding(f: Finding) -> dict[str, object]:
    return {
        "severity": f.severity.value,
        "criterion": f.criterion,
        "location": f.location,
        "line": f.line,
        "title": f.title,
        "body": f.body,
        "fingerprint": f.fingerprint,
    }


def _record(r: EvidenceRecord) -> dict[str, object]:
    return {
        "path": r.path,
        "sha256": r.sha256,
        "sha": r.sha,
        "command": list(r.command),
        "started_at": iso(r.started_at),
        "ended_at": iso(r.ended_at),
        "exit_code": r.exit_code,
        "timed_out": r.timed_out,
        "spawn_error": r.spawn_error,
    }


def _criterion(c: CriterionEvidence) -> dict[str, object]:
    return {
        "criterion": c.criterion,
        "scenario_id": c.scenario_id,
        "producer": c.producer and c.producer.value,
        "status": c.status.value,
        "expected": c.expected,
        "observed": c.observed,
        "reason": c.reason,
        "records": [_record(r) for r in c.records],
        "limit": c.limit and {"kind": c.limit.kind.value, "detail": c.limit.detail},
    }


def _session(s: SessionReading) -> dict[str, object]:
    return {
        "session_id": s.session_id,
        "role": s.role.value,
        "through_line": s.through_line,
        "classification": s.classification.value,
        "reason_lines": list(s.reason_lines),
        "accepted_by": s.accepted_by,
    }


def verdict_to_dict(v: Verdict) -> dict[str, object]:
    """Forma JSON de `factory.verdict/2`, igual à de docs/contracts.md seção 3.2."""
    return {
        "schema": v.schema,
        "kind": v.kind.value,
        "run_id": v.run_id,
        "round_no": v.round_no,
        "pr": v.pr,
        "shas": {"head": v.shas.head, "base": v.shas.base},
        "decision": v.decision.value,
        "summary": v.summary,
        "findings": [_finding(f) for f in v.findings],
        "criteria": [_criterion(c) for c in v.criteria],
        "sessions": [_session(s) for s in v.sessions],
        "not_verified": list(v.not_verified),
        "commands": [_criterion(c) for c in v.commands],
        "risks": [{"risk_id": r.risk_id, "outcome": r.outcome.value, "observed": r.observed} for r in v.risks],
    }


def canonical_json(data: object) -> str:
    """Chaves ordenadas, recuo 2, sem escapar Unicode e com quebra de linha final."""
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def verdict_sha256(v: Verdict) -> str:
    return hashlib.sha256(canonical_json(verdict_to_dict(v)).encode()).hexdigest()


def valid_record(step_id: str, verdict: Verdict, raw_path: str, now: datetime) -> VerdictRecord:
    return VerdictRecord(step_id, VerdictStatus.VALID, None, verdict, verdict_sha256(verdict), raw_path, now)


def invalid_record(step_id: str, reason: str, raw_path: str, now: datetime, redactor: Redactor) -> VerdictRecord:
    text = redactor.redact(" ".join(reason.split()))[:300] or "saída inválida"
    return VerdictRecord(step_id, VerdictStatus.INVALID, text, None, None, raw_path, now)
