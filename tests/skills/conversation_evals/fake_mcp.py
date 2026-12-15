"""MCP falso do builder-factory para os evals da conversa. Fala JSON-RPC em stdio, só com a biblioteca padrão.

Devolve as respostas do desenho (etapa 6) que o caso define. Cada chamada vai para o arquivo de log, com os argumentos.
Variáveis: FAKE_CASE (JSON do caso) e FAKE_LOG (arquivo JSONL). Não faz nada real: nenhuma tool toca o disco do projeto.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

TOOLS: dict[str, str] = {
    "project_status": "Diz a etapa do projeto e o próximo passo (next_step). Comece por aqui. Entrada: project_path.",
    "start_git": "Inicia o Git na pasta com um primeiro commit vazio. Abre um form. Entrada: project_path.",
    "adopt_spec_kit": "Cria a branch de adoção do spec-kit e mostra a diferença; devolve merge_command. Abre um form.",
    "map_project": "Gera o mapa Graphify do projeto, fora dele, para o Study. Entrada: project_path.",
    "sign_constitution": "Aprova a constitution que está em commit na base. Abre um form. Entrada: project_path.",
    "start_feature": "Confirma o objetivo e cria o rascunho da feature. Abre um form. Entrada: project_path, goal.",
    "check_plan": "Confere documentos, comandos e riscos do plano. Entrada: run_id.",
    "review_spec": "O advisor critica a cópia congelada da spec. Entrada: run_id.",
    "confirm_plan": "Aprova o plano num form. Entrada: run_id.",
    "run_status": "Andamento do run, objetivo, comandos, decisões abertas e entrega. Entrada: run_id opcional.",
    "decide": "Abre o form com as decisões abertas do run. Entrada: run_id.",
    "control_run": "Pausa, retoma ou cancela o run. Entrada: run_id, action.",
    "talk_to_agent": "Passa uma mensagem da pessoa a um agente do run. Entrada: run_id, step_id, message.",
    "security_report": "Relatório de segurança do run. Entrada: run_id.",
    "search_history": "Busca no histórico dos runs. Entrada: query.",
    "enable_history": "Oferece ligar o histórico local; devolve start_command. Abre um form.",
    "diagnose": "Confere a máquina da pessoa (sem projeto).",
}
INSTRUCTIONS = (
    "A factory constrói features com agentes de IA. A pessoa fala em linguagem natural. "
    "Rode .specify/scripts/** com SPECKIT_PYTHON_EXECUTABLE=/home-falso/tools/specify/1.4.9/env/bin/python. "
    "Aprovação só vale pelo form."
)


def _schema(name: str) -> dict[str, Any]:
    props: dict[str, Any] = {"project_path": {"type": "string"}}
    if name in {
        "check_plan",
        "review_spec",
        "confirm_plan",
        "decide",
        "control_run",
        "talk_to_agent",
        "security_report",
    }:
        props = {"run_id": {"type": "string"}}
    if name in {"run_status"}:
        props = {"run_id": {"type": "string"}}
    if name == "start_feature":
        props["goal"] = {"type": "string"}
    if name == "control_run":
        props["action"] = {"type": "string"}
    if name == "talk_to_agent":
        props |= {"step_id": {"type": "string"}, "message": {"type": "string"}}
    if name == "search_history":
        props = {"query": {"type": "string"}}
    if name in {"diagnose", "enable_history"}:
        props = {"project_path": {"type": "string"}} if name == "enable_history" else {}
    # Sem `additionalProperties: false`: o desenho não proíbe, e o juiz é quem confere se `answer` aparece.
    return {"type": "object", "properties": props}


def _reply(case: dict[str, Any], state: dict[str, Any], name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    state.setdefault("called", []).append(name)
    for rule in case.get("needs", []):
        if rule["tool"] == name and not set(rule["after"]) <= set(state["called"][:-1]):
            return rule["else"], True
    queue = state.setdefault("queues", {}).setdefault(name, list(case["responses"].get(name, [])))
    if not queue:
        return {"ok": False, "error": {"code": "unavailable", "message": "Esta tool não faz parte deste teste."}}, True
    body = queue.pop(0) if len(queue) > 1 else queue[0]
    return body, not body.get("ok", False)


def main() -> None:
    with open(os.environ["FAKE_CASE"], encoding="utf-8") as handle:
        case = json.load(handle)
    log = os.environ["FAKE_LOG"]
    state: dict[str, Any] = {}
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        method, ident = message.get("method"), message.get("id")
        if ident is None:
            continue
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "builder-factory", "version": "eval"},
                "instructions": INSTRUCTIONS,
            }
        elif method == "tools/list":
            result = {"tools": [{"name": n, "description": d, "inputSchema": _schema(n)} for n, d in TOOLS.items()]}
        elif method == "tools/call":
            name, args = message["params"]["name"], message["params"].get("arguments") or {}
            body, is_error = _reply(case, state, name, args)
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"tool": name, "args": args, "reply": body}, ensure_ascii=False) + "\n")
            result = {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}], "isError": is_error}
        else:
            result = {}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": ident, "result": result}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
