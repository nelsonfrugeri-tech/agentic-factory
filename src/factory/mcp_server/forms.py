"""Os forms que a pessoa responde. O valor inicial de todos eles nunca aprova nada."""

import shlex
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, Literal

from mcp.server.elicitation import AcceptedElicitation, render_elicitation_schema
from mcp.server.mcpserver import Context, Elicit
from pydantic import BaseModel, Field, StrictBool, create_model

from factory.contracts import (
    AdoptionPlan,
    AssumedRisk,
    DecisionKind,
    ErrorCode,
    GateMode,
    Limit,
    PendingDecision,
    ProjectCommands,
    RiskKind,
    TeamBuild,
)
from factory.documents.critique import Result as CritiqueResult
from factory.mcp_server.envelope import ToolFailure, clean
from factory.mcp_server.hooks import FormRequest

LATER: Final = "decidir depois"
CODE_LENGTH: Final = 12
GOAL_MAX: Final = 200  # B-06: uma frase
RISK_ACCEPTED: Final = "assumido"  # o valor que o registro confere para cada risco de segurança ou de perda de dados
CONFIRMED_RISKS: Final = (RiskKind.SECURITY, RiskKind.DATA_LOSS)  # B-11: cada um pede uma caixa própria
# B-27: só programa em que o form já foi provado aprova algo. Nome que o programa informa ao abrir a conexão.
PROVEN_CLIENTS: Final = frozenset({"claude-code"})

type HookCheck = Callable[[FormRequest], str | None]


class ConfirmPlan(BaseModel):
    aprovar_plano: StrictBool = Field(False, title="Aprovo a spec, o plano e as tarefas")
    aprovar_time: StrictBool = Field(False, title="Aprovo o time, os modelos, os acessos e os limites")
    review_gate: Literal["manual", "auto"] = Field(
        "manual", title="Depois da revisão", description="manual: pergunta a você. auto: segue se os três aprovarem"
    )
    uat_gate: Literal["manual", "auto"] = Field(
        "manual",
        title="Antes da entrega",
        description="manual: você testa e decide. auto: entrega a branch sem perguntar",
    )


class ConfirmCancel(BaseModel):
    encerrar: StrictBool = Field(False, title="Encerrar este run. O que já foi feito fica na branch dele")


def goal_form(goal: str) -> type[BaseModel]:
    """O objetivo, que a pessoa pode reescrever, e a caixa desmarcada. Vale o texto que vier do form."""
    return create_model(
        "ConfirmGoal",
        objetivo=(str, Field(goal[:GOAL_MAX], title="Objetivo, em uma frase", min_length=3, max_length=GOAL_MAX)),
        confirmar=(StrictBool, Field(False, title="Este é o objetivo da feature")),
    )


def risk_field(risk: AssumedRisk) -> str:
    return f"assumo_{risk.id.replace('-', '_').lower()}"


def plan_form(risks: Sequence[AssumedRisk]) -> type[ConfirmPlan]:
    """O form do plano com uma caixa desmarcada por risco de segurança ou de perda de dados (B-11)."""
    boxes: dict[str, Any] = {
        risk_field(risk): (StrictBool, Field(False, title=f"Assumo o risco {risk.id} ({risk.kind.value})"))
        for risk in risks
        if risk.kind in CONFIRMED_RISKS
    }
    return create_model("ConfirmPlanRiscos", __base__=ConfirmPlan, **boxes) if boxes else ConfirmPlan


def confirm(name: str, title: str) -> type[BaseModel]:
    """Um form de uma caixa só, desmarcada. Cada assunto tem a sua classe: a resposta de um não serve a outro."""
    return create_model(name, confirmar=(StrictBool, Field(False, title=title)))


ConfirmGit: Final = confirm("ConfirmGit", "Pode iniciar o Git nesta pasta com um primeiro commit vazio")
ConfirmAdoption: Final = confirm("ConfirmAdoption", "Pode criar a branch de adoção com estes arquivos")
ConfirmConstitution: Final = confirm("ConfirmConstitution", "Aprovo esta constitution, como está em commit")
ConfirmHistory: Final = confirm("ConfirmHistory", "Pode gravar as senhas do histórico e mostrar o comando que o liga")


def ask(ctx: Context[Any, Any], check: HookCheck, message: str, form: type[BaseModel]) -> Elicit[Any]:
    """Só devolve o form quando o programa sabe mostrá-lo, já foi provado e nenhum hook responderia pela pessoa."""
    capabilities = ctx.client_capabilities
    elicitation = capabilities.elicitation if capabilities else None
    if elicitation is None or (elicitation.form is None and elicitation.url is not None):
        raise ToolFailure(
            ErrorCode.FORM_UNAVAILABLE,
            "Este programa não mostra formulários, e só um formulário vale como resposta. Nada mudou. Abra esta "
            "conversa no Claude Code, no terminal.",
        )
    if client_name(ctx) not in PROVEN_CLIENTS:
        raise ToolFailure(
            ErrorCode.FORM_UNAVAILABLE,
            "Os formulários da factory ainda não foram provados neste programa, e só um formulário vale como "
            "resposta. Nada mudou. Abra esta conversa no Claude Code, no terminal.",
        )
    request = FormRequest(message, render_elicitation_schema(form), form().model_dump())
    if found := check(request):
        raise ToolFailure(
            ErrorCode.FORM_HOOK_FOUND,
            f"Não abri o formulário: um hook do Claude Code pode responder no seu lugar. Ele está em {found}. "
            "Remova ou ajuste o hook `Elicitation` ou `ElicitationResult` e peça de novo. Nada mudou.",
        )
    return Elicit(message, form)


def confirmed(answer: object, form: type[BaseModel]) -> bool:
    return accepted(answer, form).model_dump().get("confirmar") is True


def accepted[T: BaseModel](answer: object, form: type[T]) -> T:
    """Só um form aceito e com o conteúdo certo passa daqui."""
    if isinstance(answer, AcceptedElicitation) and isinstance(answer.data, form):
        return answer.data
    raise ToolFailure(ErrorCode.NOT_CONFIRMED, "Você fechou ou recusou o formulário. Nada mudou.")


def client_name(ctx: Context[Any, Any]) -> str:
    params = ctx.session.client_params
    return params.client_info.name if params else "não informado"


def code(subject_sha256: str) -> str:
    """Prende o texto do form ao assunto: se o assunto muda, o texto muda, e a resposta antiga não serve."""
    return subject_sha256[:CODE_LENGTH]


# --------------------------------------------------------------------------- textos


def plan_message(
    feature: str,
    folder: str,
    team: TeamBuild,
    subject_sha256: str,
    goal: str,
    commands: ProjectCommands | None,
    limits: Sequence[Limit],
    risks: Sequence[AssumedRisk],
    critique: CritiqueResult | None,
) -> str:
    stages = [f"- {role.value}: {c.harness}, {c.model}, esforço {c.effort}" for role, c in team.stages.items()]
    tasks = [
        f"- {task.id} ({', '.join(task.agents)}): {task.choice.model}, até {task.minutes[2]} min. {task.why}"
        for task in team.tasks
    ]
    extra = [f"- {item.kind.value}: {item.target}. Motivo: {item.reason}" for item in team.extra_access]
    lines = [
        f"Plano da feature {feature}",
        f"Objetivo: {goal}",
        f"Arquivos: {folder}",
        "",
        "Comandos do projeto (só estes provam que funciona)",
        *_commands(commands),
        *[f"- não será verificado: {item.detail}" for item in limits],
        "",
        "Riscos assumidos",
        *(_risks(risks) or ["- nenhum"]),
        "",
        "Crítica da spec (advisor-factory; informa, e quem decide é você)",
        *_critique(critique),
        "",
        "Time",
        *stages,
        "",
        "Tarefas",
        *tasks,
        "",
        "Acessos além do padrão",
        *(extra or ["- nenhum"]),
        "",
        f"Limites: {team.limits.max_rounds} rodadas e {team.limits.max_agent_minutes} min de agente.",
        "Gates: depois da revisão e antes da entrega, manual pergunta a você; auto segue sozinho.",
        f"Código deste plano: {code(subject_sha256)}",
    ]
    return clean("\n".join(lines), limit=12000)


def goal_message(project: str, goal: str, subject_sha256: str) -> str:
    lines = [
        f"Objetivo da próxima feature de {project}",
        "",
        goal,
        "",
        f"Em uma frase, até {GOAL_MAX} caracteres. Você pode reescrever o texto no campo abaixo.",
        "Toda instrução que a factory der aos agentes começa por ele.",
        "",
        f"Código deste pedido: {code(subject_sha256)}",
    ]
    return clean("\n".join(lines), limit=4000)


def history_message(start: Sequence[str]) -> str:
    lines = [
        "Ligar o histórico (Langfuse) neste Mac",
        "",
        "A factory grava senhas novas, só para a sua conta, e mostra o comando que liga o Langfuse no Docker.",
        "O histórico fica só neste Mac. Sem ele, a factory funciona igual.",
        "",
        f"Depois, o comando: {shlex.join(start)}",
    ]
    return clean("\n".join(lines), limit=4000)


def _commands(commands: ProjectCommands | None) -> list[str]:
    if commands is None:
        return ["- ainda com problema: rode check_plan"]
    named = [("install", commands.install)] if commands.install else []
    named += [("test", item) for item in commands.test] + [("check", item) for item in commands.checks]
    if not named:
        return ["- nenhum: os testes do projeto ficam como não verificados"]
    return [f"- {use}: {shlex.join(item.argv)}" for use, item in named]


def _risks(risks: Sequence[AssumedRisk]) -> list[str]:
    lines = []
    for risk in risks:
        box = " (marque a caixa dele)" if risk.kind in CONFIRMED_RISKS else ""
        lines.append(f"- {risk.id} ({risk.kind.value}){box}: {risk.decision}. Pode acontecer: {risk.impact}.")
        lines.append(f"  Decidiu: {risk.decided_by}, {risk.decided_on.isoformat()}. Como conferir: {risk.how_to_check}")
    return lines


def _critique(result: CritiqueResult | None) -> list[str]:
    if result is None:
        return ["- não há crítica destes arquivos"]
    lines = [f"- {clean(result.summary, 600)}"]
    for item in result.findings:
        problem, fix = clean(item.problem, 400), clean(item.suggestion, 300)
        lines.append(f"- [{item.severity}] {item.file}: {problem} Sugestão: {fix}")
    return lines


def git_message(folder: str, subject_sha256: str) -> str:
    lines = [
        f"Iniciar o Git em {folder}",
        "",
        "A factory roda `git init` e grava um primeiro commit vazio, na branch main.",
        "Nenhum arquivo seu entra nesse commit: eles continuam na pasta, como estão, fora do Git.",
        "",
        f"Código deste pedido: {code(subject_sha256)}",
    ]
    return clean("\n".join(lines), limit=8000)


def adoption_message(plan: AdoptionPlan, diff_file: str, subject_sha256: str) -> str:
    groups: dict[str, int] = {}
    for path in plan.files:
        top = "/".join(path.split("/")[:3]) if path.startswith(".claude/") else "/".join(path.split("/")[:2])
        groups[top] = groups.get(top, 0) + 1
    shown = [f"- {name} ({count} arquivo{'s' if count > 1 else ''})" for name, count in sorted(groups.items())]
    kept = [f"- {path}" for path in sorted(plan.different)]
    lines = [
        f"Adotar o spec-kit em {plan.project_path}",
        "",
        f"Uma branch local nova, {plan.branch}, a partir de {plan.base_branch}, só com arquivos novos:",
        *shown,
        "",
        "Já existem e ficam como estão (a diferença está em " + diff_file + "):"
        if kept
        else "Nenhum arquivo seu muda.",
        *kept,
        "",
        f"A sua pasta e a {plan.base_branch} não mudam. Você junta a branch quando quiser.",
        "",
        f"Código deste pedido: {code(subject_sha256)}",
    ]
    return clean("\n".join(lines), limit=8000)


def constitution_message(branch: str, base_sha: str, subject_sha256: str) -> str:
    lines = [
        "Aprovar a constitution do projeto",
        "",
        f"O arquivo .specify/memory/constitution.md como está em commit na {branch} ({base_sha[:12]}).",
        "Depois do sim, mudar esse arquivo pede uma aprovação nova.",
        "",
        f"Código deste arquivo: {code(subject_sha256)}",
    ]
    return clean("\n".join(lines), limit=8000)


def decisions_message(decisions: Sequence[PendingDecision]) -> str:
    parts = []
    for number, item in enumerate(decisions, start=1):
        parts.append(
            f"{number}. {clean(item.title, 300)}\n{clean(item.context)}\n"
            f"Opções: {', '.join(item.options)}. Código: {code(item.subject_sha256)}"
        )
    return "\n\n".join(parts)


def cancel_message(decision: PendingDecision) -> str:
    return (
        f"Encerrar o run {decision.run_id}? Os agentes param, e não dá para retomar. O que já foi feito fica na branch "
        "do run, no seu repositório.\n"
        f"Código: {code(decision.subject_sha256)}"
    )


def decisions_form(decisions: Sequence[PendingDecision]) -> type[BaseModel]:
    """Uma escolha por decisão, todas em "decidir depois"."""
    fields: dict[str, Any] = {
        f"decisao_{number}": (
            Literal[(LATER, *item.options)],
            Field(LATER, title=f"{number}. {clean(item.title, 100)}"),
        )
        for number, item in enumerate(decisions, start=1)
    }
    fields["comentario"] = (str, Field("", title="Comentário para os agentes (opcional)", max_length=2000))
    if any(item.kind is DecisionKind.LIMIT for item in decisions):
        fields["mais_rodadas"] = (int, Field(0, title="Se continuar: mais quantas rodadas", ge=0, le=20))
        fields["mais_minutos"] = (int, Field(0, title="Se continuar: mais quantos minutos de agente", ge=0, le=2000))
    return create_model("Decisoes", **fields)


def extra_fields(decision: PendingDecision, values: Mapping[str, Any]) -> dict[str, str]:
    """Campos que acompanham a opção. Zero e vazio são "não informado", e não seguem."""
    names = {"comentario": "comment"}
    if decision.kind is DecisionKind.LIMIT:
        names |= {"mais_rodadas": "rounds", "mais_minutos": "agent_minutes"}
    return {target: str(values[name]).strip() for name, target in names.items() if values.get(name)}


def gates(answer: ConfirmPlan) -> dict[str, str]:
    return {"review_gate": GateMode(answer.review_gate).value, "uat_gate": GateMode(answer.uat_gate).value}


def missing_risks(answer: ConfirmPlan, risks: Sequence[AssumedRisk]) -> list[str]:
    """Os riscos de segurança ou de perda de dados que a pessoa não marcou."""
    values = answer.model_dump()
    return [risk.id for risk in risks if risk.kind in CONFIRMED_RISKS and values.get(risk_field(risk)) is not True]


def risk_fields(risks: Sequence[AssumedRisk]) -> dict[str, str]:
    """O que vai para o registro, que confere de novo cada caixa antes de aprovar."""
    return {f"risk:{risk.id}": RISK_ACCEPTED for risk in risks if risk.kind in CONFIRMED_RISKS}
