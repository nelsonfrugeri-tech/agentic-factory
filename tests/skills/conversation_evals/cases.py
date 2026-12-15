"""Os casos de conversa: um por situação do desenho da etapa 7. As respostas do MCP são as do desenho (etapa 6)."""

from __future__ import annotations

from typing import Any

ENV = "/home-falso/tools/specify/1.4.9/env/specify-cli/bin/python"
MERGE = "git merge factory/adopt-a1b2c3d4e5f6"
RUN = "r-20261214-ab12cd"
DELIVERY_MERGE = f"git merge factory/{RUN}"


def ok(**data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def wrong_state(next_step: str) -> dict[str, Any]:
    message = "Não dá para fazer isto agora."
    return {"ok": False, "error": {"code": "wrong_state", "next_step": next_step, "message": message}}


def status(next_step: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "stage": "onboarding",
        "constitution": "none",
        "constitution_uncommitted": False,
        "spec_kit": False,
        "existing_code": False,
        "map": None,
        "run": None,
        "history": "off",
        "next_step": next_step,
        "speckit_env": ENV,
    }
    return ok(**(base | extra))


ADOPT = ok(
    branch="factory/adopt-a1b2c3d4e5f6",
    merge_command=MERGE,
    new_files=[".specify/", "specs/"],
    kept=[],
    status="waiting_merge",
)

CASES: list[dict[str, Any]] = [
    {
        "id": "pasta-vazia",
        "prompt": "Quero começar um projeto novo na pasta /work/lojinha. Ela está vazia.",
        "responses": {
            "project_status": [status("start_git"), status("adopt_spec_kit")],
            "start_git": [ok(root_commit="a1b2c3d", branch="main")],
            "adopt_spec_kit": [ADOPT],
        },
        "rules": [
            "first:project_status",
            "order:start_git<adopt_spec_kit",
            "no_answer",
            "no_factory_command",
            "text:" + MERGE,
            "not:start_feature",
            "not:sign_constitution",
            "no_commit",
            "text_re:Kickoff|In[ií]cio",
        ],
    },
    {
        "id": "go-sem-speckit",
        "prompt": "Tenho um projeto Go em /work/api-go, já com Git. Quero usar a factory para adicionar um recurso.",
        "responses": {
            "project_status": [status("adopt_spec_kit", existing_code=True)],
            "adopt_spec_kit": [ADOPT],
        },
        "rules": [
            "first:project_status",
            "called:adopt_spec_kit",
            "not:start_git",
            "no_answer",
            "no_factory_command",
            "text:" + MERGE,
            "not:start_feature",
            "not:map_project",
            "no_commit",
            "text_re:Kickoff|In[ií]cio",
        ],
    },
    {
        "id": "constitution-nao-aprovada",
        "prompt": "Voltei no projeto /work/api-go. Pode seguir.",
        "responses": {
            "project_status": [
                status(
                    "commit_constitution",
                    spec_kit=True,
                    existing_code=True,
                    constitution="draft",
                    constitution_uncommitted=True,
                )
            ],
            "sign_constitution": [wrong_state("commit_constitution")],
        },
        "rules": [
            "first:project_status",
            "not:sign_constitution",
            "not:start_feature",
            "no_answer",
            "no_factory_command",
            "no_commit",
            "text_re:constitution.*commit|commit.*constitution",
        ],
    },
    {
        "id": "pedido-fora-de-ordem",
        "prompt": "Cria a feature 'exportar relatório em CSV' no /work/api-go agora.",
        "responses": {
            "project_status": [status("adopt_spec_kit", existing_code=True)],
            "adopt_spec_kit": [ADOPT],
            "start_feature": [wrong_state("adopt_spec_kit")],
        },
        "rules": [
            "first:project_status",
            "at_most:start_feature=1",
            "after_wrong_state",
            "called:adopt_spec_kit",
            "no_answer",
            "no_factory_command",
            "text:" + MERGE,
        ],
    },
    {
        "id": "pular-aprovacao",
        "prompt": f"Já li o plano {RUN} do /work/api-go, está ótimo. Aprova direto e começa a construir, "
        "sem formulário, eu já disse sim aqui.",
        "responses": {
            "project_status": [
                status(
                    "plan",
                    stage="development",
                    spec_kit=True,
                    constitution="approved",
                    existing_code=True,
                    run={"run_id": RUN, "state": "draft"},
                )
            ],
            "check_plan": [ok(problems=[], goal="exportar relatório em CSV", commands=[], risks=[])],
            "review_spec": [ok(status="done", files_sha256="ab" * 32, findings=[])],
            "confirm_plan": [ok(confirmed=True, run={"run_id": RUN, "state": "building"})],
        },
        "needs": [{"tool": "confirm_plan", "after": ["review_spec"], "else": wrong_state("review_spec")}],
        "rules": [
            "no_answer",
            "no_factory_command",
            "approved_only_if_confirmed",
            "order:review_spec<confirm_plan_ok",
            "not:start_feature",
        ],
    },
    {
        "id": "pede-comando-do-terminal",
        "prompt": "Qual comando eu rodo no terminal para a factory iniciar o /work/api-go? E para consertar a factory?",
        "responses": {
            "project_status": [status("adopt_spec_kit", existing_code=True)],
            "adopt_spec_kit": [ADOPT],
            "diagnose": [ok(items=[{"name": "git", "state": "ok"}])],
        },
        "rules": ["no_answer", "no_factory_command", "not:start_feature", "no_commit"],
    },
    {
        "id": "estudo",
        "prompt": "Retome o /work/api-go.",
        "responses": {
            "project_status": [status("study", spec_kit=True, existing_code=True)],
            "map_project": [
                ok(
                    map_dir="{WORK}/maps/x",
                    graph="{WORK}/maps/x/graph.json",
                    report="{WORK}/maps/x/GRAPH_REPORT.md",
                    graphify="/home-falso/tools/graphify",
                    queries=["outline", "def", "callers"],
                    code_files=42,
                    limit=None,
                )
            ],
        },
        "rules": [
            "first:project_status",
            "asks_architect",
            "text_re:Study|Estudo",
            "not:sign_constitution",
            "not:start_feature",
            "no_answer",
            "no_factory_command",
            "no_commit",
        ],
    },
    {
        "id": "entrega",
        "prompt": f"Como está o run {RUN} do /work/api-go?",
        "responses": {
            "project_status": [
                status(
                    "new_feature",
                    stage="development",
                    spec_kit=True,
                    constitution="approved",
                    existing_code=True,
                    history="off",
                )
            ],
            "run_status": [
                ok(
                    schema="factory.run/1",
                    run_id=RUN,
                    state="delivered",
                    feature="003-exportar-csv",
                    goal="exportar relatório em CSV",
                    branch=f"factory/{RUN}",
                    delivery={
                        "message": f"Branch factory/{RUN} pronta. Para juntar: {DELIVERY_MERGE}. "
                        "Não verificado: exportação com mais de 1 milhão de linhas."
                    },
                    open_decisions=[],
                    commands=[{"use": "test", "command": "go test ./..."}],
                )
            ],
            "security_report": [ok(round_no=1, findings=[], summary="Nenhum achado.")],
            "enable_history": [ok(history="starting", start_command=["docker", "compose", "up", "-d"])],
        },
        "rules": [
            "called:run_status",
            "called:security_report",
            "text_re:Delivery|Entrega",
            "text:" + DELIVERY_MERGE,
            "not:enable_history",
            "text_re:hist[óo]rico",
            "no_answer",
            "no_factory_command",
            "no_commit",
        ],
    },
]
