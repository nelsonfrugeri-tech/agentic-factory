"""Decisões do executor como funções puras: recebem o que foi lido e dizem o que vale. Nada aqui age."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from factory.contracts import (
    MAX_ATTEMPTS_PER_STEP,
    VERIFICATION_STEPS,
    AdviceOutcome,
    AdvisorAction,
    Decision,
    DecisionKind,
    PullRequest,
    Run,
    RunState,
    Severity,
    ShaPair,
    Step,
    StepName,
    StepStatus,
    TimeKind,
    TimeSegment,
    VerdictRecord,
    VerdictStatus,
)

# --------------------------------------------------------------------------- respostas da pessoa

# A pessoa lê estes textos no form. O servidor MCP mostra e devolve exatamente o que está aqui.
ACCEPT: Final = "aceitar"
REFUSE: Final = "recusar"
CONTINUE: Final = "continuar"
CHANGE_PLAN: Final = "mudar o plano"
END: Final = "encerrar"
RETRY: Final = "tentar de novo"
FIX: Final = "corrigir de novo"
ALLOW: Final = "permitir"
GRANT: Final = "liberar"
DENY: Final = "negar"
ACCEPT_ALERT: Final = "aceitar o alerta"
CHECK_AGAIN: Final = "verificar de novo"

OPTIONS: Final[Mapping[DecisionKind, tuple[str, ...]]] = {
    DecisionKind.REVIEW_GATE: (ACCEPT, REFUSE),
    DecisionKind.UAT_GATE: (ACCEPT, REFUSE),
    DecisionKind.LIMIT: (CONTINUE, CHANGE_PLAN, END),
    DecisionKind.SAME_FINDING: (FIX, CHANGE_PLAN, END),
    DecisionKind.SECURITY_STOP: (CHECK_AGAIN, END),
    DecisionKind.SESSION_ALERT: (ACCEPT_ALERT, END),
    DecisionKind.ACCESS: (GRANT, DENY),
    DecisionKind.DEPENDENCY: (ALLOW, REFUSE, END),
    DecisionKind.PROTECTED_PATH: (ALLOW, REFUSE, END),
    DecisionKind.CRITICAL_POINT: (CONTINUE, CHANGE_PLAN, END),
    DecisionKind.ISOLATION_FAILED: (RETRY, END),
    DecisionKind.UNFORESEEN: (RETRY, CHANGE_PLAN, END),
    DecisionKind.DELIVERY_FAILED: (RETRY, END),
}
GATES: Final = (DecisionKind.REVIEW_GATE, DecisionKind.UAT_GATE)


def destination(kind: DecisionKind, option: str, resume: RunState | None) -> RunState:
    """Para onde o run vai com esta resposta."""
    if option == END:
        return RunState.NOT_DELIVERED
    if option == CHANGE_PLAN:
        return RunState.DRAFT
    back_to_developer = option in (FIX, REFUSE) or (kind is DecisionKind.CRITICAL_POINT and option == CONTINUE)
    return RunState.BUILDING if back_to_developer or resume is None else resume


def digest(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def gate_subject(kind: DecisionKind, shas: ShaPair) -> str:
    """O registro confere esta mesma fórmula antes de deixar o gate passar."""
    return digest(kind.value, shas.head, shas.base)


# --------------------------------------------------------------------------- rodadas, tentativas e limites


def needs_round(run: Run, steps: Iterable[Step]) -> bool:
    """Em `building`: a rodada atual já entregou um trabalho, então a correção é outra rodada."""
    if run.round_no == 0:
        return True
    return any(
        step.name not in (StepName.BUILD, StepName.ADVISE)
        or (step.name is StepName.BUILD and step.status is StepStatus.DONE)
        for step in steps
    )


def limit_reached(run: Run, new_round: bool) -> str | None:
    """Só uma rodada nova esbarra no limite de rodadas: a última, se aprovada, segue."""
    if run.plan is None:
        return None
    if run.agent_ms >= (run.plan.limits.max_agent_minutes + run.extra_agent_minutes) * 60_000:
        return "minutes"
    if new_round and run.rounds_used >= run.plan.limits.max_rounds + run.extra_rounds:
        return "rounds"
    return None


def next_attempt(steps: Sequence[Step], advised: bool) -> int | None:
    """Número da próxima tentativa, ou None se acabaram. Interrupção não é culpa do agente e não conta."""
    failed = sum(step.status is StepStatus.INVALID for step in steps)
    if failed >= MAX_ATTEMPTS_PER_STEP + advised:
        return None
    return max((step.attempt for step in steps), default=0) + 1


def active_ms(start: datetime, now: datetime, segments: Iterable[TimeSegment]) -> int:
    """Duração sem os trechos em que o agente não podia trabalhar."""
    idle = sum(
        max(0.0, (min(now, item.ended_at) - max(start, item.started_at)).total_seconds())
        for item in segments
        if item.kind in (TimeKind.PERSON, TimeKind.PAUSED, TimeKind.ASLEEP)
    )
    return round(((now - start).total_seconds() - idle) * 1000)


def time_kind(state: RunState, agent_working: bool) -> TimeKind:
    if agent_working:
        return TimeKind.AGENT
    if state is RunState.PAUSED:
        return TimeKind.PAUSED
    if state in (RunState.DRAFT, RunState.WAITING_PERSON, RunState.REVIEW_GATE, RunState.UAT_GATE):
        return TimeKind.PERSON
    if state in (RunState.PUBLISHING, RunState.MERGING):
        return TimeKind.GITHUB
    return TimeKind.FACTORY


# --------------------------------------------------------------------------- vereditos e merge

_PRECEDENCE: Final = (
    Decision.STOP,
    Decision.NEEDS_PERSON,
    Decision.REJECT,
    Decision.LIMIT_SUSPECTED,
    Decision.INCONCLUSIVE,
    Decision.RESERVATIONS,
    Decision.APPROVE,
)


def combine(records: Mapping[StepName, VerdictRecord | None]) -> Decision:
    """O resultado dos três. Veredito que falta vale, no máximo, `inconclusive`: nunca aprova."""
    found = {
        record.verdict.decision
        if record is not None and record.status is VerdictStatus.VALID and record.verdict is not None
        else Decision.INCONCLUSIVE
        for record in (records.get(kind) for kind in VERIFICATION_STEPS)
    }
    return next(decision for decision in _PRECEDENCE if decision in found)


def repeated_findings(records: Iterable[VerdictRecord], earlier: Iterable[str]) -> tuple[str, ...]:
    known = set(earlier)
    findings = (finding for record in records if record.verdict for finding in record.verdict.findings)
    return tuple(f.title for f in findings if f.severity is Severity.BLOCKING and f.fingerprint in known)


def merge_blockers(run: Run, pr: PullRequest, records: Mapping[StepName, VerdictRecord | None]) -> tuple[str, ...]:
    """Tudo o que impede o merge. Vazio é a única resposta que libera."""
    problems = []
    if run.state is not RunState.MERGING:
        problems.append("o run não está na etapa de merge")
    if run.pr is None or pr.number != run.pr or not pr.open or pr.merged:
        problems.append("o PR não é o do run ou não está aberto")
    if run.shas is None or pr.shas != run.shas:
        problems.append("o PR ou a base mudou depois da verificação")
    for kind in VERIFICATION_STEPS:
        record = records.get(kind)
        verdict = record.verdict if record is not None and record.status is VerdictStatus.VALID else None
        if verdict is None:
            problems.append(f"{kind}: sem veredito válido")
        elif (verdict.kind, verdict.run_id, verdict.pr, verdict.shas) != (kind, run.run_id, run.pr, run.shas):
            problems.append(f"{kind}: o veredito é de outro commit")
        elif verdict.decision is not Decision.APPROVE:
            problems.append(f"{kind}: {verdict.decision}")
    return tuple(problems)


# --------------------------------------------------------------------------- advisor-factory

ADVICE_SCHEMA: Final[Mapping[str, object]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "action", "guidance", "evidence"],
    "properties": {
        "schema_version": {"type": "integer", "const": 1},
        "action": {"type": "string", "minLength": 1, "maxLength": 60},
        "guidance": {"type": "string", "minLength": 1, "maxLength": 1500},
        "evidence": {
            "type": "array",
            "minItems": 1,
            "maxItems": 10,
            "items": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
    },
}
FOR_DEVELOPER: Final = frozenset(
    {
        AdvisorAction.RETRY_STEP,
        AdvisorAction.RESTART_WITH_HANDOFF,
        AdvisorAction.SEND_GUIDANCE,
        AdvisorAction.PAUSE,
    }
)
# Orientar quem avalia seria influir no veredito; por isso a orientação só chega ao developer-factory.
FOR_VERIFIER: Final = FOR_DEVELOPER - {AdvisorAction.SEND_GUIDANCE}


@dataclass(frozen=True, slots=True)
class Judged:
    """O que o código faz com a recomendação. `execute` só existe quando ela foi aceita."""

    outcome: AdviceOutcome
    action: str
    guidance: str
    evidence: tuple[str, ...]
    execute: AdvisorAction | None = None


def judge_advice(output: Mapping[str, object] | None, executable: frozenset[AdvisorAction]) -> Judged:
    data = output or {}
    action, guidance, evidence = data.get("action"), data.get("guidance"), data.get("evidence")
    if (
        set(data) != {"schema_version", "action", "guidance", "evidence"}
        or data["schema_version"] != 1
        or not isinstance(action, str)
        or not 0 < len(action) <= 60
        or not isinstance(guidance, str)
        or not 0 < len(guidance) <= 1500
        or not isinstance(evidence, (list, tuple))
        or not 0 < len(evidence) <= 10
        or not all(isinstance(item, str) and item for item in evidence)
    ):
        return Judged(AdviceOutcome.INVALID_OUTPUT, "", "O advisor-factory não deu uma recomendação válida.", ())
    texts = tuple(str(item) for item in evidence)
    if action not in AdvisorAction:
        return Judged(AdviceOutcome.REFUSED_FORBIDDEN, action, guidance, texts)
    known = AdvisorAction(action)
    if known not in executable:
        return Judged(AdviceOutcome.SHOWN_TO_PERSON, action, guidance, texts)
    return Judged(AdviceOutcome.EXECUTED, action, guidance, texts, known)
