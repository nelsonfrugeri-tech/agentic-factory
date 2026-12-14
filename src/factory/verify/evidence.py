"""Confere `.factory-out/` do tester-factory e monta a evidência por critério.

O código copia a pasta, recalcula todos os hashes na cópia e só confia no que a cópia prova. O que a conferência
não prova: que o comando de fato rodou. Um registro forjado com hashes coerentes passaria; a repetição do cenário
principal depois da entrega é a defesa contra isso.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from factory.contracts import (
    AgentRole,
    CriterionEvidence,
    EvidenceRecord,
    Redactor,
    Scenario,
    ScenarioKind,
    ScenarioStatus,
    VerificationContext,
)
from factory.verify.verdict import Invalid

OUT_DIR: Final = ".factory-out"
MAX_EVIDENCE_BYTES: Final = 100_000_000
MAX_REPORT_BYTES: Final = 1_000_000

_REPORT_KEYS: Final = {"sha", "scenarios_sha256", "contract_gaps", "results"}
_RESULT_KEYS: Final = {"id", "status", "expected", "observed", "reason", "records"}
_RECORD_PATH: Final = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)/attempt-([1-9][0-9]*)\.json")
_ATTEMPT_FILE: Final = re.compile(r"attempt-([0-9]+)\.json")


@dataclass(frozen=True, slots=True)
class Checked:
    criteria: tuple[CriterionEvidence, ...]
    gaps: tuple[str, ...]


def copy_evidence(worktree: Path, dest: Path) -> Path:
    """Copia `.factory-out/` para `dest`. Link simbólico ou tamanho acima do limite: Invalid."""
    src = worktree / OUT_DIR
    if src.is_symlink() or not src.is_dir():
        raise Invalid(f"a pasta {OUT_DIR} não existe no worktree")
    _scan(src)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, symlinks=True)
    _scan(dest)
    return dest


def _scan(root: Path) -> None:
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink():
            raise Invalid("link simbólico na evidência")
        if path.is_file():
            total += path.stat().st_size
    if total > MAX_EVIDENCE_BYTES:
        raise Invalid("evidência maior que o limite")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _inside(root: Path, rel: object) -> Path:
    if not isinstance(rel, str) or not rel or rel.startswith("/") or ".." in rel.split("/"):
        raise Invalid("caminho de evidência fora da pasta")
    path = root / rel  # sem ".." e sem link simbólico: a cópia foi varrida
    if not path.is_file():
        raise Invalid(f"arquivo de evidência ausente: {rel[:80]}")
    return path


def _json_file(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_REPORT_BYTES:
        raise Invalid(f"{path.name} ausente ou grande demais")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Invalid(f"{path.name} não é JSON válido") from exc
    if not isinstance(data, dict):
        raise Invalid(f"{path.name} não é um objeto JSON")
    return data


def _moment(value: object) -> datetime:
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise Invalid("data de registro sem fuso ou ilegível")
    return moment.astimezone(UTC)


def _check_files(root: Path, entries: object) -> None:
    """Cada arquivo citado existe na cópia e tem o hash gravado."""
    if not isinstance(entries, list):
        raise Invalid("lista de arquivos do registro ilegível")
    for info in entries:
        if not isinstance(info, dict) or _sha256(_inside(root, info.get("path"))) != info.get("sha256"):
            raise Invalid("hash de arquivo de evidência não confere")


def _load_record(root: Path, rel: str, base: str, scenario: Scenario, head: str) -> EvidenceRecord:
    path = _inside(root, rel)
    data = _json_file(path)
    where = f"registro {rel}"
    attempt = int(rel.rsplit("-", 1)[1].removesuffix(".json"))
    if data.get("schema") != 1 or data.get("scenario_id") != scenario.id or data.get("attempt") != attempt:
        raise Invalid(f"{where} não pertence a este cenário e tentativa")
    if data.get("sha") != head:
        raise Invalid(f"{where} foi gravado em outro SHA")
    command, exit_code, timed_out = data.get("command"), data.get("exit_code"), data.get("timed_out")
    if not (isinstance(command, list) and command and all(isinstance(c, str) for c in command)):
        raise Invalid(f"{where} sem comando")
    if not (isinstance(timed_out, bool) and (exit_code is None or type(exit_code) is int)):
        raise Invalid(f"{where} com saída ilegível")
    for stream in ("stdout", "stderr"):
        _check_files(root, [data.get(stream)])
    _check_files(root, data.get("artifacts", []))
    return EvidenceRecord(
        path=f"{base}/{rel}",
        sha256=_sha256(path),
        sha=head,
        command=tuple(command),
        started_at=_moment(data.get("started_at")),
        ended_at=_moment(data.get("ended_at")),
        exit_code=exit_code,
        timed_out=timed_out,
    )


def _attempts_on_disk(root: Path, scenario_id: str) -> list[int]:
    folder = root / scenario_id
    if not folder.is_dir():
        return []
    found = (_ATTEMPT_FILE.fullmatch(p.name) for p in folder.iterdir())
    return sorted(int(m[1]) for m in found if m)


def _check_attempts(root: Path, scenario: Scenario, listed: list[str]) -> None:
    on_disk = _attempts_on_disk(root, scenario.id)
    if on_disk != list(range(1, len(on_disk) + 1)):
        raise Invalid(f"{scenario.id}: numeração de tentativas com falha")
    expected = sorted(f"{scenario.id}/attempt-{n}.json" for n in on_disk)
    if sorted(listed) != expected:
        missing = sorted(set(expected) - set(listed))
        raise Invalid(f"{scenario.id}: tentativa omitida do relatório {missing[:3]}")


def _status(value: object) -> ScenarioStatus:
    try:
        return ScenarioStatus(str(value))
    except ValueError as exc:
        raise Invalid("status de cenário desconhecido") from exc


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f"{what} vazio")
    return value


def _listed(scenario: Scenario, entry: dict[str, Any]) -> list[str]:
    listed = entry.get("records") or []
    if not (isinstance(listed, list) and all(isinstance(r, str) and _RECORD_PATH.fullmatch(r) for r in listed)):
        raise Invalid(f"{scenario.id}: lista de registros ilegível")
    if len(set(listed)) != len(listed) or any(not r.startswith(f"{scenario.id}/") for r in listed):
        raise Invalid(f"{scenario.id}: registros repetidos ou de outro cenário")
    return list(listed)


def _check_scenario(
    ctx: VerificationContext, root: Path, base: str, scenario: Scenario, entry: dict[str, Any], redactor: Redactor
) -> CriterionEvidence:
    status = _status(entry.get("status"))
    if entry.get("expected") != scenario.expected:
        raise Invalid(f"{scenario.id}: expected difere do cenário aprovado")
    listed = _listed(scenario, entry)
    _check_attempts(root, scenario, listed)
    reason = entry.get("reason")
    if status in (ScenarioStatus.BLOCKED, ScenarioStatus.NOT_RUN):
        reason = _text(reason, f"{scenario.id}: motivo")
    if status in (ScenarioStatus.PASSED, ScenarioStatus.FAILED) and not listed:
        raise Invalid(f"{scenario.id}: {status.value} sem registro")
    if status is ScenarioStatus.NOT_RUN and listed:
        raise Invalid(f"{scenario.id}: not_run com registro")
    records = tuple(_load_record(root, r, base, scenario, ctx.shas.head) for r in sorted(listed))
    if status is ScenarioStatus.PASSED and any(r.timed_out or r.exit_code != scenario.expect_exit for r in records):
        raise Invalid(f"{scenario.id}: passed, mas um registro tem outra saída ou estourou o tempo")
    return CriterionEvidence(
        criterion=scenario.criterion,
        scenario_id=scenario.id,
        producer=AgentRole.TESTER,
        status=status,
        expected=scenario.expected,
        observed=redactor.redact(_text(entry.get("observed"), f"{scenario.id}: observed")),
        reason=redactor.redact(reason) if isinstance(reason, str) and reason.strip() else None,
        records=records,
    )


def _results(report: dict[str, Any], known: set[str]) -> dict[str, dict[str, Any]]:
    results = report.get("results")
    if not isinstance(results, list):
        raise Invalid("results do relatório ilegível")
    by_id: dict[str, dict[str, Any]] = {}
    for entry in results:
        if not isinstance(entry, dict) or set(entry) - _RESULT_KEYS or not isinstance(entry.get("id"), str):
            raise Invalid("resultado do relatório com campo desconhecido ou sem id")
        if entry["id"] not in known:
            raise Invalid("o relatório traz cenário que não foi aprovado")
        if entry["id"] in by_id:
            raise Invalid(f"{entry['id']}: aparece mais de uma vez no relatório")
        by_id[entry["id"]] = entry
    return by_id


def _gaps(report: dict[str, Any], redactor: Redactor) -> tuple[str, ...]:
    gaps = report.get("contract_gaps") or []
    if not isinstance(gaps, list):
        raise Invalid("contract_gaps ilegível")
    return tuple(redactor.redact(g if isinstance(g, str) else json.dumps(g, ensure_ascii=False))[:300] for g in gaps)


def check_report(ctx: VerificationContext, root: Path, base: str, redactor: Redactor) -> Checked:
    """`root` é a cópia de `.factory-out/`; `base` é o caminho dela relativo à pasta de evidência do run."""
    report = _json_file(root / "report.json")
    if set(report) - _REPORT_KEYS:
        raise Invalid("relatório com campo desconhecido")
    if report.get("sha") != ctx.shas.head:
        raise Invalid("o relatório é de outro SHA")
    if report.get("scenarios_sha256") != ctx.scenarios_sha256:
        raise Invalid("o relatório usa outros cenários")
    acceptance = [s for s in ctx.scenarios if s.kind is ScenarioKind.ACCEPTANCE]
    if not acceptance:
        raise Invalid("não há cenário de aceite aprovado")
    by_id = _results(report, {s.id for s in ctx.scenarios})
    if missing := [s.id for s in acceptance if s.id not in by_id]:
        raise Invalid(f"cenário ausente do relatório: {', '.join(missing[:5])}")
    criteria = tuple(_check_scenario(ctx, root, base, s, by_id[s.id], redactor) for s in acceptance)
    _check_dependencies(acceptance, criteria)
    return Checked(criteria=criteria, gaps=_gaps(report, redactor))


def _check_dependencies(scenarios: list[Scenario], criteria: tuple[CriterionEvidence, ...]) -> None:
    status = {c.scenario_id: c.status for c in criteria}
    for s in scenarios:
        if status[s.id] is ScenarioStatus.PASSED and any(
            status.get(d) is not ScenarioStatus.PASSED for d in s.depends_on
        ):
            raise Invalid(f"{s.id}: passed, mas depende de cenário que não passou")
