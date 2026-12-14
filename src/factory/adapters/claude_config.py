"""Monta a configuração isolada de um agente do Claude Code. Só código decide o que o agente alcança."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import UUID

import yaml

from factory.contracts import AccessKind, AgentRole, AgentTask, LaunchMode, LimitKind, PermanentError

HERE: Final = Path(__file__).resolve().parent
GATE_SCRIPT: Final = HERE.parent / "guards" / "webfetch_gate.py"
PROBE_SCRIPT: Final = HERE / "isolation_probe.sh"

PLUGIN: Final = "factory-agent"  # diferente do plugin da conversa, para um vazamento aparecer na lista
MCP_SERVER: Final = "factory-agent"
EFFORTS: Final = ("low", "medium", "high", "xhigh", "max")
MODELS: Final = ("opus", "sonnet", "haiku")
LIMITS: Final = (LimitKind.LOCAL_PORT,)  # a proteção não deixa um teste abrir porta local

TOOLS: Final[Mapping[str, tuple[str, ...]]] = {
    "read": ("Read",),
    "search": ("Glob", "Grep"),
    "edit": ("Edit", "Write"),
    "shell": ("Bash",),
    "web": ("WebFetch", "WebSearch"),
    "factory": (),  # vem do servidor MCP, e não de --tools
}
_READ_ONLY: Final = frozenset({"read", "search"})
# O resto de team-factory/agents/ são os especialistas. `architect` é um deles; `architect-factory`, não.
_MAIN_AGENTS: Final = frozenset({"architect-factory", *AgentRole})
TOOLS_BY_ROLE: Final[Mapping[AgentRole, frozenset[str]]] = {
    AgentRole.DEVELOPER: frozenset(TOOLS),
    AgentRole.TESTER: frozenset(TOOLS) - {"web"},
    AgentRole.REVIEWER: _READ_ONLY,
    AgentRole.SECURITY: _READ_ONLY | {"shell"},
    AgentRole.DEPLOYER: _READ_ONLY,
    AgentRole.ADVISOR: _READ_ONLY,
}

# Eventos em que o hook do Orca só informa. Fora da lista, de propósito: PreToolUse e PermissionRequest, que podem
# liberar uma ação, e Elicitation e ElicitationResult, que podem responder no lugar da pessoa.
ORCA_EVENTS: Final = (
    "SessionStart",
    "UserPromptSubmit",
    "PostToolUse",
    "PostToolUseFailure",
    "SubagentStart",
    "SubagentStop",
    "Stop",
    "StopFailure",
    "SessionEnd",
)
# A saída vai para /dev/null e o código é sempre 0: mesmo que o script mude, ele não decide nada.
ORCA_HOOK: Final = (
    'h="$HOME/.orca/agent-hooks/claude-hook.sh"; '
    '[ -x "$h" ] && ORCA_HOOK_AGENT_PID=$PPID /bin/sh "$h" >/dev/null 2>&1; exit 0'
)

_SAFE_PATH: Final = re.compile(r"/[\w./+@=-]*")  # sem espaço, aspas ou curinga: o caminho entra em regras e em shell
_STEP_ID: Final = re.compile(r"(?P<run>[\w-]+)/(?P<rest>[\w.-]+(?:/[\w.-]+)*)")
_NAME: Final = re.compile(r"[A-Za-z0-9][\w.-]*")
_MODEL: Final = re.compile(r"[A-Za-z0-9][\w.\[\]-]*")
_HOST: Final = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")


@dataclass(frozen=True, slots=True)
class StepPaths:
    config: Path
    output: Path  # fluxo do modo HEADLESS
    web_log: Path

    @property
    def settings(self) -> Path:
        return self.config / "settings.json"

    @property
    def mcp(self) -> Path:
        return self.config / "mcp.json"

    @property
    def plugin(self) -> Path:
        return self.config / "plugin"

    @property
    def gate(self) -> Path:
        return self.config / "webfetch_gate.py"

    @property
    def probe(self) -> Path:
        return self.plugin / "probe" / "isolation_probe.sh"


def safe_path(path: Path) -> Path:
    resolved = path.resolve()
    if not _SAFE_PATH.fullmatch(str(resolved)):
        raise PermanentError("caminho com espaço ou caractere especial não é aceito")
    return resolved


def step_paths(home: Path, step_id: str, config_dir: Path) -> StepPaths:
    match = _STEP_ID.fullmatch(step_id)
    if match is None or ".." in step_id:
        raise PermanentError("step_id inválido")
    logs = safe_path(home) / "runs" / match["run"] / "logs"
    slug = match["rest"].replace("/", "-")
    return StepPaths(safe_path(config_dir), logs / f"{slug}.jsonl", logs / f"{slug}.webfetch.log")


def check_task(task: AgentTask) -> None:
    """Recusa a entrada errada antes de gravar qualquer coisa."""
    problems = []
    if not set(task.tools) <= TOOLS_BY_ROLE[task.role]:
        problems.append(f"ferramenta que o papel {task.role} não pode ter")
    if task.choice.effort not in EFFORTS:
        problems.append("esforço desconhecido")
    if not _MODEL.fullmatch(task.choice.model):
        problems.append("modelo inválido")
    if (task.mode is LaunchMode.HEADLESS) != (task.output_schema is not None):
        problems.append("schema de saída é obrigatório em HEADLESS e proibido em INTERACTIVE")
    if not task.work_dir.is_dir():
        problems.append("pasta de trabalho não existe")
    if not task.prompt.strip() and not task.resume:
        problems.append("mensagem inicial vazia")
    for extra in task.extra_access:
        if extra.kind in (AccessKind.LOCAL_SERVICE, AccessKind.OTHER):
            problems.append(f"acesso {extra.kind} não pode ser configurado nesta entrega")
        if extra.kind is AccessKind.REGISTRY and not _HOST.fullmatch(extra.target):
            problems.append("endereço de registro inválido")
    try:
        UUID(task.session_id)
    except ValueError:
        problems.append("session_id não é UUID")
    if problems:
        raise PermanentError("; ".join(problems))


def builtin_tools(task: AgentTask) -> tuple[str, ...]:
    names = [name for tool in TOOLS if tool in task.tools for name in TOOLS[tool]]
    if task.skills:
        names.append("Skill")
    if task.role is AgentRole.DEVELOPER:
        names.append("Agent")
    return tuple(names)


def mcp_servers(task: AgentTask) -> frozenset[str]:
    return frozenset({MCP_SERVER}) if "factory" in task.tools else frozenset()


def registries(assets: Path) -> tuple[str, ...]:
    """Fontes de pacote do padrão da factory. Sem o arquivo, nenhum agente abre."""
    try:
        policy = yaml.safe_load((assets / "defaults" / "access.yml").read_text("utf-8"))
        hosts = tuple(policy["allow"]["registries"])
    except (OSError, yaml.YAMLError, KeyError, TypeError) as error:
        raise PermanentError("defaults/access.yml ausente ou ilegível") from error
    if not all(isinstance(host, str) and _HOST.fullmatch(host) for host in hosts):
        raise PermanentError("defaults/access.yml tem registro inválido")
    return hosts


def git_dirs(work_dir: Path) -> tuple[Path, Path]:
    """(pasta git do worktree, pasta git comum). Lê o arquivo .git sem executar git."""
    dot_git = work_dir / ".git"
    if not dot_git.is_file():  # no repositório principal, a proteção de .git também bloquearia o commit
        raise PermanentError("agente com terminal precisa de um worktree próprio")
    own = Path(dot_git.read_text("utf-8").removeprefix("gitdir:").strip())
    if not own.is_absolute() or own.parent.name != "worktrees":
        raise PermanentError("o arquivo .git do worktree não tem o formato esperado")
    return safe_path(own), safe_path(own.parents[1])


def build_settings(task: AgentTask, home: Path, paths: StepPaths, hosts: Sequence[str]) -> dict[str, object]:
    work = safe_path(task.work_dir)
    extra_reads = [Path(e.target) for e in task.extra_access if e.kind is AccessKind.READ_PATH]
    read_only = [paths.plugin, *(safe_path(p) for p in (*task.read_dirs, *extra_reads))]
    shell = "shell" in task.tools

    deny = [
        "Read(~/.ssh/**)",
        "Read(~/.config/**)",
        "Read(~/.claude/**)",
        "Read(~/.claude.json)",
        "Read(~/.zshrc)",
        *(f"Edit(/{work}/{name})" for name in (".claude/**", ".git", ".mcp.json")),
        *(f"Edit(/{path}/**)" for path in read_only),
        "Bash(git push *)",
        "Bash(gh *)",
        "Agent(web-fetch)",
    ]
    allow = [tool for tool in builtin_tools(task) if tool not in ("Read", "Edit", "Write")]
    if "read" in task.tools:
        allow += [f"Read(/{path}/**)" for path in (work, *read_only)]
    if "edit" in task.tools:
        allow.append(f"Edit(/{work}/**)")  # a regra Edit também cobre Write
    allow += [f"mcp__{name}" for name in sorted(mcp_servers(task))]

    deny_read = [safe_path(home)]
    allow_read = [work, *read_only]
    allow_write = [work]
    deny_write = [*read_only, safe_path(home), work / ".claude", work / ".mcp.json", work / ".git"]
    if shell:
        own, common = git_dirs(work)
        deny_read.append(common.parent)  # a cópia principal do projeto; só o .git dela é liberado
        allow_read += [common, safe_path(home / "tools" / "uv")]  # o uv da raiz é o primeiro do PATH
        if task.role is AgentRole.DEVELOPER:  # só ele faz commit
            allow_write.append(common)
            deny_write += [common / name for name in ("hooks", "config", "info")]
            deny_write += [own / name for name in ("config.worktree", "gitdir", "commondir")]
        else:
            deny_write.append(common)

    domains = [*hosts, *(e.target for e in task.extra_access if e.kind is AccessKind.REGISTRY)] if shell else []
    hooks: dict[str, object] = {
        event: [{"hooks": [{"type": "command", "command": ORCA_HOOK, "timeout": 10}]}] for event in ORCA_EVENTS
    }
    gate = shlex.join([sys.executable, "-I", str(paths.gate), str(paths.web_log)])
    hooks["PreToolUse"] = [
        {
            "matcher": "WebFetch",
            "hooks": [{"type": "command", "command": gate, "timeout": 15, "onFailure": "block"}],
        }
    ]
    return {
        "permissions": {
            "defaultMode": "dontAsk",
            "disableBypassPermissionsMode": "disable",
            "denyInsteadOfPrompting": True,
            "additionalDirectories": [str(path) for path in read_only],
            "allow": allow,
            "deny": deny,
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {
                # Sem permissions.blockReadsOutsideWorkingDirectories: com ela, a negação da pasta da factory vence a
                # liberação de uma subpasta, e o agente perde o plugin e a própria pasta de trabalho. --restricted já
                # prende as ferramentas de arquivo, e estas raízes prendem o terminal.
                "denyRead": ["~/", "/Users", "/Volumes", *(str(path) for path in deny_read)],
                "allowRead": [str(path) for path in allow_read],
                "allowWrite": [str(path) for path in allow_write],
                "denyWrite": [str(path) for path in deny_write],
            },
            "network": {
                "allowedDomains": domains,
                "strictAllowlist": True,
                "deniedDomains": [],
                "allowUnixSockets": [],
            },
            "credentials": {
                "preset": "standard",
                "files": [{"path": "~/.config/gh", "mode": "deny"}],
                "envVars": [
                    {"name": name, "mode": "deny"}
                    for name in ("GITHUB_TOKEN", "GH_TOKEN", "ORCA_AGENT_HOOK_TOKEN", "ORCA_AGENT_LAUNCH_TOKEN")
                ],
            },
        },
        "claudeMdExcludes": [f"{Path.home()}/.claude/**"],
        "hooks": hooks,
    }


def base_env() -> dict[str, str]:
    """Ambiente montado do zero. HOME e USER existem porque o login do harness depende deles."""
    tool_dirs = [str(Path(found).parent) for name in ("uv", "git") if (found := shutil.which(name))]
    env = {
        "HOME": str(Path.home()),
        "USER": getpass.getuser(),
        "LOGNAME": getpass.getuser(),
        "SHELL": "/bin/zsh",
        "LANG": "en_US.UTF-8",
        "TERM": "xterm-256color",
        "PATH": ":".join(dict.fromkeys([*tool_dirs, "/usr/bin", "/bin", "/usr/sbin", "/sbin"])),
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY": "1",
        "DISABLE_AUTOUPDATER": "1",
    }
    if config_dir := os.environ.get("CLAUDE_CONFIG_DIR"):
        env["CLAUDE_CONFIG_DIR"] = config_dir  # o login da pessoa fica nessa pasta
    return env


def build_env(task: AgentTask) -> dict[str, str]:
    identity = task.role.value
    email = f"{identity}@factory.local"
    env = base_env() | {
        "XDG_CONFIG_HOME": "/var/empty",  # sem isto o git avisa, a cada comando, que não lê a pasta da pessoa
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": identity,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": identity,
        "GIT_COMMITTER_EMAIL": email,
        "GIT_OPTIONAL_LOCKS": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        # No worktree, para não abrir outra pasta de escrita. O uv põe um .gitignore com "*" aqui e em .venv.
        # Sem UV_NO_BUILD: com ela, nem o próprio projeto instala (D26).
        "UV_CACHE_DIR": f"{safe_path(task.work_dir)}/.uv-cache",
        "UV_PYTHON_PREFERENCE": "only-system",
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",  # turno encerrado quer dizer trabalho encerrado
        "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",  # a factory acha o terminal pelo título
        "ENABLE_TOOL_SEARCH": "false",
    }
    if task.role is not AgentRole.DEVELOPER:
        env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"  # quem avalia não segue instrução escrita por quem é avaliado
    return env


def _asset_files(assets: Path, task: AgentTask) -> dict[str, bytes]:
    """Plugin da etapa. Só o developer-factory chama especialistas, e as skills de cada um vão junto."""
    files: dict[str, bytes] = {}
    skills = dict.fromkeys(task.skills)
    if task.role is AgentRole.DEVELOPER:
        for file in sorted((assets / "team-factory" / "agents").glob("*.md")):
            if file.stem not in _MAIN_AGENTS:
                files[f"plugin/agents/{file.name}"], needed = _specialist(file, task)
                skills |= dict.fromkeys(needed)
    for skill in skills:
        files |= _skill_files(assets, skill)
    return files


def _skill_files(assets: Path, skill: str) -> dict[str, bytes]:
    source = assets / "team-factory" / "skills" / skill
    if not _NAME.fullmatch(skill) or not (source / "SKILL.md").is_file():
        raise PermanentError(f"skill não encontrada: {skill[:80]}")
    return {
        f"plugin/skills/{skill}/{relative}": file.read_bytes()
        for file in sorted(source.rglob("*"))
        if file.is_file()
        and (relative := file.relative_to(source)).parts[0] != "evals"
        and "__pycache__" not in relative.parts
    }


def _specialist(file: Path, task: AgentTask) -> tuple[bytes, list[str]]:
    """Troca os nomes neutros de ferramentas pelos do Claude Code. O especialista nunca pode mais que quem o chama."""
    try:
        _, header, body = file.read_text("utf-8").split("---\n", 2)
        fields = yaml.safe_load(header)
        tools = [name for tool in fields["tools"] if tool in task.tools for name in TOOLS[tool]]
        skills = [str(skill) for skill in fields.get("skills") or []]
    except (ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError) as error:
        raise PermanentError(f"especialista fora do formato: {file.name}") from error
    if not tools:
        raise PermanentError(f"especialista sem ferramentas: {file.name}")
    header = yaml.safe_dump({**fields, "tools": tools}, allow_unicode=True, sort_keys=False)
    return f"---\n{header}---\n{body}".encode(), skills


def _dump(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def config_files(
    task: AgentTask, home: Path, assets: Path, mcp_argv: Sequence[str], paths: StepPaths
) -> dict[str, bytes]:
    if not GATE_SCRIPT.is_file():
        raise PermanentError("o verificador de sites (guards/webfetch_gate.py) não existe")
    servers: dict[str, object] = {}
    for name in mcp_servers(task):
        command, *args = [*mcp_argv, task.step_id]
        servers[name] = {"command": command, "args": args, "env": {"FACTORY_HOME": str(safe_path(home))}}
    return {
        "settings.json": _dump(build_settings(task, home, paths, registries(assets))),
        "mcp.json": _dump({"mcpServers": servers}),
        "webfetch_gate.py": GATE_SCRIPT.read_bytes(),
        "plugin/.claude-plugin/plugin.json": _dump({"name": PLUGIN, "version": "1.0.0", "description": "factory"}),
        "plugin/probe/isolation_probe.sh": PROBE_SCRIPT.read_bytes(),
        **_asset_files(assets, task),
    }


def config_hash(files: Mapping[str, bytes], env: Mapping[str, str]) -> str:
    digest = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}
    return hashlib.sha256(_dump({"files": digest, "env": dict(env)})).hexdigest()


def read_config_hash(config: Path, env: Mapping[str, str]) -> str:
    """Recalcula o hash a partir do disco, para saber se a configuração mudou depois de gravada."""
    names = [p for p in (config / "plugin").rglob("*") if p.is_file()]
    names += [p for p in config.iterdir() if p.name in ("settings.json", "mcp.json", "webfetch_gate.py")]
    return config_hash({str(p.relative_to(config)): p.read_bytes() for p in names}, env)


def write_config(config: Path, files: Mapping[str, bytes]) -> None:
    """Deixa a pasta igual a files. Arquivo já certo não é tocado: um agente pode estar usando."""
    config.mkdir(parents=True, exist_ok=True, mode=0o700)
    plugin = config / "plugin"
    for old in [p for p in plugin.rglob("*") if p.is_file()] if plugin.is_dir() else []:
        if str(old.relative_to(config)) not in files:
            old.unlink()
    for name, content in files.items():
        target = config / name
        if target.is_file() and target.read_bytes() == content:
            continue
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = target.with_name(f".{target.name}.tmp")
        temporary.write_bytes(content)
        temporary.chmod(0o600)
        temporary.replace(target)


def config_argv(claude: str, task: AgentTask, paths: StepPaths) -> list[str]:
    """Opções que formam a proteção. O agente e o teste de fuga usam exatamente as mesmas."""
    return [
        claude,
        "--restricted",  # ignora as configurações da pessoa e do projeto
        "--strict-mcp-config",
        f"--mcp-config={paths.mcp}",
        f"--settings={paths.settings}",
        f"--plugin-dir={paths.plugin}",
        f"--tools={','.join(builtin_tools(task))}",
        "--permission-mode=dontAsk",
    ]
