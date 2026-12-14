"""Textos da factory para o developer-factory e para a pessoa. Funções puras."""

from __future__ import annotations

import shlex
from collections.abc import Iterable, Sequence
from typing import Final

from factory.contracts import (
    PROTECTED_PATHS,
    Delivery,
    FactoryConfig,
    Run,
    Scenario,
    ScenarioStatus,
    TeamBuild,
    Verdict,
    VerdictRecord,
)
from factory.orchestrator.decide import PASSES, ROLES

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
            f"Protected paths, which stop the run for the person: {', '.join(PROTECTED_PATHS)}.",
            "",
            "Commit your work, never push, and end with the finish_step tool.",
        ]
    )


def rejection(records: Iterable[VerdictRecord]) -> str:
    lines = ["A verificação pediu correção. Trate cada achado bloqueante e prove a correção com teste.", ""]
    for record in records:
        verdict = record.verdict
        if verdict is None or verdict.decision in PASSES:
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


def with_comment(text: str, comment: str) -> str:
    return f"{text}\n\nA pessoa escreveu: {comment}" if comment else text


def excerpt(paths: Sequence[str], limit: int = 20) -> str:
    more = f" e mais {len(paths) - limit}" if len(paths) > limit else ""
    return ", ".join(paths[:limit]) + more


# --------------------------------------------------------------------------- a entrega, para a pessoa

MAX_GAPS: Final = 15


def not_verified(verdicts: Iterable[Verdict], config: FactoryConfig) -> tuple[str, ...]:
    """O que cada verificador disse que ficou de fora, com o nome de quem disse."""
    found = list(verdicts)
    gaps = [f"{ROLES[verdict.kind]}: {text}" for verdict in found for text in verdict.not_verified]
    commands = [f"`{text}`" for text in (config.test, *config.checks) if text]
    if commands and not any(verdict.commands for verdict in found):
        names = ", ".join(commands)
        gaps.insert(0, f"{names}: o developer-factory é orientado a rodar, mas a factory não tem prova do resultado")
    return tuple(gaps)


def uat_question(delivery: Delivery, main: Scenario, was_auto: bool) -> str:
    """O que a pessoa lê antes de aceitar: onde está, como testar e o que ninguém verificou."""
    lines = [
        f"A branch `{delivery.branch}` está no seu repositório, no commit {delivery.shas.head[:12]}.",
        f"Para testar, abra a pasta {delivery.worktree} e rode `{shlex.join(main.command)}`. "
        f"O esperado: {main.expected}",
        "Aceitar encerra o run e deixa a branch para você juntar. Recusar devolve ao developer-factory, com o seu "
        "comentário.",
    ]
    if was_auto:
        lines.append("Você escolheu o aceite automático, mas há ressalvas. Por isso, a decisão é sua.")
    if delivery.not_verified:
        lines += ["Não foi verificado:", *(f"- {text[:300]}" for text in delivery.not_verified[:MAX_GAPS])]
        more = len(delivery.not_verified) - MAX_GAPS
        lines += [f"- e mais {more}"] if more > 0 else []
    return "\n".join(lines)
