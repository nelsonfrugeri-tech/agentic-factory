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


def security_scenarios(scenarios: Sequence[Scenario]) -> tuple[Scenario, ...]:
    return tuple(s for s in scenarios if s.kind is ScenarioKind.SECURITY)


def check_review(output: Mapping[str, object] | None, ctx: VerificationContext, secrets: Secrets) -> CheckedReview:
    """Levanta InvalidOutputError. A prova é copiada para a pasta de evidência, já sem segredos."""
    if output is None:
        raise InvalidOutputError("o agente não entregou resultado")
    found = problems(output, load_schema("security-review"))
    if found:
        raise InvalidOutputError(found[0])
    if secrets.leaked("\n".join(strings(output))):
        raise InvalidOutputError("a saída contém o valor de um segredo")
    if output["sha"] != ctx.shas.head:
        raise InvalidOutputError("a saída é de outro SHA")
    if output["pr"] != ctx.run.pr:
        raise InvalidOutputError("o PR da saída difere do PR da etapa")
    data: Mapping[str, Any] = output
    findings = tuple(
        finding(
            Severity(item["severity"]), None if item["criterion"] == "none" else item["criterion"],
            secrets.hide(item["file"]), item["line"], secrets.hide(item["title"]), secrets.hide(item["body"]),
        )
        for item in data["findings"]
    )  # fmt: skip
    return CheckedReview(secrets.hide(data["summary"]), findings, _criteria(data["results"], ctx, secrets))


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
    results: Sequence[Mapping[str, Any]], ctx: VerificationContext, secrets: Secrets
) -> tuple[CriterionEvidence, ...]:
    planned = security_scenarios(ctx.scenarios)
    by_id = {result["id"]: result for result in results}
    if len(by_id) != len(results) or set(by_id) != {scenario.id for scenario in planned}:
        raise InvalidOutputError("os testes do resultado não são os testes de segurança previstos no plano")
    return tuple(_criterion(scenario, by_id, ctx, secrets) for scenario in planned)


def _criterion(
    scenario: Scenario, by_id: Mapping[str, Mapping[str, Any]], ctx: VerificationContext, secrets: Secrets
) -> CriterionEvidence:
    result = by_id[scenario.id]
    status = ScenarioStatus(result["status"])
    name = f"teste {scenario.id}"
    if result["expected"] != scenario.expected:
        raise InvalidOutputError(f"{name}: o resultado esperado foi alterado")
    records = _records(scenario, result["records"], ctx, secrets)
    if status in (ScenarioStatus.PASSED, ScenarioStatus.FAILED) and not records:
        raise InvalidOutputError(f"{name}: não há registro de execução")
    if status in (ScenarioStatus.BLOCKED, ScenarioStatus.NOT_RUN) and not (result["reason"] or "").strip():
        raise InvalidOutputError(f"{name}: falta o motivo de não ter resultado")
    if status is ScenarioStatus.NOT_RUN and records:
        raise InvalidOutputError(f"{name}: consta como não executado, mas há registro de execução")
    if status is ScenarioStatus.PASSED:
        if any(record.timed_out or record.exit_code != scenario.expect_exit for record in records):
            raise InvalidOutputError(f"{name}: consta como aprovado, mas uma execução terminou de outra forma")
        if any(by_id[dep]["status"] != "passed" for dep in scenario.depends_on if dep in by_id):
            raise InvalidOutputError(f"{name}: consta como aprovado, mas depende de um teste que não passou")
    return CriterionEvidence(
        criterion=scenario.criterion,
        scenario_id=scenario.id,
        producer=AgentRole.SECURITY,
        status=status,
        expected=scenario.expected,
        observed=secrets.hide(result["observed"]),
        reason=secrets.hide(result["reason"]) if result["reason"] else None,
        records=records,
    )


def _records(
    scenario: Scenario, listed: Sequence[str], ctx: VerificationContext, secrets: Secrets
) -> tuple[EvidenceRecord, ...]:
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


def _record(out: Path, relative: str, scenario_id: str, ctx: VerificationContext, secrets: Secrets) -> EvidenceRecord:
    if out.is_symlink():
        raise ValueError("a pasta de evidência é um link")
    data = json.loads((out / _inside(out, relative)).read_text(encoding="utf-8"))
    if data["scenario_id"] != scenario_id or data["sha"] != ctx.shas.head:
        raise InvalidOutputError(f"teste {scenario_id}: o registro é de outro teste ou de outro SHA")
    target = ctx.evidence_dir / EVIDENCE_DIR
    for stream in ("stdout", "stderr"):
        log = _inside(out, data[stream]["path"])
        raw = (out / log).read_bytes()
        if hashlib.sha256(raw).hexdigest() != data[stream]["sha256"]:
            raise InvalidOutputError(f"teste {scenario_id}: a saída gravada mudou depois da execução")
        write_atomic(target / log, secrets.hide(raw.decode("utf-8", errors="replace")))
    text = secrets.hide(json.dumps(data, ensure_ascii=False, indent=1))
    write_atomic(target / relative, text)
    exit_code, timed_out = data["exit_code"], data["timed_out"]
    if not isinstance(timed_out, bool) or not (exit_code is None or type(exit_code) is int):
        raise ValueError("tipo errado")
    return EvidenceRecord(
        path=f"{EVIDENCE_DIR}/{relative}",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        sha=ctx.shas.head,
        command=tuple(secrets.hide(str(part)) for part in data["command"]),
        started_at=datetime.fromisoformat(data["started_at"]),
        ended_at=datetime.fromisoformat(data["ended_at"]),
        exit_code=exit_code,
        timed_out=timed_out,
    )


def _inside(root: Path, relative: str) -> Path:
    """Caminho relativo, já resolvido. O agente escreve aqui: um link ou `..` poderia apontar para outro arquivo."""
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("fora da pasta de evidência")
    return path.relative_to(root.resolve())
