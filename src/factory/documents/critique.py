"""A crítica da spec pelo advisor-factory, antes de a pessoa aprovar (B-13). Funções puras e o formato do resultado.

A conversa congela os arquivos da feature em `runs/<run>/critique/<chave>/files/` e grava `asked.json`. O executor
abre o advisor-factory sobre essa cópia e grava `result.json`. A crítica informa e não bloqueia: os achados aparecem
no form do plano, e a pessoa decide. Só a crítica da mesma cópia que vai ser aprovada vale.

A chave é o SHA-256 do mapa "arquivo -> SHA-256 do conteúdo", o mesmo `files_sha256` que o plano aprovado guarda.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

KEY_LENGTH: Final = 12
ASKED: Final = "asked.json"
RESULT: Final = "result.json"
FILES: Final = "files"
STEP_PREFIX: Final = "spec-"  # o item da etapa ADVISE da crítica: spec-<chave>
MAX_FINDINGS: Final = 20
SEVERITIES: Final = ("blocking", "important", "minor")
_TEXT: Final = 1000

CRITIQUE_SCHEMA: Final[Mapping[str, object]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "summary", "findings"],
    "properties": {
        "schema_version": {"type": "integer", "const": 1},
        "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
        "findings": {
            "type": "array",
            "maxItems": MAX_FINDINGS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "file", "problem", "suggestion"],
                "properties": {
                    "severity": {"type": "string", "enum": list(SEVERITIES)},
                    "file": {"type": "string", "minLength": 1, "maxLength": 200},
                    "problem": {"type": "string", "minLength": 1, "maxLength": _TEXT},
                    "suggestion": {"type": "string", "minLength": 1, "maxLength": _TEXT},
                },
            },
        },
    },
}

TASK: Final = """# Critique of a spec before the person approves it

You are not the author of this spec. The architect-factory wrote it with the person. Your job is to find what would make
the build fail or deliver the wrong thing, before anyone approves it. You inform; the person decides. You approve
nothing and you change nothing.

The files are in the folder `files/` next to this one: spec.md, plan.md, tasks.md, team-build.md, scenarios.json and
any other file of the feature. Read all of them.

Look for, in this order:
1. A requirement that contradicts another, or the goal at the top of this request.
2. An acceptance criterion that no scenario checks, or a scenario that checks something no criterion asks.
3. A project command in plan.md, section "Ambiente e verificação", that cannot prove the criteria.
4. An assumed risk of type security or data_loss whose "Como conferir" cannot be checked.
5. A task the plan needs and tasks.md does not have.

For each finding, cite the file and say what is wrong and what would fix it. A finding without evidence in the files is
a hypothesis: say so in the problem text. If you find nothing material, say so in the summary and return no finding.
Answer with exactly one JSON object in the format you were given, with no text around it.
"""


class Status(StrEnum):
    STARTED = "started"  # a cópia existe e o pedido foi feito; o executor ainda não abriu o advisor-factory
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"  # o advisor-factory não respondeu no formato, ou não pôde trabalhar: peça de novo


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str
    file: str
    problem: str
    suggestion: str


@dataclass(frozen=True, slots=True)
class Result:
    files_sha256: str
    status: Status
    summary: str
    findings: tuple[Finding, ...]
    error: str | None


def files_key(hashes: Mapping[str, str]) -> str:
    """A chave da cópia: o mesmo valor para o mesmo conteúdo, qualquer que seja a ordem dos arquivos."""
    return hashlib.sha256(json.dumps(dict(sorted(hashes.items())), separators=(",", ":")).encode()).hexdigest()


def folder_of(run_folder: Path, key: str) -> Path:
    return run_folder / "critique" / key[:KEY_LENGTH]


def from_output(files_sha256: str, output: Any) -> Result:
    """O que o advisor-factory respondeu. Fora do formato: FAILED, com o motivo."""
    if not isinstance(output, Mapping) or output.get("schema_version") != 1:
        return failed(files_sha256, "o advisor-factory não respondeu no formato da crítica")
    summary, items = output.get("summary"), output.get("findings")
    if not isinstance(summary, str) or not summary.strip() or not isinstance(items, list):
        return failed(files_sha256, "o advisor-factory não respondeu no formato da crítica")
    found = []
    for item in items[:MAX_FINDINGS]:
        if not isinstance(item, Mapping) or item.get("severity") not in SEVERITIES:
            return failed(files_sha256, "um achado da crítica está fora do formato")
        texts = [item.get(name) for name in ("file", "problem", "suggestion")]
        if not all(isinstance(text, str) and text.strip() for text in texts):
            return failed(files_sha256, "um achado da crítica está fora do formato")
        file, problem, suggestion = (str(text)[:_TEXT] for text in texts)
        found.append(Finding(str(item["severity"]), file, problem, suggestion))
    return Result(files_sha256, Status.DONE, summary[:2000], tuple(found), None)


def failed(files_sha256: str, error: str) -> Result:
    return Result(files_sha256, Status.FAILED, "", (), error)


def dump_result(result: Result) -> bytes:
    data = {
        "files_sha256": result.files_sha256,
        "status": result.status.value,
        "summary": result.summary,
        "findings": [
            {"severity": f.severity, "file": f.file, "problem": f.problem, "suggestion": f.suggestion}
            for f in result.findings
        ],
        "error": result.error,
    }
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


def load_result(path: Path) -> Result | None:
    """None: não há resultado, ou ele está ilegível. Nos dois casos, a crítica não vale."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        findings = tuple(Finding(**item) for item in data["findings"])
        return Result(str(data["files_sha256"]), Status(data["status"]), str(data["summary"]), findings, data["error"])
    except OSError, ValueError, KeyError, TypeError:
        return None


def request_no(folder: Path) -> int:
    """O número do pedido nesta pasta: 1 no primeiro, e mais 1 a cada pedido depois de uma crítica falha."""
    try:
        number = json.loads((folder / ASKED).read_text(encoding="utf-8")).get("request", 1)
    except OSError, ValueError, AttributeError:
        return 1
    return number if isinstance(number, int) and not isinstance(number, bool) and 0 < number < 1000 else 1


def asked_key(folder: Path) -> str | None:
    """A chave pedida nesta pasta, se o pedido está inteiro."""
    try:
        key = json.loads((folder / ASKED).read_text(encoding="utf-8"))["files_sha256"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return key if isinstance(key, str) and folder.name == key[:KEY_LENGTH] else None
