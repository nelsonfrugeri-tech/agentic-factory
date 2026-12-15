"""Confere `.factory-out/` do tester-factory e monta a evidência por critério.

O código copia a pasta, recalcula todos os hashes na cópia e só confia no que a cópia prova. Cada registro também
precisa casar com uma chamada do gravador na conversa gravada pelo harness (B-19, `documents/outcome.py`): sem isso, um
registro forjado com hashes coerentes passaria. O status sai do registro, pelo código; o rótulo do agente só vale
quando não há registro (`blocked` ou `not_run`, com motivo).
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
from factory.documents.commands import LIMIT_TEXT
from factory.documents.outcome import Attempt, Classified, Outcome, RecorderCall, classify, proof_problem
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
    outcomes: tuple[Outcome, ...] = ()
    suspected: tuple[str, ...] = ()  # "id: linha da saída" de cada possível limite, para a pessoa ler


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


def _load_record(
    root: Path, rel: str, base: str, scenario: Scenario, head: str, work_dir: Path
) -> tuple[EvidenceRecord, str]:
    """O registro e o trecho de saída que o gravador guardou, que só serve para achar o sinal de ambiente."""
    path = _inside(root, rel)
    data = _json_file(path)
    where = f"registro {rel}"
    attempt = int(rel.rsplit("-", 1)[1].removesuffix(".json"))
    if data.get("schema") != 1 or data.get("scenario_id") != scenario.id or data.get("attempt") != attempt:
        raise Invalid(f"{where} não pertence a este cenário e tentativa")
    if data.get("sha") != head:
        raise Invalid(f"{where} foi gravado em outro SHA")
    if not isinstance(data.get("cwd"), str) or Path(data["cwd"]).resolve() != work_dir.resolve():
        raise Invalid(f"{where} rodou fora da pasta de trabalho")
    command, exit_code, timed_out = data.get("command"), data.get("exit_code"), data.get("timed_out")
    spawn = data.get("spawn_error")
    if not (isinstance(command, list) and command and all(isinstance(c, str) for c in command)):
        raise Invalid(f"{where} sem comando")
    if not (isinstance(timed_out, bool) and (exit_code is None or type(exit_code) is int)):
        raise Invalid(f"{where} com saída ilegível")
    if spawn is not None and not isinstance(spawn, str):
        raise Invalid(f"{where} com erro de abertura ilegível")
    output = []
    for stream in ("stdout", "stderr"):
        info = data.get(stream)
        _check_files(root, [info])
        if not isinstance(info, dict):  # _check_files já recusa; aqui só para o tipo
            raise Invalid(f"registro sem {stream}")
        output.append(_inside(root, info["path"]).read_text(encoding="utf-8", errors="replace")[-20_000:])
    _check_files(root, data.get("artifacts", []))
    record = EvidenceRecord(
        path=f"{base}/{rel}",
        sha256=_sha256(path),
        sha=head,
        command=tuple(command),
        started_at=_moment(data.get("started_at")),
        ended_at=_moment(data.get("ended_at")),
        exit_code=exit_code,
        timed_out=timed_out,
        spawn_error=spawn,
    )
    return record, "\n".join(output)


def load_attempts(
    ctx: VerificationContext, root: Path, base: str, scenario: Scenario, listed: list[str], calls: list[RecorderCall]
) -> tuple[Attempt, ...]:
    """Os registros do cenário, cada um provado pela conversa gravada. Sem prova: Invalid."""
    loaded = [_load_record(root, rel, base, scenario, ctx.shas.head, ctx.work_dir) for rel in sorted(listed)]
    records = [record for record, _ in loaded]
    confirmed = scenario.command or None  # sem comando confirmado, só não se compara o comando
    problem = proof_problem(scenario.id, confirmed, records, calls, ctx.work_dir / OUT_DIR)
    if problem is not None:
        raise Invalid(problem)
    return tuple(Attempt(record, output) for record, output in loaded)


def judge(ctx: VerificationContext, scenario: Scenario, attempts: tuple[Attempt, ...]) -> Classified:
    active = {kind: LIMIT_TEXT[kind] for kind in ctx.limits}
    accepted = f"{scenario.id}@{ctx.shas.head}" in ctx.accepted_limits
    return classify(scenario, attempts, active, accepted)


def attempt_files(root: Path, scenario_id: str) -> list[str]:
    return [f"{scenario_id}/attempt-{n}.json" for n in _attempts_on_disk(root, scenario_id)]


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
    ctx: VerificationContext,
    root: Path,
    base: str,
    scenario: Scenario,
    entry: dict[str, Any],
    redactor: Redactor,
    calls: list[RecorderCall],
) -> tuple[CriterionEvidence, Classified]:
    said = _status(entry.get("status"))
    if entry.get("expected") != scenario.expected:
        raise Invalid(f"{scenario.id}: expected difere do cenário aprovado")
    listed = _listed(scenario, entry)
    _check_attempts(root, scenario, listed)
    reason = entry.get("reason")
    if said in (ScenarioStatus.PASSED, ScenarioStatus.FAILED) and not listed:
        raise Invalid(f"{scenario.id}: {said.value} sem registro")
    if said is ScenarioStatus.NOT_RUN and listed:
        raise Invalid(f"{scenario.id}: not_run com registro")
    attempts = load_attempts(ctx, root, base, scenario, listed, calls)
    found = judge(ctx, scenario, attempts)
    status, limit = found.status, found.limit
    if found.outcome is Outcome.NOT_RUN:  # sem registro: vale o que o agente disse, com motivo
        status = said
        reason = _text(reason, f"{scenario.id}: motivo")
    elif found.outcome is Outcome.SUSPECTED:
        reason = f"possível limite do ambiente; a pessoa decide: {found.signal}"
    elif found.outcome is Outcome.KNOWN_LIMIT and limit is not None:
        reason = limit.detail
    observed = _text(entry.get("observed"), f"{scenario.id}: observed")
    clean = redactor.redact(reason) if isinstance(reason, str) and reason.strip() else None
    evidence = CriterionEvidence(
        criterion=scenario.criterion,
        scenario_id=scenario.id,
        producer=AgentRole.TESTER,
        status=status,
        expected=scenario.expected,
        observed=redactor.redact(observed),
        reason=clean,
        records=tuple(item.record for item in attempts),
        limit=limit,
    )
    return evidence, found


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


def check_report(
    ctx: VerificationContext, root: Path, base: str, redactor: Redactor, calls: list[RecorderCall] | None = None
) -> Checked:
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
    pairs = [_check_scenario(ctx, root, base, s, by_id[s.id], redactor, calls or []) for s in acceptance]
    criteria, outcomes = _check_dependencies(acceptance, pairs)
    suspected = tuple(
        f"{c.scenario_id}: {found.signal}" for c, found in pairs if found.outcome is Outcome.SUSPECTED and found.signal
    )
    return Checked(criteria=criteria, gaps=_gaps(report, redactor), outcomes=outcomes, suspected=suspected)


def _check_dependencies(
    scenarios: list[Scenario], pairs: list[tuple[CriterionEvidence, Classified]]
) -> tuple[tuple[CriterionEvidence, ...], tuple[Outcome, ...]]:
    """Cenário que passou, mas depende de outro que não passou, não prova nada: fica `blocked`, sem conclusão."""
    status = {c.scenario_id: c.status for c, _ in pairs}
    criteria, outcomes = [], []
    for s, (c, found) in zip(scenarios, pairs, strict=True):
        late = [d for d in s.depends_on if status.get(d) is not ScenarioStatus.PASSED]
        if c.status is ScenarioStatus.PASSED and late:
            c = CriterionEvidence(
                c.criterion, c.scenario_id, c.producer, ScenarioStatus.BLOCKED, c.expected, c.observed,
                f"depende de {', '.join(late)}, que não passou", c.records, None,
            )  # fmt: skip
            criteria.append(c)
            outcomes.append(Outcome.NOT_RUN)
            continue
        criteria.append(c)
        outcomes.append(found.outcome)
    return tuple(criteria), tuple(outcomes)
