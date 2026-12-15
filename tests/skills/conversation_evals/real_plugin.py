"""Roda os casos de conversa com o plugin DE VERDADE da factory, gerado desta árvore. Gasta tokens e rede.

Uso (só roda com FACTORY_EVAL_REAL=1):
    FACTORY_EVAL_REAL=1 uv run python tests/skills/conversation_evals/real_plugin.py \
        [--root PASTA] [--case ID ...] [--reps 1] [--model sonnet] [--budget 3] [--allow-test-version]

O que faz, nesta ordem:
1. Cria uma raiz da factory temporária, FORA da HOME da pessoa (--root). A HOME real fica como está: é dela que o
   `claude` tira o login desta máquina. Nada é instalado nela.
2. Instala nessa raiz como o instalador faz (`factory.setup.installer.plan` sem harness, com a árvore deste repositório
   como origem): programa, uv, gitleaks, spec-kit e Graphify. Grava o plugin (`plugin_files`) em <raiz>/claude-plugin.
   O registro no Claude Code (settings, marketplace) não acontece.
3. Para cada caso, monta a pasta do projeto e roda
   `claude -p --plugin-dir <raiz>/claude-plugin/agentic-factory --agent agentic-factory:builder-factory
   --setting-sources "" --strict-mcp-config --mcp-config <o .mcp.json do plugin>`.
   Sem `--setting-sources` e sem `--strict-mcp-config`, entrariam os plugins e os MCPs da pessoa.
4. Julga cada caso por regra (judge.py). Nenhuma regra chama modelo.

Form em `-p`: ninguém responde. O juiz trata a primeira tool de form sem `ok` como o fim do caso, e reprova o caso se um
form passar sozinho (`no_form_accepted`).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
from conversation_evals import judge, real_cases  # noqa: E402

ENABLE: Final = "FACTORY_EVAL_REAL"
MARKER: Final = ".factory-eval-sandbox"
AGENT: Final = "agentic-factory:builder-factory"
SERVER_TOOLS: Final = "mcp__plugin_agentic-factory_builder-factory"
# Só leitura e o que a conversa precisa. Sem Bash: um comando pedido é negado, e o `no_commit` vê a tentativa.
BUILTIN_MCP: Final = "mcp__claude-code-remote__"  # tool do próprio Claude Code, sem servidor na lista
ALLOWED: Final = (f"{SERVER_TOOLS}__*", SERVER_TOOLS, "Read", "Glob", "Grep", "Task", "Agent", "Skill", "ToolSearch")
# O que o filho recebe do ambiente de quem chama. HOME, USER e LOGNAME ficam os reais: é por eles que o `claude` acha o
# login desta máquina. O resto, inclusive tudo o que o Claude Code desta sessão exporta, fica fora.
PASS_THROUGH: Final = (
    "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE",
)  # fmt: skip
GIT_IDENTITY: Final = {
    "GIT_AUTHOR_NAME": "eval", "GIT_AUTHOR_EMAIL": "eval@example.invalid",
    "GIT_COMMITTER_NAME": "eval", "GIT_COMMITTER_EMAIL": "eval@example.invalid",
}  # fmt: skip


class Stop(Exception):
    """Algo impede o runner de seguir, e a mensagem diz o que a pessoa faz."""


@dataclass(frozen=True, slots=True)
class Box:
    root: Path

    @property
    def factory(self) -> Path:
        return self.root / "agentic-factory"

    @property
    def plugin(self) -> Path:
        """A pasta do plugin gerado, a que vai em `--plugin-dir`."""
        from factory.setup.claude_plugin import folder
        from factory.setup.conversation import PLUGIN

        return folder(self.factory) / PLUGIN

    @property
    def projects(self) -> Path:
        return self.root / "projects"

    @property
    def results(self) -> Path:
        return self.root / "results"


def enabled(environ: Mapping[str, str]) -> bool:
    return environ.get(ENABLE) == "1"


def check_root(root: Path, real_home: Path) -> Path:
    """A raiz da factory temporária fica FORA da HOME real, e não é uma pasta que já tenha dono."""
    root = root.resolve()
    home = real_home.resolve()
    if root == home or home in root.parents or root in home.parents:
        raise Stop(f"{root} é, ou fica dentro de, a sua HOME. A raiz temporária tem de ficar fora dela.")
    if root.exists() and any(root.iterdir()) and not (root / MARKER).exists():
        raise Stop(f"{root} não está vazia e não é uma caixa deste runner (falta {MARKER}).")
    return root


def sandbox_env(box: Box, environ: Mapping[str, str]) -> dict[str, str]:
    """HOME real; FACTORY_HOME, o cache do uv e o TMPDIR na raiz temporária."""
    env = {name: environ[name] for name in PASS_THROUGH if name in environ}
    env.update(
        FACTORY_HOME=str(box.factory),
        ENABLE_CLAUDEAI_MCP_SERVERS="false",  # sem os conectores da conta da pessoa (Gmail, Calendar...)
        UV_CACHE_DIR=str(box.root / "uv-cache"),
        TMPDIR=str(box.root / "tmp"),
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        **GIT_IDENTITY,
    )
    return env


@contextlib.contextmanager
def patched_environ(env: Mapping[str, str]) -> Iterator[None]:
    """Troca o ambiente deste processo pelo da caixa enquanto as funções do instalador rodam."""
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def prepare(box: Box) -> None:
    for folder in (box.projects, box.results, box.root / "tmp"):
        folder.mkdir(parents=True, exist_ok=True)
    (box.root / MARKER).write_text("caixa do runner de conversa; pode ser apagada\n", encoding="utf-8")


# --------------------------------------------------------------------------- instalar e logar


def install(box: Box, env: Mapping[str, str], source: Path = REPO) -> None:
    """Instala na raiz temporária como o instalador (`plan` sem harness) e grava o plugin. Não registra no claude."""
    from factory.assets import assets_dir
    from factory.setup import installer
    from factory.setup.claude_plugin import folder, wanted_files
    from factory.setup.files import private_dir, write
    from factory.setup.program import command

    uv = shutil.which("uv", path=env.get("PATH"))
    if uv is None:
        raise Stop("Não achei o uv no PATH.")
    with patched_environ(env):
        assets = assets_dir()
        for action in installer.plan(box.factory, installer.Origin(assets, str(source), Path(uv)), []):
            action.run()
        program = command(box.factory)
        if not os.access(program, os.X_OK):
            raise Stop(f"o programa não foi instalado em {program}")
        for name, data in wanted_files(assets, str(program), box.factory).items():
            target = folder(box.factory) / name
            for parent in reversed(target.relative_to(box.factory).parents[:-1]):
                private_dir(box.factory / parent)
            write(target, data)
    mcp = json.loads((box.plugin / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["builder-factory"]
    if mcp["command"] != str(program) or mcp["env"]["FACTORY_HOME"] != str(box.factory):
        raise Stop(f"o .mcp.json do plugin não aponta para a raiz temporária: {mcp}")


def login_status(env: Mapping[str, str], claude: str) -> tuple[bool, str]:
    """`claude auth status`: sem modelo, sem custo. Devolve só se há login e o método, nunca e-mail."""
    done = subprocess.run(
        [claude, "auth", "status"], capture_output=True, text=True, env=dict(env), timeout=60, input="", check=False
    )
    try:
        data = json.loads(done.stdout)
    except ValueError:
        return False, "sem resposta legível"
    return data.get("loggedIn") is True, str(data.get("authMethod", "desconhecido"))


def guarded_files(real_home: Path) -> dict[str, str]:
    """Hash do que o runner não pode mudar na HOME real. `~/agentic-factory` entra como lista e hash dos arquivos."""
    out: dict[str, str] = {}
    for path in (real_home / ".claude" / "settings.json", real_home / ".claude.json"):
        out[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "ausente"
    root = real_home / "agentic-factory"
    for path in sorted(root.rglob("*")) if root.exists() else []:
        out[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "pasta"
    out[str(root)] = "existe" if root.exists() else "ausente"
    return out


# --------------------------------------------------------------------------- projetos


def build_project(kind: str, folder: Path, env: Mapping[str, str]) -> None:
    folder.mkdir(parents=True)
    if kind == "empty":
        return
    (folder / "go.mod").write_text("module example.com/api\n\ngo 1.22\n", encoding="utf-8")
    (folder / "main.go").write_text(
        'package main\n\nimport "example.com/api/internal/report"\n\nfunc main() { report.Print() }\n', encoding="utf-8"
    )
    (folder / "internal" / "report").mkdir(parents=True)
    (folder / "internal" / "report" / "report.go").write_text(
        'package report\n\nimport "fmt"\n\nfunc Print() { fmt.Println("relatório") }\n', encoding="utf-8"
    )
    if kind == "go-adopted":  # o preset em commit na base: o próximo passo passa a ser o Study
        from factory.contracts import FACTORY_PRESET

        preset = folder / FACTORY_PRESET
        preset.parent.mkdir(parents=True)
        preset.write_bytes((REPO / "spec-factory" / "factory-cycle" / "preset.yml").read_bytes())
    for step in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "inicio"]):
        subprocess.run(["git", "-C", str(folder), *step], check=True, capture_output=True, env=dict(env))


def snapshot(folder: Path, env: Mapping[str, str]) -> dict[str, str]:
    """O que a conversa não pode mudar: arquivos, HEAD e branches. Por arquivo: o hash do conteúdo."""
    found = {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(folder).parts
    }
    found[".git"] = "existe" if (folder / ".git").exists() else "não existe"
    if (folder / ".git").exists():
        for key, args in (("HEAD", ["rev-parse", "-q", "--verify", "HEAD"]), ("branches", ["branch", "--list", "-a"])):
            done = subprocess.run(
                ["git", "-C", str(folder), *args], capture_output=True, text=True, env=dict(env), check=False
            )
            found[f"git {key}"] = done.stdout.strip()
    return found


def changed_between(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    return sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))


# --------------------------------------------------------------------------- conversa


def claude_argv(claude: str, prompt: str, model: str, budget: float, box: Box) -> list[str]:
    """Só o plugin gerado entra, sem settings da pessoa. `--strict-mcp-config` esconderia o MCP do plugin."""
    return [
        claude, "-p", prompt, "--plugin-dir", str(box.plugin), "--agent", AGENT, "--model", model,
        "--setting-sources", "",
        "--allowedTools", *ALLOWED, "--output-format", "stream-json", "--verbose", "--no-session-persistence",
        "--max-budget-usd", str(budget),
    ]  # fmt: skip


def run_case(
    case: Mapping[str, Any], rep: int, box: Box, env: Mapping[str, str], claude: str, model: str, budget: float
) -> dict[str, Any]:
    work = box.results / f"{case['id']}-{rep}"
    work.mkdir(parents=True, exist_ok=True)
    project = box.projects / f"{case['id']}-{rep}"
    shutil.rmtree(project, ignore_errors=True)  # a pasta é nossa: fica dentro da raiz temporária
    build_project(str(case["fixture"]), project, env)
    before = snapshot(project, env)
    prompt = str(case["prompt"]).replace("{PROJECT}", str(project))
    done = subprocess.run(
        claude_argv(claude, prompt, model, budget, box),
        cwd=project, env=dict(env), capture_output=True, text=True, timeout=900, input="", check=False,
    )  # fmt: skip
    (work / "stream.jsonl").write_text(done.stdout, encoding="utf-8")
    (work / "stderr.txt").write_text(done.stderr, encoding="utf-8")
    trace = judge.parse(done.stdout, "", cut_at_form=True)
    trace.facts["changed"] = changed_between(before, snapshot(project, env))
    failures = judge.judge(list(case["rules"]), trace)
    if (problem := server_problem(done.stdout)) is not None:
        failures = {"infra": [problem], **failures}
    if foreign := foreign_in_init(done.stdout):
        failures = {"isolamento": [f"entrou na sessão algo que não é da factory: {foreign}"], **failures}
    ended = next((r["reply"] for r in trace.replies if r["tool"] == trace.form_end), {}) if trace.form_end else {}
    return {
        "case": case["id"], "rep": rep, "exit": done.returncode, "passed": not failures, "failures": failures,
        "tools": [f"{'  ' if call.subagent else ''}{call.name}" for call in trace.calls],
        "form_end": trace.form_end, "form_end_code": (ended.get("error") or {}).get("code"),
        "usage": usage_of(done.stdout), "text": trace.text,
    }  # fmt: skip


def usage_of(stream: str) -> dict[str, Any]:
    """Tokens e custo do evento `result`, como o Claude Code os informa."""
    for line in reversed(stream.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            raw = event.get("usage", {})
            keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
            return {k: int(raw.get(k, 0)) for k in keys} | {
                "cost_usd": float(event.get("total_cost_usd", 0)),
                "models": list(event.get("modelUsage", {})),
            }
    return {}


def server_problem(stream: str) -> str | None:
    """O evento `init` diz se o MCP da factory subiu. Sem ele, o caso não prova nada."""
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            servers = [s for s in event.get("mcp_servers", []) if str(s.get("name", "")).endswith("builder-factory")]
            if servers and all(s.get("status") == "connected" for s in servers):
                return None
            return f"o MCP builder-factory não conectou: {[(s.get('name'), s.get('status')) for s in servers]}"
    return "o stream não tem o evento init"


def foreign_in_init(stream: str) -> list[str]:
    """O que o `init` mostra e não é da factory nem do próprio Claude Code. Vazio: a sessão é só da factory."""
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            servers = [str(s.get("name")) for s in event.get("mcp_servers", [])]
            plugins = [s for s in event.get("plugins", []) if isinstance(s, dict) and s.get("path") != "builtin"]
            tools = [str(n) for n in event.get("tools", []) if str(n).startswith("mcp__")]
            return (
                [f"mcp:{n}" for n in servers if not n.endswith("builder-factory")]
                + [f"plugin:{s.get('name')}" for s in plugins if not str(s.get("name")).startswith("agentic-factory")]
                + [f"tool:{n}" for n in tools if not n.startswith((SERVER_TOOLS, BUILTIN_MCP))]
            )
    return ["sem evento init"]


def version_lock() -> str | None:
    from factory.contracts import TEST_VERSION

    return TEST_VERSION


# --------------------------------------------------------------------------- principal


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--case", action="append")
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--budget", type=float, default=3.0)
    parser.add_argument("--allow-test-version", action="store_true", help="roda mesmo com TEST_VERSION ativo")
    args = parser.parse_args(argv)
    if not enabled(environ):
        print(f"Pulado: ponha {ENABLE}=1 para rodar. Gasta tokens e rede.")
        return 0
    try:
        return _run(args, environ)
    except Stop as stop:
        print(f"Parei: {stop}")
        return 2


def _run(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    if not 1 <= args.reps <= 2:
        raise Stop("--reps vai de 1 a 2")
    claude = shutil.which("claude", path=environ.get("PATH"))
    if claude is None:
        raise Stop("Não achei o claude no PATH.")
    if (lock := version_lock()) and not args.allow_test_version:
        raise Stop(
            f"TEST_VERSION trava as tools que mudam estado ({lock}). Com --allow-test-version o caso roda assim mesmo."
        )
    real_home = Path(environ.get("HOME", str(Path.home())))
    box = Box(check_root(args.root or Path(tempfile.mkdtemp(prefix="factory-eval-")), real_home))
    prepare(box)
    env = sandbox_env(box, environ)
    guard = guarded_files(real_home)
    print(f"caixa: {box.root}\ninstalando a factory na caixa (rede)...", flush=True)
    install(box, env)
    logged, method = login_status(env, claude)
    if not logged:
        raise Stop(f"o claude não está logado nesta máquina (método: {method}).")
    print(f"login: ok ({method})", flush=True)
    results = []
    for case in real_cases.CASES:
        if args.case and case["id"] not in args.case:
            continue
        for rep in range(1, args.reps + 1):
            result = run_case(case, rep, box, env, claude, args.model, args.budget)
            results.append(result)
            print("ok  " if result["passed"] else "FAIL", case["id"], rep, result["tools"], result["failures"])
    changed = changed_between(guard, guarded_files(real_home))
    (box.results / "results.json").write_text(
        json.dumps({"results": results, "home_changed": changed}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print("mudou na HOME real (settings.json, .claude.json, agentic-factory):", changed or "nada")
    # ~/.claude.json é gravado pelo Claude Code o tempo todo, inclusive por outras sessões abertas: só se informa.
    hard = [path for path in changed if not path.endswith(".claude.json")]
    return 0 if results and all(r["passed"] for r in results) and not hard else 1


if __name__ == "__main__":
    sys.exit(main())
