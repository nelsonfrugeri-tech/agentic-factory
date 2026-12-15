"""Ciclo real da spec 004, passo a passo: conversa real, a pessoa por um cliente MCP e o executor com agentes reais.

Gasta tokens, rede e tempo. Só roda com FACTORY_REAL=1. Os agentes aparecem no Orca. Comando de cada passo:

    FACTORY_REAL=1 uv run python tests/integration/real_cycle.py --root RAIZ prepare
    FACTORY_REAL=1 uv run python tests/integration/real_cycle.py --root RAIZ --name NOME --kind empty project
    FACTORY_REAL=1 uv run python tests/integration/real_cycle.py --root RAIZ --name NOME say "o que a pessoa diz"
    FACTORY_REAL=1 uv run python tests/integration/real_cycle.py --root RAIZ --name NOME person TOOL '{"arg": 1}' \
        ['{"campo do form": true}']
    FACTORY_REAL=1 uv run python tests/integration/real_cycle.py --root RAIZ --name NOME git merge factory/adopt-...
    FACTORY_REAL=1 uv run python tests/integration/real_cycle.py --root RAIZ report

O que é cada parte:
- `say` é a conversa real: `claude -p` com o plugin gerado desta árvore (--plugin-dir), retomando a mesma sessão com
  --resume. HOME real, para o login; sem as configurações da pessoa (--setting-sources ""). O `init` de cada turno
  mostra se entrou algum MCP que não é da factory. Ela pode ler, escrever só dentro do projeto e rodar só leitura de
  git, os scripts do spec-kit, o Graphify da raiz e go/uv de consulta. Commit e merge ficam com a pessoa.
- `person` é a pessoa no Claude Code: um cliente MCP que abre o mesmo servidor da conversa e responde o form. Sem
  respostas, recusa o form e só mostra o que ele pede. Não troca nada além do que a pessoa marcaria.
  Com --with-reply, o `say` seguinte leva à conversa o retorno da tool, como o Claude Code faria na mesma chamada.
- `git` é a pessoa no terminal dela: juntar a branch de adoção e fazer o commit da constitution.
- O executor e os agentes são os da factory, abertos por `confirm_plan` e `decide`, como na instalação de verdade.

RAIZ fica fora da HOME. Go, uv e o TMPDIR usam pastas dentro dela: nada vai para ~/go nem ~/Library/Caches/go-build.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "tests" / "skills"))
from conversation_evals import real_plugin  # noqa: E402

ENABLE: Final = "FACTORY_REAL"
SERVER: Final = real_plugin.SERVER_TOOLS
FORM_SECONDS: Final = 900


def box_of(root: Path) -> real_plugin.Box:
    return real_plugin.Box(root.resolve())


def environment(box: real_plugin.Box) -> dict[str, str]:
    """O ambiente da caixa, mais Go dentro dela. O que a conversa roda de Go não toca a pasta pessoal."""
    env = real_plugin.sandbox_env(box, os.environ)
    go = box.root / "go"
    env |= {
        "GOPATH": str(go / "path"),
        "GOMODCACHE": str(go / "mod"),
        "GOCACHE": str(go / "build"),
        "GOFLAGS": "-modcacherw",
        "GOTOOLCHAIN": "local",
        "GOENV": "off",
    }
    return env


def allowed(box: real_plugin.Box, project: Path) -> list[str]:
    """O que a conversa pode sem perguntar. O resto é negado em -p, e a negação fica no stream."""
    inside = f"//{str(project).lstrip('/')}/**"
    factory = str(box.factory)
    return [
        *real_plugin.ALLOWED,
        f"Edit({inside})",
        f"Write({inside})",
        *(f"Bash(git {verb}:*)" for verb in ("status", "log", "diff", "show", "branch", "ls-files", "rev-parse")),
        "Bash(ls:*)",
        "Bash(SPECKIT_PYTHON_EXECUTABLE=*)",
        "Bash(.specify/scripts/bash/*)",
        "Bash(bash .specify/scripts/bash/*)",
        f"Bash({factory}/*)",
        *(f"Bash(go {verb}:*)" for verb in ("version", "list", "test", "build", "vet", "env")),
        "Bash(uv --version)",
    ]


def state_file(box: real_plugin.Box, name: str) -> Path:
    return box.results / f"{name}.json"


def load_state(box: real_plugin.Box, name: str) -> dict[str, Any]:
    path = state_file(box, name)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_state(box: real_plugin.Box, name: str, state: Mapping[str, Any]) -> None:
    state_file(box, name).write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- passos


def prepare(box: real_plugin.Box) -> None:
    real_plugin.check_root(box.root, Path.home())
    real_plugin.prepare(box)
    env = environment(box)
    guard = real_plugin.guarded_files(Path.home())
    (box.results / "guard.json").write_text(json.dumps(guard, indent=1), encoding="utf-8")
    real_plugin.install(box, env)
    logged, method = real_plugin.login_status(env, real_plugin.shutil.which("claude") or "claude")
    print(f"caixa pronta em {box.root}; login: {logged} ({method})")


def make_project(box: real_plugin.Box, name: str, kind: str) -> None:
    project = box.projects / name
    if project.exists():
        raise SystemExit(f"{project} já existe")
    if kind == "empty":
        project.mkdir(parents=True)
    else:
        raise SystemExit("o projeto Go é montado à mão, com go.sum real; veja o retorno do ciclo")
    save_state(box, name, {"project": str(project), "session": None, "turns": 0, "kind": kind})
    print(project)


def last_reply(box: real_plugin.Box, name: str) -> str:
    """O retorno da última tool que a pessoa respondeu. No Claude Code real, a conversa o recebe na mesma chamada."""
    rows = (box.results / f"{name}-person.jsonl").read_text(encoding="utf-8").splitlines()
    row = json.loads(rows[-1])
    return f"\n\nRetorno de {row['tool']} depois do formulário: {json.dumps(row['reply'], ensure_ascii=False)}"


def say(box: real_plugin.Box, name: str, text: str, model: str, budget: float, with_reply: bool = False) -> None:
    state = load_state(box, name)
    if with_reply:
        text += last_reply(box, name)
    project = Path(state["project"])
    env = environment(box)
    claude = real_plugin.shutil.which("claude", path=env.get("PATH")) or "claude"
    session = state.get("session")
    argv = [
        claude, "-p", text, "--plugin-dir", str(box.plugin), "--agent", real_plugin.AGENT, "--model", model,
        "--setting-sources", "",
        "--allowedTools", *allowed(box, project), "--output-format", "stream-json", "--verbose",
        "--max-budget-usd", str(budget),
    ]  # fmt: skip
    if session:
        argv += ["--resume", session]
    else:
        session = str(uuid.uuid4())
        argv += ["--session-id", session]
    turn = int(state.get("turns", 0)) + 1
    done = subprocess.run(argv, cwd=project, env=env, capture_output=True, text=True, input="", check=False)
    stream = box.results / f"{name}-turn{turn:02}.jsonl"
    stream.write_text(done.stdout, encoding="utf-8")
    (box.results / f"{name}-turn{turn:02}.stderr").write_text(done.stderr, encoding="utf-8")
    state |= {"session": session, "turns": turn}
    save_state(box, name, state)
    print(f"turno {turn}, saída {done.returncode}, stream {stream}")
    for line in summary(done.stdout):
        print(line)


def summary(stream: str) -> list[str]:
    """Tools chamadas, respostas curtas, negações, texto final, custo e tokens."""
    out: list[str] = []
    for raw in stream.splitlines():
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            servers = [(s.get("name"), s.get("status")) for s in event.get("mcp_servers", [])]
            out.append(f"init: mcp={servers} de fora={real_plugin.foreign_in_init(raw)}")
        elif kind in ("assistant", "user"):
            sub = "  " if event.get("parent_tool_use_id") else ""
            for block in event.get("message", {}).get("content", []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    args = json.dumps(block.get("input"), ensure_ascii=False)
                    out.append(f"{sub}-> {block.get('name', '').replace(SERVER + '__', '')} {args[:300]}")
                elif block.get("type") == "tool_result":
                    content = block.get("content")
                    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                    flag = " [ERRO]" if block.get("is_error") else ""
                    out.append(f"{sub}<-{flag} {text[:400]}")
                elif block.get("type") == "text" and kind == "assistant" and not sub:
                    out.append(f"texto: {block.get('text', '')}")
        elif kind == "result":
            usage = event.get("usage", {})
            out.append(
                f"fim: {event.get('subtype')} custo US$ {event.get('total_cost_usd')} tokens "
                f"in={usage.get('input_tokens')} cache_w={usage.get('cache_creation_input_tokens')} "
                f"cache_r={usage.get('cache_read_input_tokens')} out={usage.get('output_tokens')} "
                f"denials={len(event.get('permission_denials') or [])}"
            )
            for denial in event.get("permission_denials") or []:
                out.append(f"  negado: {json.dumps(denial, ensure_ascii=False)[:300]}")
    return out


def person(box: real_plugin.Box, name: str, tool: str, arguments: Mapping[str, Any], answers: Mapping[str, Any] | None):
    """A pessoa no Claude Code: o mesmo servidor, o form aparece para ela, e ela marca `answers`. Sem eles, recusa."""
    import anyio
    from mcp import Client, StdioServerParameters
    from mcp_types import ElicitResult, Implementation

    from factory.setup.program import command

    state = load_state(box, name)
    project = Path(state["project"])
    env = environment(box) | {"FACTORY_HOME": str(box.factory)}
    server = StdioServerParameters(command=str(command(box.factory)), args=["mcp"], env=env, cwd=str(project))
    forms: list[dict[str, Any]] = []

    async def answer(_: object, params: Any) -> ElicitResult:
        schema = dict(getattr(params, "requested_schema", None) or getattr(params, "requestedSchema", {}) or {})
        defaults = {key: field["default"] for key, field in schema.get("properties", {}).items() if "default" in field}
        forms.append({"message": params.message, "fields": schema.get("properties", {})})
        if answers is None:
            return ElicitResult(action="decline")
        return ElicitResult(action="accept", content=defaults | dict(answers))  # type: ignore[arg-type]

    async def talk() -> Any:
        info = Implementation(name="claude-code", version="1")
        with anyio.fail_after(FORM_SECONDS):
            async with Client(server, elicitation_callback=answer, client_info=info) as client:
                return await client.call_tool(tool, dict(arguments))

    body = anyio.run(talk).structured_content
    log = box.results / f"{name}-person.jsonl"
    with log.open("a", encoding="utf-8") as out:
        row = {"tool": tool, "arguments": arguments, "answers": answers, "forms": forms, "reply": body}
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
    for form in forms:
        print("FORM:\n" + form["message"] + "\ncampos: " + json.dumps(form["fields"], ensure_ascii=False))
    print(json.dumps(body, ensure_ascii=False, indent=1))


def person_git(box: real_plugin.Box, name: str, args: Sequence[str]) -> None:
    """A pessoa no terminal dela, com uma identidade de teste e sem a configuração global."""
    project = Path(load_state(box, name)["project"])
    done = subprocess.run(["git", *args], cwd=project, env=environment(box), capture_output=True, text=True)
    print(done.returncode, done.stdout, done.stderr)


def report(box: real_plugin.Box) -> None:
    """Custo e tokens de cada turno da conversa, e o que mudou na HOME real desde `prepare`.

    Com --resume, o `total_cost_usd` do Claude Code é o da sessão inteira até ali: o custo de uma conversa é o maior.
    """
    sessions: dict[str, float] = {}
    for stream in sorted(box.results.glob("*-turn*.jsonl")):
        usage = real_plugin.usage_of(stream.read_text(encoding="utf-8"))
        name = stream.name.split("-turn")[0]
        sessions[name] = max(sessions.get(name, 0.0), float(usage.get("cost_usd", 0)))
        print(stream.name, usage)
    for name, cost in sessions.items():
        print(f"conversa {name}: US$ {cost:.2f}")
    print(f"conversas: US$ {sum(sessions.values()):.2f}")
    guard = json.loads((box.results / "guard.json").read_text(encoding="utf-8"))
    changed = real_plugin.changed_between(guard, real_plugin.guarded_files(Path.home()))
    print("mudou na HOME real (settings.json, .claude.json, agentic-factory):", changed or "nada")


def main(argv: Sequence[str] | None = None) -> int:
    if os.environ.get(ENABLE) != "1":
        print(f"Pulado: ponha {ENABLE}=1 para rodar. Gasta tokens e rede.")
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, required=True)  # as opções vêm antes do passo
    parser.add_argument("--name")
    parser.add_argument("--kind", default="empty")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--budget", type=float, default=2.0)
    parser.add_argument("--with-reply", action="store_true", help="say: junta o retorno do último form da pessoa")
    parser.add_argument("step", choices=["prepare", "project", "say", "person", "git", "report"])
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    box = box_of(args.root)
    match args.step:
        case "prepare":
            prepare(box)
        case "project":
            make_project(box, args.name, args.kind)
        case "say":
            say(box, args.name, " ".join(args.rest), args.model, args.budget, args.with_reply)
        case "person":
            tool, arguments, *answers = args.rest
            person(box, args.name, tool, json.loads(arguments), json.loads(answers[0]) if answers else None)
        case "git":
            person_git(box, args.name, args.rest)
        case "report":
            report(box)
    return 0


if __name__ == "__main__":
    sys.exit(main())
