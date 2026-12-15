"""Textos da factory para o developer-factory e para a pessoa. Funções puras."""

from __future__ import annotations

import shlex
from collections.abc import Iterable, Sequence
from typing import Final

from factory.contracts import (
    PROTECTED_PATHS,
    Delivery,
    ProjectCommand,
    ProjectCommands,
    Run,
    Scenario,
    ScenarioStatus,
    TeamBuild,
    Verdict,
    VerdictRecord,
)
from factory.documents.scenarios import with_dependencies
from factory.orchestrator.decide import PASSES, ROLES

# --------------------------------------------------------------------------- pedidos ao developer-factory


def header(goal: str, commands: ProjectCommands) -> str:
    """O começo do pedido de todo agente que a factory abre: o objetivo confirmado e os comandos confirmados (B-06)."""
    lines = ["# Goal of this work, confirmed by the person", "", goal or "(not given)", ""]
    listed = command_lines(commands)
    if listed:
        lines += ["# Project commands confirmed by the person", "", *listed, ""]
        lines += ["These are the only project commands. Never invent another one or change them.", ""]
    else:
        lines += ["# Project commands", "", "The person confirmed no project command: tests are not verified.", ""]
    return "\n".join(lines)


def command_lines(commands: ProjectCommands) -> list[str]:
    named: list[tuple[str, ProjectCommand]] = [("install", commands.install)] if commands.install else []
    named += [("test", item) for item in commands.test] + [("check", item) for item in commands.checks]
    return [f"- {use}: `{shlex.join(item.argv)}`" for use, item in named]


def developer_task(run: Run, team: TeamBuild, commands: ProjectCommands, plan_dir: object) -> str:
    tasks = [
        f"- {task.id}: peça a opinião de {', '.join(task.agents)} com o modelo {task.choice.model}. {task.why}"
        for task in team.tasks
    ]
    return "\n".join(
        [
            "# Your task",
            "",
            f"Build feature {run.feature}. The approved plan is in {plan_dir}: spec.md, plan.md, tasks.md, "
            "team-build.md, scenarios.json and any other file of the feature. Your working directory is your own "
            "work tree, on the right branch.",
            "",
            "Specialists for each task of the plan:",
            *tasks,
            "",
            "Run the project commands of the goal above from the root, as written. Make them pass before you finish:",
            "the tester runs exactly the same commands at your commit.",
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


def not_verified(verdicts: Iterable[Verdict]) -> tuple[str, ...]:
    """O que cada verificador disse que ficou de fora, com o nome de quem disse. Sem repetir a mesma frase."""
    gaps = [f"{ROLES[verdict.kind]}: {text}" for verdict in verdicts for text in verdict.not_verified]
    return tuple(dict.fromkeys(gaps))


def uat_question(delivery: Delivery, main: Scenario, was_auto: bool, scenarios: Sequence[Scenario] = ()) -> str:
    """O que a pessoa lê antes de aceitar: onde está, como testar e o que ninguém verificou.

    `scenarios`: todos os do plano. O que o principal pede antes (o build, por exemplo) vem antes dele no texto.
    """
    before = [s for s in with_dependencies(scenarios, (main,)) if s.id != main.id]
    first = "".join(f"Antes, rode {_how(s)}. " for s in before)
    lines = [
        f"A branch `{delivery.branch}` está no seu repositório, no commit {delivery.shas.head[:12]}.",
        f"Para testar, abra a pasta {delivery.worktree}. {first}Depois, rode `{shlex.join(main.command)}`. "
        f"O esperado: {main.expected}"
        if before
        else f"Para testar, abra a pasta {delivery.worktree} e rode `{shlex.join(main.command)}`. "
        f"O esperado: {main.expected}",
        "Aceitar encerra o run e deixa a branch para você juntar. Recusar devolve ao developer-factory, com o seu "
        "comentário.",
    ]
    if was_auto:
        lines.append("Você escolheu o aceite automático, mas há ressalvas. Por isso, a decisão é sua.")
    if delivery.commands:
        lines.append("Comandos confirmados, rodados pelo tester-factory neste commit:")
        lines += [f"- {item.scenario_id}: {item.status.value}, {item.observed[:120]}" for item in delivery.commands]
    if delivery.risks:
        said = {"happened": "aconteceu", "not_happened": "não aconteceu", "not_verified": "não verificado"}
        lines.append("Riscos assumidos:")
        lines += [f"- {item.risk_id}: {said[item.outcome.value]}. {item.observed[:200]}" for item in delivery.risks]
    if delivery.not_verified:
        lines += ["Não foi verificado:", *(f"- {text[:300]}" for text in delivery.not_verified[:MAX_GAPS])]
        more = len(delivery.not_verified) - MAX_GAPS
        lines += [f"- e mais {more}"] if more > 0 else []
    return "\n".join(lines)


def _how(scenario: Scenario) -> str:
    return f"`{shlex.join(scenario.command)}`" if scenario.command else f"o passo {scenario.id}: {scenario.steps[:200]}"
