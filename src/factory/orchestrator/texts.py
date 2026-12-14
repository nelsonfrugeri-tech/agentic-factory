"""Textos que saem da factory: corpo do PR, comentário de veredito, pedidos ao developer-factory. Funções puras.

O que veio de um agente passa por `clean` antes de ir ao GitHub: sem HTML, menção, link ou marcador falso.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from factory.contracts import (
    Decision,
    ExternalCheck,
    FactoryConfig,
    Run,
    ScenarioStatus,
    Severity,
    ShaPair,
    StepName,
    TeamBuild,
    Verdict,
    VerdictRecord,
)

MAX_TEXT: Final = 60_000
MAX_CHECK_NAME: Final = 80
_ZERO_WIDTH: Final = "\u200b"
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_TITLES: Final = {StepName.REVIEW: "Revisão da factory", StepName.TEST: "Teste de aceite da factory"}
_LABELS: Final = {Decision.APPROVE: "APROVADO", Decision.REJECT: "REPROVADO", Decision.INCONCLUSIVE: "INCONCLUSIVO"}


def clean(text: object, limit: int = 1500) -> str:
    out = " ".join(_CONTROL.sub("", str(text)).split())[:limit]
    out = out.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    out = out.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("`", "'")
    out = out.replace("@", "@" + _ZERO_WIDTH).replace("|", "\\|").replace("://", ":" + _ZERO_WIDTH + "//")
    out = re.sub(r"(?i)\bwww\.", "www" + _ZERO_WIDTH + ".", out)
    return re.sub(r"#(?=[0-9])", "#" + _ZERO_WIDTH, out)


def marker(verdict: Verdict) -> str:
    return f"<!-- factory-verdict kind={verdict.kind.value} pr={verdict.pr} sha={verdict.shas.head} -->"


def verdict_comment(verdict: Verdict) -> str:
    label = _LABELS.get(verdict.decision, verdict.decision.value)
    lines = [
        marker(verdict),
        f"## {_TITLES[verdict.kind]}: {label}",
        "",
        f"Commit: `{verdict.shas.head}`",
        "",
        f"**Resumo:** {clean(verdict.summary)}",
    ]
    if verdict.criteria:
        lines += ["", "| Critério | Cenário | Resultado |", "|---|---|---|"]
        lines += [f"| {clean(c.criterion)} | {clean(c.scenario_id or '-')} | {c.status} |" for c in verdict.criteria]
    if verdict.findings:
        lines += ["", "**Achados:**"]
        for f in verdict.findings:
            weight = "bloqueante" if f.severity is Severity.BLOCKING else "não bloqueante"
            place = clean(f.location if f.line is None else f"{f.location}:{f.line}")
            lines.append(
                f"- **{weight}** {place} ({clean(f.criterion or 'sem critério')}): {clean(f.title)}. {clean(f.body)}"
            )
    if verdict.not_verified:
        lines += ["", "**Não verificado:**", *(f"- {clean(item, 300)}" for item in verdict.not_verified)]
    lines += ["", "_Cópia do registro local da factory. O comentário não decide nada._"]
    return _cut("\n".join(lines))


def pr_title(run: Run) -> str:
    number, _, name = run.feature.partition("-")
    return f"{name.replace('-', ' ').capitalize()} ({number})"


def pr_draft(run: Run) -> str:
    return f"A factory está preparando a descrição da feature `{run.feature}`."


def pr_body(run: Run, shas: ShaPair, finish: Mapping[str, Any]) -> str:
    """A prova que o developer-factory deu para cada critério. Quem avalia são os outros agentes, não este texto."""
    lines = [
        f"Feature `{run.feature}`, feita pela agentic-factory. Spec e plano: `specs/{run.feature}/`.",
        "",
        f"Commit: `{shas.head}`. Base: `{shas.base}`.",
        "",
        "## O que mudou",
        "",
        clean(finish.get("summary") or "não informado", 4000),
        "",
        "## Evidência do developer-factory por critério",
        "",
    ]
    evidence = finish.get("evidence") or []
    if evidence:
        lines += ["| Critério | Resultado | Esperado | Observado | Comando |", "|---|---|---|---|---|"]
    for item in evidence:
        commands = [" ".join(record["command"]) for record in item["records"]]
        seen = clean(item["observed"], 300) + (f" ({clean(item['reason'], 300)})" if item["reason"] else "")
        cells = [clean(item["criterion"]), item["status"], clean(item["expected"], 300), seen]
        lines.append("| " + " | ".join([*cells, clean("; ".join(commands) or "não informado", 300)]) + " |")
    if not evidence:
        lines.append("O developer-factory não informou evidência por critério.")
    return _cut("\n".join(lines))


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n\n_(texto cortado)_"


# --------------------------------------------------------------------------- pedidos ao developer-factory


def developer_task(run: Run, team: TeamBuild, config: FactoryConfig, plan_dir: object) -> str:
    tasks = [
        f"- {task.id}: peça a opinião de {', '.join(task.agents)} com o modelo {task.choice.model}. {task.why}"
        for task in team.tasks
    ]
    commands = [f"- {text}" for text in (config.install, config.test, *config.checks) if text]
    return "\n".join(
        [
            "# Your task",
            "",
            f"Build feature {run.feature}. The approved plan is in {plan_dir}: spec.md, plan.md, tasks.md, "
            "team-build.md and scenarios.json. Your working directory is your own work tree, on the right branch.",
            "",
            "Specialists for each task of the plan:",
            *tasks,
            "",
            "Project commands, from the root:",
            *commands,
            "",
            f"Protected paths, which stop the run for the person: {', '.join(config.protected_paths)}.",
            "",
            "Commit your work, never push, and end with the finish_step tool.",
        ]
    )


def rejection(records: Iterable[VerdictRecord]) -> str:
    lines = ["A verificação do PR pediu correção. Trate cada achado bloqueante e prove a correção com teste.", ""]
    for record in records:
        verdict = record.verdict
        if verdict is None or verdict.decision is Decision.APPROVE:
            continue
        lines.append(f"## {verdict.kind}: {verdict.summary}")
        for f in verdict.findings:
            place = f.location if f.line is None else f"{f.location}:{f.line}"
            lines.append(f"- [{f.severity}] {f.criterion or 'sem critério'}, {place}: {f.title}. {f.body}")
        told = {f.location for f in verdict.findings}
        for c in verdict.criteria:  # sem repetir o teste que já virou achado
            if c.status is ScenarioStatus.FAILED and c.scenario_id not in told:
                name = c.scenario_id or "sem cenário"
                lines.append(f"- [blocking] {c.criterion}, {name}: esperado {c.expected}; observado {c.observed}")
        lines.append("")
    return "\n".join(lines)


def external_checks(checks: Sequence[ExternalCheck], limit: int = 3) -> str:
    lines = [
        f"- {clean(check.name, MAX_CHECK_NAME)}\n  link: {check.url or 'não informado'}" for check in checks[:limit]
    ]
    return "\n".join([*lines, f"- e mais {len(checks) - limit}"] if len(checks) > limit else lines)


def with_comment(text: str, comment: str) -> str:
    return f"{text}\n\nA pessoa escreveu: {comment}" if comment else text


def excerpt(paths: Sequence[str], limit: int = 20) -> str:
    more = f" e mais {len(paths) - limit}" if len(paths) > limit else ""
    return ", ".join(paths[:limit]) + more
