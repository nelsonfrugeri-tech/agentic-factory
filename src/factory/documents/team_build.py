"""`team-build.md`: o bloco YAML do topo é a fonte; o texto e a tabela do plano são gerados dele."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import yaml

from factory.contracts import (
    DEFAULT_MAX_AGENT_MINUTES,
    DEFAULT_MAX_ROUNDS,
    TEAM_BUILD_SCHEMA,
    AccessKind,
    AgentChoice,
    AgentRole,
    ExtraAccess,
    Limits,
    TeamBuild,
    TeamTask,
)
from factory.documents._io import front_matter, parse_yaml, read_text
from factory.documents._reader import Reader, fail

STATUSES = ("draft", "approved")
_INHERITS = re.compile(r"^factory-defaults@(\d+)$")
_TOP = ("schema", "feature", "status", "if_unavailable", "access", "stages", "tasks")
_TASK = ("id", "agents", "harness", "model", "effort", "why", "minutes")
_CHOICE = ("harness", "model", "effort")
_NOT_A_CHOICE = "session"


def load_team_build(path: Path) -> TeamBuild:
    name = path.name
    text = read_text(path, "o architect-factory grava `team-build.md` junto do plano.")
    data = parse_yaml(front_matter(text, name), name)
    reader = Reader(name)
    reader.keys(data, "", _TOP, ("limits", "history"))
    schema = reader.integer(data["schema"], "schema", minimum=1)
    if schema > TEAM_BUILD_SCHEMA:
        raise fail(
            name, "schema", f"a versão {schema} é maior que a conhecida ({TEAM_BUILD_SCHEMA}).", "atualize a factory."
        )
    status = reader.text(data["status"], "status")
    if status not in STATUSES:
        raise fail(name, "status", f"`{status}` não existe.", "use `draft` ou `approved`.")
    if data["if_unavailable"] != "stop_and_ask":
        raise fail(
            name, "if_unavailable", "o valor aceito é só `stop_and_ask`.", "escreva `if_unavailable: stop_and_ask`."
        )
    if "history" in data:
        reader.text(data["history"], "history")
    access_version, extra = _access(reader, data["access"])
    return TeamBuild(
        schema=schema,
        feature=reader.text(data["feature"], "feature"),
        access_version=access_version,
        extra_access=extra,
        stages=_stages(reader, data["stages"]),
        tasks=_tasks(reader, data["tasks"]),
        limits=_limits(reader, data.get("limits")),
    )


def render_team_build(team: TeamBuild, status: str) -> str:
    """Texto completo do arquivo. `status` é só texto: nunca aprova nada."""
    if status not in STATUSES:
        raise fail("team-build.md", "status", f"`{status}` não existe.", "use `draft` ou `approved`.")
    block = {
        "schema": team.schema,
        "feature": team.feature,
        "status": status,
        "if_unavailable": "stop_and_ask",
        "access": {
            "inherits": f"factory-defaults@{team.access_version}",
            "extra": [{"kind": a.kind.value, "target": a.target, "reason": a.reason} for a in team.extra_access],
        },
        "limits": {"max_rounds": team.limits.max_rounds, "max_agent_minutes": team.limits.max_agent_minutes},
        "stages": {role.value: _choice_dict(choice) for role, choice in team.stages.items()},
        "tasks": [
            {"id": t.id, "agents": list(t.agents), **_choice_dict(t.choice), "why": t.why, "minutes": list(t.minutes)}
            for t in team.tasks
        ],
    }
    dumped = yaml.safe_dump(block, sort_keys=False, allow_unicode=True, width=120, default_flow_style=None)
    return f"---\n{dumped}---\n\n{_body(team)}"


def _choice_dict(choice: AgentChoice) -> dict[str, str]:
    return {"harness": choice.harness, "model": choice.model, "effort": choice.effort}


def _body(team: TeamBuild) -> str:
    lines = [
        f"# Time e acessos: {team.feature}",
        "",
        f"Acessos herdados: padrão da factory, versão {team.access_version}. Aqui aparece só o que vai além dele.",
        "",
    ]
    if team.extra_access:
        lines += ["| Tipo | Alvo | Motivo |", "|---|---|---|"]
        lines += [f"| {a.kind.value} | {a.target} | {a.reason} |" for a in team.extra_access]
    else:
        lines.append("Acessos extras: nenhum.")
    lines += [
        "",
        "| Tarefa | Agentes | Harness, modelo e esforço | Por que | Otim. | Prov. | Pess. |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in team.tasks:
        choice = f"{t.choice.harness}, {t.choice.model}, {t.choice.effort}"
        lines.append(
            f"| {t.id} | {', '.join(t.agents)} | {choice} | {t.why} | "
            f"{t.minutes[0]} | {t.minutes[1]} | {t.minutes[2]} |"
        )
    return "\n".join(lines) + "\n"


def _access(reader: Reader, value: object) -> tuple[int, tuple[ExtraAccess, ...]]:
    access = reader.mapping(value, "access")
    reader.keys(access, "access", ("inherits", "extra"))
    inherits = reader.text(access["inherits"], "access.inherits")
    match = _INHERITS.match(inherits)
    if not match:
        raise fail(
            reader.file,
            "access.inherits",
            f"`{inherits}` não tem a forma esperada.",
            "escreva `factory-defaults@N`, com a versão do padrão.",
        )
    kinds = [kind.value for kind in AccessKind]
    extra = []
    for i, item in enumerate(reader.sequence(access["extra"], "access.extra")):
        where = f"access.extra[{i}]"
        entry = reader.mapping(item, where)
        reader.keys(entry, where, ("kind", "target", "reason"))
        kind = reader.text(entry["kind"], f"{where}.kind")
        if kind not in kinds:
            raise fail(reader.file, f"{where}.kind", f"`{kind}` não existe.", f"use um destes: {', '.join(kinds)}.")
        extra.append(
            ExtraAccess(
                AccessKind(kind),
                reader.text(entry["target"], f"{where}.target"),
                reader.text(entry["reason"], f"{where}.reason"),
            )
        )
    return int(match.group(1)), tuple(extra)


def _choice(reader: Reader, value: object, where: str) -> AgentChoice:
    data = reader.mapping(value, where)
    reader.keys(data, where, _CHOICE)
    parts = {key: reader.text(data[key], f"{where}.{key}") for key in _CHOICE}
    for key in ("model", "effort"):
        if parts[key] == _NOT_A_CHOICE:
            raise fail(
                reader.file,
                f"{where}.{key}",
                "`session` vale só para a construção da própria factory.",
                "escreva o nome de um modelo ou esforço disponível no harness.",
            )
    return AgentChoice(parts["harness"], parts["model"], parts["effort"])


def _stages(reader: Reader, value: object) -> Mapping[AgentRole, AgentChoice]:
    data = reader.mapping(value, "stages")
    roles = [role.value for role in AgentRole]
    reader.keys(data, "stages", roles)
    return {AgentRole(role): _choice(reader, data[role], f"stages.{role}") for role in roles}


def _tasks(reader: Reader, value: object) -> tuple[TeamTask, ...]:
    items = reader.sequence(value, "tasks")
    if not items:
        raise fail(reader.file, "tasks", "a lista está vazia.", "descreva ao menos uma tarefa.")
    tasks: list[TeamTask] = []
    for i, item in enumerate(items):
        where = f"tasks[{i}]"
        data = reader.mapping(item, where)
        reader.keys(data, where, _TASK)
        task_id = reader.text(data["id"], f"{where}.id")
        if any(t.id == task_id for t in tasks):
            raise fail(
                reader.file, f"{where}.id", f"o id `{task_id}` aparece duas vezes.", "dê um id único a cada tarefa."
            )
        where = f"tasks[{task_id}]"
        agents = tuple(
            reader.text(a, f"{where}.agents[{j}]")
            for j, a in enumerate(reader.sequence(data["agents"], f"{where}.agents"))
        )
        if not agents:
            raise fail(
                reader.file, f"{where}.agents", "a lista está vazia.", "diga quais especialistas a tarefa chama."
            )
        tasks.append(
            TeamTask(
                task_id,
                agents,
                _choice(reader, {k: data[k] for k in _CHOICE}, where),
                reader.text(data["why"], f"{where}.why"),
                _minutes(reader, data["minutes"], where),
            )
        )
    return tuple(tasks)


def _minutes(reader: Reader, value: object, where: str) -> tuple[int, int, int]:
    field = f"{where}.minutes"
    items = reader.sequence(value, field)
    if len(items) != 3:
        raise fail(reader.file, field, f"tem {len(items)} valores.", "escreva [otimista, provável, pessimista].")
    low, likely, high = (reader.integer(x, f"{field}[{j}]", minimum=1) for j, x in enumerate(items))
    if not low <= likely <= high:
        raise fail(
            reader.file,
            field,
            f"{[low, likely, high]} não está em ordem crescente.",
            "otimista ≤ provável ≤ pessimista.",
        )
    return (low, likely, high)


def _limits(reader: Reader, value: object) -> Limits:
    if value is None:
        return Limits(DEFAULT_MAX_ROUNDS, DEFAULT_MAX_AGENT_MINUTES)
    data = reader.mapping(value, "limits")
    reader.keys(data, "limits", (), ("max_rounds", "max_agent_minutes"))
    return Limits(
        reader.integer(data.get("max_rounds", DEFAULT_MAX_ROUNDS), "limits.max_rounds", minimum=1),
        reader.integer(data.get("max_agent_minutes", DEFAULT_MAX_AGENT_MINUTES), "limits.max_agent_minutes", minimum=1),
    )
