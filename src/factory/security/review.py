"""Confere a saída do agente que investiga o código: formato, SHA, testes previstos e prova de cada teste."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from factory.contracts import (
    AgentRole,
    CriterionEvidence,
    EvidenceRecord,
    Finding,
    Scenario,
    ScenarioKind,
    ScenarioStatus,
    Severity,
    VerificationContext,
)
from factory.documents.commands import LIMIT_TEXT
from factory.documents.outcome import Attempt, Outcome, RecorderCall, classify, proof_problem
from factory.documents.scenarios import with_dependencies
from factory.security.facts import strings
from factory.security.scan import finding, write_atomic
from factory.security.schema import load_schema, problems
from factory.security.secrets import Secrets

OUT_DIR: Final = ".factory-out"
EVIDENCE_DIR: Final = "security"


class InvalidOutputError(Exception):
    """A saída do agente não serve. A mensagem explica o motivo, sem citar o conteúdo."""


@dataclass(frozen=True, slots=True)
class CheckedReview:
    summary: str
    findings: tuple[Finding, ...]
    criteria: tuple[CriterionEvidence, ...]
    outcomes: tuple[Outcome, ...] = ()  # o que o código concluiu de cada teste, na ordem de `criteria`


def security_scenarios(scenarios: Sequence[Scenario]) -> tuple[Scenario, ...]:
    return tuple(s for s in scenarios if s.kind is ScenarioKind.SECURITY)


def security_runs(scenarios: Sequence[Scenario]) -> tuple[Scenario, ...]:
    """Os testes de segurança e, antes de cada um, os cenários de que ele depende (o build, por exemplo).

    A etapa roda num worktree próprio: sem a dependência, o teste acha o programa ausente e falha por fora do produto.
    """
    return with_dependencies(scenarios, security_scenarios(scenarios))


def check_review(
    output: Mapping[str, object] | None,
    ctx: VerificationContext,
    secrets: Secrets,
    calls: Sequence[RecorderCall] = (),
) -> CheckedReview:
    """Levanta InvalidOutputError. A prova é copiada para a pasta de evidência, já sem segredos.

    `calls`: as chamadas do gravador na conversa gravada do agente. Registro sem chamada que o prove não vale (B-19).
    """
    if output is None:
        raise InvalidOutputError("o agente não entregou resultado")
    found = problems(output, load_schema("security-review"))
    if found:
        raise InvalidOutputError(found[0])
    if secrets.leaked("\n".join(strings(output))):
        raise InvalidOutputError("a saída contém o valor de um segredo")
    if output["sha"] != ctx.shas.head:
        raise InvalidOutputError("a saída é de outro SHA")
    data: Mapping[str, Any] = output
    findings = tuple(
        finding(
            Severity(item["severity"]), None if item["criterion"] == "none" else item["criterion"],
            secrets.hide(item["file"]), item["line"], secrets.hide(item["title"]), secrets.hide(item["body"]),
        )
        for item in data["findings"]
    )  # fmt: skip
    pairs = _criteria(data["results"], ctx, secrets, calls)
    return CheckedReview(
        secrets.hide(data["summary"]), findings, tuple(c for c, _ in pairs), tuple(o for _, o in pairs)
    )


def failed_scenarios(criteria: Sequence[CriterionEvidence]) -> tuple[Finding, ...]:
    """Um achado grave por teste que falhou, com a impressão digital igual entre rodadas, como no tester-factory.

    É o que permite ver que a mesma falha voltou. O relatório não lista estes achados: ele já mostra o teste.
    """
    return tuple(
        finding(
            Severity.BLOCKING, c.criterion, c.scenario_id or c.criterion, None,
            f"Cenário {c.scenario_id or c.criterion} falhou",
            f"Esperado: {c.expected[:600]}\nObservado: {c.observed[:600]}",
        )
        for c in criteria
        if c.status is ScenarioStatus.FAILED
    )  # fmt: skip


def _criteria(
    results: Sequence[Mapping[str, Any]], ctx: VerificationContext, secrets: Secrets, calls: Sequence[RecorderCall]
) -> list[tuple[CriterionEvidence, Outcome]]:
    planned = security_runs(ctx.scenarios)
    by_id = {result["id"]: result for result in results}
    if len(by_id) != len(results) or set(by_id) != {scenario.id for scenario in planned}:
        raise InvalidOutputError("os testes do resultado não são os testes de segurança previstos no plano")
    pairs = [_criterion(scenario, by_id, ctx, secrets, calls) for scenario in planned]
    status = {c.scenario_id: c.status for c, _ in pairs}
    checked = []
    for scenario, (c, outcome) in zip(planned, pairs, strict=True):
        late = [dep for dep in scenario.depends_on if dep in status and status[dep] is not ScenarioStatus.PASSED]
        if c.status is ScenarioStatus.PASSED and late:
            reason = f"depende de {', '.join(late)}, que não passou"
            c = CriterionEvidence(
                c.criterion,
                c.scenario_id,
                c.producer,
                ScenarioStatus.BLOCKED,
                c.expected,
                c.observed,
                reason,
                c.records,
            )
            outcome = Outcome.NOT_RUN
        checked.append((c, outcome))
    return [
        (c, outcome)
        for scenario, (c, outcome) in zip(planned, checked, strict=True)
        if scenario.kind is ScenarioKind.SECURITY
    ]


def _criterion(
    scenario: Scenario,
    by_id: Mapping[str, Mapping[str, Any]],
    ctx: VerificationContext,
    secrets: Secrets,
    calls: Sequence[RecorderCall],
) -> tuple[CriterionEvidence, Outcome]:
    """O status sai dos registros, pelo código. O que o agente disse só vale quando não há registro."""
    result = by_id[scenario.id]
    said = ScenarioStatus(result["status"])
    name = f"teste {scenario.id}"
    if result["expected"] != scenario.expected:
        raise InvalidOutputError(f"{name}: o resultado esperado foi alterado")
    loaded = _records(scenario, result["records"], ctx, secrets)
    records = tuple(record for record, _ in loaded)
    if said in (ScenarioStatus.PASSED, ScenarioStatus.FAILED) and not records:
        raise InvalidOutputError(f"{name}: não há registro de execução")
    if said is ScenarioStatus.NOT_RUN and records:
        raise InvalidOutputError(f"{name}: consta como não executado, mas há registro de execução")
    problem = proof_problem(scenario.id, scenario.command or None, records, list(calls), ctx.work_dir / OUT_DIR)
    if problem is not None:
        raise InvalidOutputError(f"{name}: {problem}")
    active = {kind: LIMIT_TEXT[kind] for kind in ctx.limits}
    accepted = f"{scenario.id}@{ctx.shas.head}" in ctx.accepted_limits
    found = classify(scenario, [Attempt(record, output) for record, output in loaded], active, accepted)
    status, reason = found.status, result["reason"]
    if found.outcome is Outcome.NOT_RUN:
        status = said
        if not (reason or "").strip():
            raise InvalidOutputError(f"{name}: falta o motivo de não ter resultado")
    elif found.outcome is Outcome.SUSPECTED:
        reason = f"possível limite do ambiente; a pessoa decide: {found.signal}"
    elif found.limit is not None:
        reason = found.limit.detail
    evidence = CriterionEvidence(
        criterion=scenario.criterion,
        scenario_id=scenario.id,
        producer=AgentRole.SECURITY,
        status=status,
        expected=scenario.expected,
        observed=secrets.hide(result["observed"]),
        reason=secrets.hide(reason) if reason else None,
        records=records,
        limit=found.limit,
    )
    return evidence, found.outcome


def _records(
    scenario: Scenario, listed: Sequence[str], ctx: VerificationContext, secrets: Secrets
) -> tuple[tuple[EvidenceRecord, str], ...]:
    out = ctx.work_dir / OUT_DIR
    name = f"teste {scenario.id}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", scenario.id):
        raise InvalidOutputError("id de teste inválido no plano")
    on_disk = {f"{scenario.id}/{path.name}" for path in (out / scenario.id).glob("attempt-*.json")}
    if set(listed) != on_disk or len(set(listed)) != len(listed):
        raise InvalidOutputError(f"{name}: as execuções listadas não são as gravadas no disco")
    try:
        return tuple(_record(out, path, scenario.id, ctx, secrets) for path in listed)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise InvalidOutputError(f"{name}: registro de execução ilegível") from error


def _record(
    out: Path, relative: str, scenario_id: str, ctx: VerificationContext, secrets: Secrets
) -> tuple[EvidenceRecord, str]:
    if out.is_symlink():
        raise ValueError("a pasta de evidência é um link")
    data = json.loads((out / _inside(out, relative)).read_text(encoding="utf-8"))
    if data["scenario_id"] != scenario_id or data["sha"] != ctx.shas.head:
        raise InvalidOutputError(f"teste {scenario_id}: o registro é de outro teste ou de outro SHA")
    if Path(data["cwd"]).resolve() != ctx.work_dir.resolve():
        raise InvalidOutputError(f"teste {scenario_id}: o registro rodou fora da pasta testada")
    target = ctx.evidence_dir / EVIDENCE_DIR
    output = []
    for stream in ("stdout", "stderr"):
        log = _inside(out, data[stream]["path"])
        raw = (out / log).read_bytes()
        if hashlib.sha256(raw).hexdigest() != data[stream]["sha256"]:
            raise InvalidOutputError(f"teste {scenario_id}: a saída gravada mudou depois da execução")
        output.append(raw.decode("utf-8", errors="replace")[-20_000:])
        write_atomic(target / log, secrets.hide(raw.decode("utf-8", errors="replace")))
    text = secrets.hide(json.dumps(data, ensure_ascii=False, indent=1))
    write_atomic(target / relative, text)
    exit_code, timed_out, spawn = data["exit_code"], data["timed_out"], data.get("spawn_error")
    if not isinstance(timed_out, bool) or not (exit_code is None or type(exit_code) is int):
        raise ValueError("tipo errado")
    if spawn is not None and not isinstance(spawn, str):
        raise ValueError("tipo errado")
    record = EvidenceRecord(
        path=f"{EVIDENCE_DIR}/{relative}",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        sha=ctx.shas.head,
        command=tuple(secrets.hide(str(part)) for part in data["command"]),
        started_at=datetime.fromisoformat(data["started_at"]),
        ended_at=datetime.fromisoformat(data["ended_at"]),
        exit_code=exit_code,
        timed_out=timed_out,
        spawn_error=spawn,
    )
    return record, "\n".join(output)


def _inside(root: Path, relative: str) -> Path:
    """Caminho relativo, já resolvido. O agente escreve aqui: um link ou `..` poderia apontar para outro arquivo."""
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("fora da pasta de evidência")
    return path.relative_to(root.resolve())
