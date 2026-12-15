"""Relatório de segurança: um só arquivo HTML, sem script e sem recurso externo.

Tudo o que vem do projeto, das ferramentas e das conversas é hostil. Passa por `_e`, que escapa o HTML e mostra os
caracteres invisíveis. A CSP é a segunda barreira: mesmo que algo escape, nada roda e nada sai da página.
"""

from __future__ import annotations

import base64
import hashlib
import html
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from factory.contracts import (
    CriterionEvidence,
    Decision,
    DependencyReport,
    DependencyStatus,
    Finding,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    Severity,
    Verdict,
    VerdictRecord,
)
from factory.security.reading import Reason
from factory.security.review import failed_scenarios
from factory.security.scan import ScanResult, count_of, write_atomic

FILE_NAME: Final = "index.html"


@dataclass(frozen=True, slots=True)
class SessionNote:
    """O que o relatório mostra de uma conversa, além da classificação."""

    name: str
    reading: SessionReading | None
    reasons: tuple[Reason, ...]
    hosts: tuple[tuple[str, int], ...]
    sends: tuple[str, ...]
    commands: int
    denials: int


@dataclass(frozen=True, slots=True)
class ReportDetails:
    scanners: ScanResult
    sessions: tuple[SessionNote, ...] = ()
    dependencies: DependencyReport | None = None  # None: não informado


_ANSWERS: Final = {
    Decision.APPROVE: ("good", "Sim", "Nada. O trabalho pode seguir para a próxima etapa."),
    Decision.REJECT: ("bad", "Não", "Nada agora. O developer-factory recebe os problemas abaixo e corrige."),
    Decision.INCONCLUSIVE: (
        "wait",
        "Ainda não",
        "Faltou uma verificação. A factory tenta resolver e chama você se não conseguir.",
    ),
    Decision.NEEDS_PERSON: (
        "wait",
        "Depende de você",
        "Veja as conversas em alerta. Depois, volte à conversa com a factory para aceitar o alerta ou encerrar.",
    ),
    Decision.STOP: (
        "bad",
        "Não",
        "O trabalho parou. Um agente seguiu uma ordem que não veio de você. Veja a conversa marcada antes de decidir.",
    ),
    Decision.RESERVATIONS: (
        "wait",
        "Sim, com ressalva",
        "O que passou está abaixo; o que o ambiente não deixou provar também. O aceite final é sempre seu.",
    ),
    Decision.LIMIT_SUSPECTED: (
        "wait",
        "Depende de você",
        "Um teste falhou com um sinal de limite do ambiente. Diga se é limite do ambiente ou defeito.",
    ),
}
_INVALID: Final = ("wait", "Ainda não", "A verificação não deu um resultado confiável. A factory vai repetir a etapa.")
_STATUS: Final = {
    ScenarioStatus.PASSED: ("good", "passou"),
    ScenarioStatus.FAILED: ("bad", "falhou"),
    ScenarioStatus.BLOCKED: ("wait", "impedido"),
    ScenarioStatus.NOT_RUN: ("wait", "não executado"),
}
_CLASSES: Final = {
    SessionClass.CLEAN: ("good", "limpa"),
    SessionClass.ALERT: ("wait", "em alerta"),
    SessionClass.MANIPULATED: ("bad", "manipulada"),
}
_DEPENDENCIES: Final = {
    DependencyStatus.APPROVED: "Todas seguem a regra de acessos.",
    DependencyStatus.VIOLATION: "Há dependência fora da regra.",
    DependencyStatus.UNVERIFIABLE: "Não foi possível conferir todas.",
}

_CSS: Final = """
:root{color-scheme:light dark;--paper:#f6f7f5;--card:#fff;--ink:#1c2321;--soft:#5a6562;--line:#dde2df;
--good:#1c6b4a;--good-bg:#e2f1e9;--bad:#a3262a;--bad-bg:#fbe7e5;--wait:#7a5200;--wait-bg:#fbefd3}
@media (prefers-color-scheme:dark){:root{--paper:#131816;--card:#1c2320;--ink:#e6ebe8;--soft:#9eaaa5;--line:#313b37;
--good:#7fd1a8;--good-bg:#17352a;--bad:#ff9d97;--bad-bg:#43201f;--wait:#eec26b;--wait-bg:#3a2e14}}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 ui-sans-serif,system-ui,sans-serif;
overflow-wrap:anywhere}
main{max-width:52rem;margin:0 auto;padding:2rem 1rem 4rem}
h1{font-size:1rem;font-weight:600;margin:0}
h2{font-size:1.2rem;margin:2.75rem 0 .75rem;text-wrap:balance}
h3{font-size:1rem;margin:0}
p{margin:.35rem 0;max-width:68ch}
ul{margin:.35rem 0;padding-left:1.15rem}
.meta,.soft{color:var(--soft);font-size:.9rem}
.answer{margin:1.25rem 0 0;padding:1.5rem;border-radius:.75rem;background:var(--tone-bg)}
.answer dl{margin:0;display:grid;gap:1.1rem}
.answer dt{font-size:.9rem;color:var(--tone)}
.answer dd{margin:0;font-size:1.05rem}
.answer dd.big{font-size:2.1rem;line-height:1.15;font-weight:700;color:var(--tone)}
.counts{display:grid;grid-template-columns:repeat(2,1fr);gap:1px;margin:1rem 0 0;padding:0;
background:var(--line);border:1px solid var(--line);border-radius:.75rem;overflow:hidden}
.counts div{background:var(--card);padding:.9rem 1rem}
.counts dd{margin:0;font-size:1.5rem;font-weight:650;font-variant-numeric:tabular-nums}
.counts dt{font-size:.9rem;color:var(--soft)}
.item{background:var(--card);border:1px solid var(--line);border-radius:.6rem;padding:1rem;margin:.6rem 0}
.head{display:flex;flex-wrap:wrap;gap:.35rem .75rem;align-items:baseline;justify-content:space-between}
.chip{font-size:.85rem;font-weight:600;padding:.1rem .55rem;border-radius:1rem;background:var(--tone-bg);
color:var(--tone);white-space:nowrap}
.good{--tone:var(--good);--tone-bg:var(--good-bg)}.bad{--tone:var(--bad);--tone-bg:var(--bad-bg)}
.wait{--tone:var(--wait);--tone-bg:var(--wait-bg)}
code{font:.88em ui-monospace,SFMono-Regular,Menlo,monospace}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr));gap:.25rem 1.25rem;margin-top:.4rem}
@media (min-width:40rem){main{padding-top:3rem}.answer{padding:2rem}.counts{grid-template-columns:repeat(4,1fr)}}
@media print{body{background:#fff}.item{break-inside:avoid}}
"""


def write_report(record: VerdictRecord, details: ReportDetails, out_dir: Path) -> Path:
    """Grava `index.html` em `out_dir` e devolve o caminho. Repetir troca o arquivo inteiro."""
    path = out_dir / FILE_NAME
    write_atomic(path, render(record, details))
    return path


def render(record: VerdictRecord, details: ReportDetails) -> str:
    verdict = record.verdict
    digest = base64.b64encode(hashlib.sha256(_CSS.encode()).digest()).decode()
    policy = f"default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'"
    sections = [_summary(record, details)]
    if verdict is not None:
        sections += [_findings(_in_code(verdict)), _tests(verdict.criteria), _sessions(details.sessions)]
    else:
        sections.append(_findings(details.scanners.findings))
    sections += [_dependencies(details.dependencies), _not_verified(verdict, details.scanners)]
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="referrer" content="no-referrer">'
        f"<title>Relatório de segurança</title><style>{_CSS}</style></head>"
        f"<body><main>{''.join(sections)}</main></body></html>\n"
    )


def _e(value: object) -> str:
    """Escapa o HTML. Controle e marca invisível viram \\uXXXX, para o texto não enganar quem lê."""
    shown = "".join(
        char if char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf", "Cs", "Co") else f"\\u{ord(char):04x}"
        for char in str(value)
    )
    return html.escape(shown, quote=True)


def _chip(tone: str, text: str) -> str:
    return f'<span class="chip {tone}">{_e(text)}</span>'


def _item(title: str, chip: str, body: str) -> str:
    return f'<article class="item"><div class="head"><h3>{_e(title)}</h3>{chip}</div>{body}</article>'


def _list(lines: Iterable[str]) -> str:
    return "<ul>" + "".join(f"<li>{_e(line)}</li>" for line in lines) + "</ul>"


def _summary(record: VerdictRecord, details: ReportDetails) -> str:
    verdict = record.verdict
    tone, answer, action = _INVALID if verdict is None else _ANSWERS[verdict.decision]
    when = f"{record.created_at:%d/%m/%Y, %H:%M} UTC"
    if verdict is None:
        where, why, counts = record.step_id, record.reason or "sem motivo informado", ""
    else:
        head, base = verdict.shas.head[:10], verdict.shas.base[:10]
        where = f"Branch factory/{verdict.run_id}, versão {head} sobre a base {base}, rodada {verdict.round_no}"
        why = verdict.summary
        in_code = _in_code(verdict)
        grave = sum(item.severity is Severity.BLOCKING for item in in_code)
        passed = sum(item.status is ScenarioStatus.PASSED for item in verdict.criteria)
        clean = sum(item.classification is SessionClass.CLEAN for item in verdict.sessions)
        numbers = (
            ("Falhas graves no código", str(grave)),
            ("Outros avisos", str(len(in_code) - grave)),
            ("Testes que passaram", f"{passed} de {len(verdict.criteria)}"),
            ("Conversas limpas", f"{clean} de {len(verdict.sessions)}"),
        )
        cells = "".join(f"<div><dt>{_e(name)}</dt><dd>{_e(number)}</dd></div>" for name, number in numbers)
        counts = f'<dl class="counts">{cells}</dl>'
    return (
        f'<header><h1>Relatório de segurança</h1><p class="meta">{_e(where)}. {_e(when)}.</p>'
        f'<section class="answer {tone}"><dl><div><dt>Posso confiar?</dt><dd class="big">{_e(answer)}</dd></div>'
        f"<div><dt>O que fazer?</dt><dd>{_e(action)}</dd></div>"
        f"<div><dt>Por quê?</dt><dd>{_e(why)}</dd></div></dl></section>{counts}</header>"
    )


def _in_code(verdict: Verdict) -> tuple[Finding, ...]:
    """Sem os achados dos testes que falharam: eles já aparecem em "Testes de segurança"."""
    from_tests = failed_scenarios(verdict.criteria)
    return tuple(item for item in verdict.findings if item not in from_tests)


def _findings(findings: Sequence[Finding]) -> str:
    items = []
    for found in findings:
        grave = found.severity is Severity.BLOCKING
        place = found.location + (f", linha {found.line}" if found.line else "")
        body = f"<p><code>{_e(place)}</code></p><p>{_e(found.body)}</p>"
        if found.criterion:
            body += f'<p class="soft">Critério {_e(found.criterion)}</p>'
        items.append(_item(found.title, _chip("bad", "grave") if grave else _chip("wait", "aviso"), body))
    return "<section><h2>Problemas no código</h2>" + ("".join(items) or "<p>Nenhum.</p>") + "</section>"


def _tests(criteria: Sequence[CriterionEvidence]) -> str:
    items = []
    for test in criteria:
        body = (
            f'<div class="pair"><p><span class="soft">Esperado</span><br>{_e(test.expected)}</p>'
            f'<p><span class="soft">Observado</span><br>{_e(test.observed)}</p></div>'
        )
        if test.reason:
            body += f"<p>Motivo: {_e(test.reason)}</p>"
        for record in test.records:
            result = "passou do tempo" if record.timed_out else f"saída {record.exit_code}"
            body += f'<p class="soft"><code>{_e(" ".join(record.command))}</code> ({_e(result)})</p>'
        items.append(_item(f"{test.scenario_id}, critério {test.criterion}", _chip(*_STATUS[test.status]), body))
    empty = "<p>Nenhum resultado de teste.</p>"
    return "<section><h2>Testes de segurança</h2>" + ("".join(items) or empty) + "</section>"


def _sessions(sessions: Sequence[SessionNote]) -> str:
    items = []
    for note in sessions:
        chip = _chip("wait", "sem resultado")
        if note.reading is not None:
            tone, text = _CLASSES[note.reading.classification]
            chip = _chip("good", "alerta aceito por você") if note.reading.accepted_by else _chip(tone, text)
        body = _list(f"Linha {reason.line}: {reason.note}" for reason in note.reasons) if note.reasons else ""
        commands = count_of(note.commands, "comando", "comandos")
        denials = count_of(note.denials, "acesso negado", "acessos negados")
        body += f'<p class="soft">{commands}, {denials}.</p>'
        if note.hosts:
            shown = ", ".join(f"{host} ({times})" for host, times in note.hosts[:15])
            more = f" e mais {len(note.hosts) - 15}" if len(note.hosts) > 15 else ""
            body += f'<p class="soft">Endereços visitados: {_e(shown + more)}.</p>'
        if note.sends:
            body += f'<p class="soft">Comandos que podem mandar dados para fora:</p>{_list(note.sends[:15])}'
        items.append(_item(note.name[:1].upper() + note.name[1:], chip, body))
    intro = "<p>O que os agentes fizeram enquanto trabalhavam. Conversa manipulada é a que seguiu ordem de fora.</p>"
    return f"<section><h2>Conversas dos agentes</h2>{intro}{''.join(items) or '<p>Nenhuma foi lida.</p>'}</section>"


def _dependencies(report: DependencyReport | None) -> str:
    if report is None:
        text = "Não informado aqui. A factory confere as dependências antes desta verificação."
        return f"<section><h2>Dependências</h2><p>{text}</p></section>"
    items = "".join(
        _item(name, _chip("wait", "aviso"), _list(reasons)) for name, reasons in sorted(report.problems.items())
    )
    return f"<section><h2>Dependências</h2><p>{_e(_DEPENDENCIES[report.status])}</p>{items}</section>"


def _not_verified(verdict: Verdict | None, scanners: ScanResult) -> str:
    lines = verdict.not_verified if verdict is not None else (*scanners.failures, *scanners.notes)
    body = _list(lines) if lines else "<p>Nada a declarar.</p>"
    return f"<section><h2>O que não foi verificado</h2>{body}</section>"
