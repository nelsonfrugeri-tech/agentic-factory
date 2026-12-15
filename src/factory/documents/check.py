"""Confere se spec, plano, tarefas, time e cenários estão prontos para a pessoa aprovar."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from factory.contracts import (
    AgentChoice,
    HarnessInfo,
    InvalidContractError,
    Scenario,
    ScenarioKind,
    TeamBuild,
)
from factory.documents import _markdown as md
from factory.documents._reader import problem
from factory.documents.commands import command_problems
from factory.documents.risks import risk_problems
from factory.documents.scenarios import load_scenarios
from factory.documents.team_build import load_team_build

SPEC_HEADINGS = (
    "Goal",
    "Acceptance criteria",
    "Invariants",
    "In scope",
    "Out of scope",
    "Definition of done",
    "Notes and prior art",
    "Open questions",
)
PLAN_HEADINGS = (
    "Como li a spec",
    "Aprendizados usados",
    "Desenho e decisões",
    "Fluxo e pontos críticos",
    "Tarefas, modelos e estimativas",
    "Limites",
    "Ambiente e verificação",
    "Riscos",
    "Segurança",
)
TASKS_HEADINGS = (
    "Fase 1: preparação",
    "Fase 2: critérios de aceitação",
    "Fase 3: acabamento e gates",
    "Cobertura dos critérios",
    "Ordem e dependências",
)

_SPEC_HEADER = ("Status:", "Owner:", "Last updated:", "Parent:")
_PLAN_STATUS = re.compile(
    r"^Status: (rascunho|aprovado) · Revisão \d+ · \d{4}-\d{2}-\d{2} · "
    r"Contrato: \[spec\.md\]\(spec\.md\) · Time e acessos: \[team-build\.md\]\(team-build\.md\)$",
    re.MULTILINE,
)
_GATES = re.compile(r"^Gates escolhidos no form: review_gate = (manual|auto) · uat_gate = (manual|auto)$", re.MULTILINE)
_AC_LINE = re.compile(r"^- \[[ xX]\] (AC-\d+)\b", re.MULTILINE)
_TASK_LINE = re.compile(r"^- \[[ xX]\] (T\d{3})(?: \[P\])?(?: \((AC-\d+(?:, ?AC-\d+)*)\))? \S", re.MULTILINE)
_ROUNDS = re.compile(r"Rodadas antes de parar: (\d+)\b")
_MINUTES = re.compile(r"Tempo de agente antes de parar: (\d+) min\b")
_TOLERANCE = 0.5  # o plano arredonda o esperado para minutos inteiros


def check_feature(feature_dir: Path, harnesses: Sequence[HarnessInfo]) -> tuple[str, ...]:
    """Problemas por arquivo, cada um com o campo e como corrigir. Vazio: pronto para aprovar."""
    texts: dict[str, str] = {}
    out: list[str] = []
    for name in ("spec.md", "plan.md", "tasks.md"):
        try:
            texts[name] = (feature_dir / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            out.append(
                problem(
                    name, "arquivo", f"não foi possível ler ({exc}).", "peça ao architect-factory para gerar o arquivo."
                )
            )
    team, scenarios = _load_pair(feature_dir, out)
    spec_criteria = _check_spec(texts.get("spec.md"), out)
    if "plan.md" in texts:
        _check_plan(texts["plan.md"], team, scenarios, out)
    if "tasks.md" in texts:
        _check_tasks(texts["tasks.md"], spec_criteria, out)
    if team is not None:
        _check_availability(team, harnesses, out)
    if scenarios is not None:
        _check_scenarios(scenarios, spec_criteria if "spec.md" in texts else None, out)
    if "tasks.md" in texts and "spec.md" in texts:
        _check_task_coverage(texts["tasks.md"], spec_criteria, out)
    return tuple(out)


def _load_pair(feature_dir: Path, out: list[str]) -> tuple[TeamBuild | None, tuple[Scenario, ...] | None]:
    team = scenarios = None
    try:
        team = load_team_build(feature_dir / "team-build.md")
    except InvalidContractError as exc:
        out.append(str(exc))
    try:
        scenarios = load_scenarios(feature_dir / "scenarios.json")
    except InvalidContractError as exc:
        out.append(str(exc))
    return team, scenarios


def _completeness(name: str, text: str, headings: tuple[str, ...], level: int, out: list[str]) -> None:
    found = tuple(md.titles(text, level))
    if found != headings:
        out.append(
            problem(
                name,
                "títulos",
                f"os títulos não seguem o modelo. Esperado: {list(headings)}. Encontrado: {list(found)}.",
                "use os títulos do modelo, na mesma ordem, uma vez cada.",
            )
        )
    for item in md.placeholders(text):
        out.append(
            problem(
                name,
                "campo vazio",
                f"sobrou o marcador `{item}`.",
                "troque pelo conteúdo real, ou escreva `Hipótese:` e a suposição.",
            )
        )
    for title in md.empty_sections(text):
        out.append(
            problem(
                name,
                f"seção «{title}»",
                "está vazia.",
                "escreva o conteúdo, ou o texto exato do modelo para o caso vazio.",
            )
        )
    for row in md.empty_cells(text):
        out.append(problem(name, "tabela", f"célula vazia em `{row[:70]}`.", "preencha todas as células."))


def _check_spec(text: str | None, out: list[str]) -> list[str]:
    if text is None:
        return []
    _completeness("spec.md", text, SPEC_HEADINGS, 3, out)
    head = text.splitlines()[:4]
    for key in _SPEC_HEADER:
        if not any(line.startswith(key) and line[len(key) :].strip() for line in head):
            out.append(
                problem(
                    "spec.md", key.rstrip(":"), "falta ou está vazio nas 4 primeiras linhas.", f"escreva `{key} valor`."
                )
            )
    criteria = _AC_LINE.findall(text)
    if not criteria:
        out.append(
            problem(
                "spec.md",
                "Acceptance criteria",
                "não há critério `- [ ] AC-NN`.",
                "escreva ao menos um critério observável.",
            )
        )
    return criteria


def _check_plan(text: str, team: TeamBuild | None, scenarios: tuple[Scenario, ...] | None, out: list[str]) -> None:
    _completeness("plan.md", text, PLAN_HEADINGS, 2, out)
    if not re.match(r"# Plano técnico: \S", text):
        out.append(
            problem(
                "plan.md", "título", "a primeira linha não é `# Plano técnico: <feature>`.", "use o título do modelo."
            )
        )
    if not _PLAN_STATUS.search(text):
        out.append(
            problem(
                "plan.md",
                "linha de status",
                "não tem a forma do modelo.",
                "copie a linha de status do modelo e troque só o estado, a revisão e a data.",
            )
        )
    if not _GATES.search(text):
        out.append(
            problem(
                "plan.md",
                "gates",
                "falta a linha `Gates escolhidos no form` ou o valor não é manual/auto.",
                "escreva `Gates escolhidos no form: review_gate = manual · uat_gate = manual`.",
            )
        )
    if (
        md.section(text, 2, "Fluxo e pontos críticos") is not None
        and len(md.table_rows(md.section(text, 2, "Fluxo e pontos críticos") or "")) < 2
    ):
        out.append(
            problem(
                "plan.md",
                "pontos críticos",
                "a tabela não tem nenhum ponto.",
                "liste ao menos um ponto crítico, ou escreva por que não há, na primeira linha.",
            )
        )
    _check_estimate(text, team, out)
    _check_limits(text, team, out)
    _check_risks(text, scenarios, out)
    out += command_problems(text)
    out += risk_problems(text)


def _check_estimate(text: str, team: TeamBuild | None, out: list[str]) -> None:
    body = md.section(text, 2, "Tarefas, modelos e estimativas")
    if body is None:
        return
    rows = md.table_rows(body)[1:]
    sums = [0.0, 0.0, 0.0]
    seen: dict[str, tuple[float, float, float]] = {}
    for cells in rows:
        label = cells[0].replace("*", "").strip()
        nums = [md.number(c) for c in cells[-4:]]
        if len(cells) != 8:
            out.append(
                problem(
                    "plan.md",
                    f"estimativa, linha {label}",
                    f"tem {len(cells)} colunas e o modelo tem 8.",
                    "use as colunas do modelo.",
                )
            )
            continue
        if any(n is None for n in nums):
            if not label.lower().startswith("total"):
                out.append(
                    problem(
                        "plan.md",
                        f"estimativa, linha {label}",
                        "os minutos não são números.",
                        "escreva só números nas 4 últimas colunas.",
                    )
                )
            continue
        low, likely, high, expected = (n for n in nums if n is not None)
        want = (low + 4 * likely + high) / 6
        if abs(want - expected) > _TOLERANCE:
            out.append(
                problem(
                    "plan.md",
                    f"estimativa, linha {label}",
                    f"esperado {expected:g}, mas (otim + 4 × prov + pess) ÷ 6 dá {want:.1f}.",
                    f"corrija a coluna Esperado para {want:.0f}.",
                )
            )
        if label.lower().startswith("total"):
            _check_total(label, (low, likely, high), tuple(sums), out)
        else:
            seen[label] = (low, likely, high)
            sums = [a + b for a, b in zip(sums, (low, likely, high), strict=True)]
    if team is not None:
        _check_rows_against_team(seen, team, out)


def _check_total(label: str, got: tuple[float, float, float], want: tuple[float, ...], out: list[str]) -> None:
    for name, a, b in zip(("otimista", "provável", "pessimista"), got, want, strict=True):
        if abs(a - b) > 0.01:
            out.append(
                problem(
                    "plan.md",
                    f"estimativa, linha {label}",
                    f"o total {name} é {a:g}, mas a soma das tarefas é {b:g}.",
                    "refaça a soma da coluna.",
                )
            )


def _check_rows_against_team(seen: dict[str, tuple[float, float, float]], team: TeamBuild, out: list[str]) -> None:
    ids = {t.id for t in team.tasks}
    for task in team.tasks:
        if task.id not in seen:
            out.append(
                problem(
                    "plan.md",
                    "estimativa",
                    f"falta a tarefa {task.id} do team-build.md.",
                    "gere a tabela de novo a partir do team-build.md.",
                )
            )
        elif seen[task.id] != tuple(float(m) for m in task.minutes):
            out.append(
                problem(
                    "plan.md",
                    f"estimativa, linha {task.id}",
                    f"os minutos {seen[task.id]} diferem do team-build.md {task.minutes}.",
                    "a tabela é gerada do team-build.md; copie os mesmos minutos.",
                )
            )
    for label in seen:
        if label not in ids:
            out.append(
                problem(
                    "plan.md",
                    "estimativa",
                    f"a tarefa {label} não está no team-build.md.",
                    "remova a linha ou acrescente a tarefa ao time.",
                )
            )


def _check_limits(text: str, team: TeamBuild | None, out: list[str]) -> None:
    body = md.section(text, 2, "Limites")
    if body is None:
        return
    rounds, minutes = _ROUNDS.search(body), _MINUTES.search(body)
    if rounds is None:
        out.append(problem("plan.md", "Limites", "falta `Rodadas antes de parar: N`.", "escreva o número de rodadas."))
    if minutes is None:
        out.append(
            problem(
                "plan.md", "Limites", "falta `Tempo de agente antes de parar: N min`.", "escreva o limite em minutos."
            )
        )
    if team is None:
        return
    if rounds is not None and int(rounds.group(1)) != team.limits.max_rounds:
        out.append(
            problem(
                "plan.md",
                "Limites",
                f"{rounds.group(1)} rodadas, mas o team-build.md diz {team.limits.max_rounds}.",
                "o limite próprio fica em `limits` do team-build.md; use o mesmo número.",
            )
        )
    if minutes is not None and int(minutes.group(1)) != team.limits.max_agent_minutes:
        out.append(
            problem(
                "plan.md",
                "Limites",
                f"{minutes.group(1)} min, mas o team-build.md diz {team.limits.max_agent_minutes}.",
                "o limite próprio fica em `limits` do team-build.md; use o mesmo número.",
            )
        )


def _check_risks(text: str, scenarios: tuple[Scenario, ...] | None, out: list[str]) -> None:
    risks = md.section(text, 2, "Riscos")
    if risks is not None and len(md.table_rows(risks)) < 2:
        out.append(
            problem(
                "plan.md",
                "Riscos",
                "a tabela não tem nenhum risco.",
                "liste os riscos do trabalho e a resposta a cada um.",
            )
        )
    security = md.section(text, 2, "Segurança")
    if security is None:
        return
    if len(md.table_rows(security)) < 2:
        out.append(
            problem(
                "plan.md",
                "Segurança",
                "a tabela não tem nenhum risco de segurança.",
                "liste cada risco de segurança e o cenário `S-NN` que o testa.",
            )
        )
    if scenarios is None:
        return
    for scenario in scenarios:
        if scenario.kind is ScenarioKind.SECURITY and scenario.id not in security:
            out.append(
                problem(
                    "plan.md",
                    "Segurança",
                    f"o cenário de segurança {scenario.id} não aparece na seção.",
                    f"cite {scenario.id} na linha do risco que ele testa.",
                )
            )


def _check_tasks(text: str, criteria: list[str], out: list[str]) -> None:
    _completeness("tasks.md", text, TASKS_HEADINGS, 2, out)
    ids = [m.group(1) for m in _TASK_LINE.finditer(text)]
    if ids != [f"T{i:03d}" for i in range(1, len(ids) + 1)]:
        out.append(
            problem(
                "tasks.md",
                "ids",
                f"os ids {ids} não são T001, T002... em sequência.",
                "renumere as tarefas sem pular número.",
            )
        )
    for match in _TASK_LINE.finditer(text):
        for ac in re.findall(r"AC-\d+", match.group(2) or ""):
            if criteria and ac not in criteria:
                out.append(
                    problem(
                        "tasks.md",
                        match.group(1),
                        f"cita {ac}, que não existe na spec.",
                        "corrija o critério ou remova a referência.",
                    )
                )


def _check_task_coverage(tasks: str, criteria: list[str], out: list[str]) -> None:
    cited = {ac for m in _TASK_LINE.finditer(tasks) for ac in re.findall(r"AC-\d+", m.group(2) or "")}
    table = md.section(tasks, 2, "Cobertura dos critérios") or ""
    rows = {r[0]: r for r in md.table_rows(table)[1:] if r}
    for ac in criteria:
        if ac not in cited:
            out.append(
                problem(
                    "tasks.md",
                    ac,
                    "nenhuma tarefa cita este critério.",
                    f"acrescente uma tarefa `- [ ] T### ({ac}) ação com caminho`.",
                )
            )
        if ac not in rows:
            out.append(
                problem(
                    "tasks.md",
                    "Cobertura dos critérios",
                    f"falta a linha de {ac}.",
                    "acrescente a linha com tarefas e o comando que verifica.",
                )
            )


def _check_scenarios(scenarios: tuple[Scenario, ...], criteria: list[str] | None, out: list[str]) -> None:
    mains = [s for s in scenarios if s.main]
    if len(mains) != 1:
        out.append(
            problem(
                "scenarios.json",
                "main",
                f"há {len(mains)} cenários `main`; precisa de exatamente 1.",
                "marque `main: true` só no cenário que prova a feature depois da entrega.",
            )
        )
    for scenario in mains:
        if scenario.kind is not ScenarioKind.ACCEPTANCE:
            out.append(
                problem(
                    "scenarios.json",
                    f"scenarios[{scenario.id}].kind",
                    "o cenário `main` é de segurança.",
                    "o `main` precisa ser um cenário de aceite.",
                )
            )
    if not any(s.kind is ScenarioKind.SECURITY for s in scenarios):
        out.append(
            problem(
                "scenarios.json",
                "kind",
                "não há cenário de segurança.",
                'acrescente ao menos um cenário com `"kind": "security"` ligado a um critério.',
            )
        )
    if criteria is None:
        return
    covered = {s.criterion for s in scenarios}
    for ac in criteria:
        if ac not in covered:
            out.append(
                problem(
                    "scenarios.json",
                    ac,
                    "nenhum cenário cobre este critério.",
                    f'acrescente um cenário com `"criterion": "{ac}"`.',
                )
            )
    for scenario in scenarios:
        if scenario.criterion not in criteria:
            out.append(
                problem(
                    "scenarios.json",
                    f"scenarios[{scenario.id}].criterion",
                    f"{scenario.criterion} não existe na spec.",
                    "corrija o critério ou acrescente-o à spec.",
                )
            )


def _check_availability(team: TeamBuild, harnesses: Sequence[HarnessInfo], out: list[str]) -> None:
    known = {h.name: h for h in harnesses}
    choices: list[tuple[str, AgentChoice]] = [(f"stages.{role.value}", c) for role, c in team.stages.items()]
    choices += [(f"tasks[{t.id}]", t.choice) for t in team.tasks]
    for where, choice in choices:
        info = known.get(choice.harness)
        field = f"{where}.harness"
        if info is None or not info.available:
            names = ", ".join(sorted(n for n, h in known.items() if h.available)) or "nenhum"
            out.append(
                problem(
                    "team-build.md",
                    field,
                    f"o harness `{choice.harness}` não está disponível. Disponíveis: {names}.",
                    "escolha um harness disponível ou instale este.",
                )
            )
        elif info.missing:
            out.append(
                problem(
                    "team-build.md",
                    field,
                    f"o harness `{choice.harness}` não tem: {', '.join(info.missing)}.",
                    "escolha outro harness ou atualize este.",
                )
            )
        elif info.logged_in is False:
            out.append(
                problem(
                    "team-build.md",
                    field,
                    f"o harness `{choice.harness}` não está com login feito.",
                    "faça o login pela ferramenta oficial do harness.",
                )
            )
        else:
            models = ", ".join(info.models) or "nenhum"
            efforts = ", ".join(info.efforts)
            if choice.model not in info.models:
                out.append(
                    problem(
                        "team-build.md",
                        f"{where}.model",
                        f"o modelo `{choice.model}` não está em `{choice.harness}`. Disponíveis: {models}.",
                        "escolha um modelo da lista.",
                    )
                )
            if info.efforts and choice.effort not in info.efforts:
                out.append(
                    problem(
                        "team-build.md",
                        f"{where}.effort",
                        f"o esforço `{choice.effort}` não existe em `{choice.harness}`. Aceitos: {efforts}.",
                        "escolha um esforço da lista.",
                    )
                )
