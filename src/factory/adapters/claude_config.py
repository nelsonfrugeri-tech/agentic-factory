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

from factory.contracts import AccessKind, AgentRole, AgentTask, LaunchMode, LimitKind, PermanentError, Toolchain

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
# O resto de team-factory/agents/ são os especialistas. `architect` é um deles; as personas da conversa, não.
_MAIN_AGENTS: Final = frozenset({"builder-factory", "architect-factory", *AgentRole})
TOOLS_BY_ROLE: Final[Mapping[AgentRole, frozenset[str]]] = {
    AgentRole.DEVELOPER: frozenset(TOOLS),
    AgentRole.TESTER: frozenset(TOOLS) - {"web"},
    AgentRole.REVIEWER: _READ_ONLY,
    AgentRole.SECURITY: _READ_ONLY | {"shell"},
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

# O que fica na raiz da pasta da factory, menos `cache`: cada etapa recebe só a sua pasta lá dentro.
# É a lista `_KNOWN` de setup/state.py, que este módulo não pode importar; um teste confere as duas.
FACTORY_ITEMS: Final = (
    "install.json",
    "program",
    "python",
    "tools",
    "backups",
    "secrets",
    "setup",
    "claude-plugin",
    "runs",
    "deliveries",
    "mirrors",
    "maps",  # o mapa de cada projeto (setup/study.py): nenhum agente escreve nele
    "factory.db",
    "factory.db-wal",
    "factory.db-shm",
)
# O sandbox não deixa ler estas raízes; um programa instalado nelas não roda, e a pasta dele não entra no PATH.
_UNREACHABLE: Final = (Path("/Users"), Path("/Volumes"), Path.home())
# Num worktree, o Claude Code abre sozinho o .git comum para escrita. Só negação restringe o developer: estes nomes
# do .git comum, mais o que já existe ao lado do caminho dele (outras branches, outros worktrees). Cada um vale também
# com `.lock`, o arquivo que o git cria antes de trocar o original.
_GIT_ROOT: Final = (
    "HEAD",
    "index",
    "packed-refs",
    "config",
    "config.worktree",
    "commondir",
    "hooks",
    "info",
    "description",
    "shallow",
    "modules",
    "reftable",
    "remotes",
    "branches",
    "rr-cache",
    "sequencer",
    "rebase-merge",
    "rebase-apply",
    "gc.pid",
    "gc.log",
    "ORIG_HEAD",
    "FETCH_HEAD",
    "MERGE_HEAD",
    "MERGE_MSG",
    "MERGE_MODE",
    "MERGE_RR",
    "MERGE_AUTOSTASH",
    "AUTO_MERGE",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "REBASE_HEAD",
    "BISECT_LOG",
    "BISECT_START",
    "BISECT_TERMS",
    "BISECT_EXPECTED_REV",
    "BISECT_NAMES",
    "BISECT_ANCESTORS_OK",
    "BISECT_RUN",
    "COMMIT_EDITMSG",
    "SQUASH_MSG",
    "TAG_EDITMSG",
    "NOTES_MERGE_PARTIAL",
    "NOTES_MERGE_REF",
    "NOTES_MERGE_WORKTREE",
)
_GIT_BELOW: Final[Mapping[str, tuple[str, ...]]] = {
    "refs": ("tags", "remotes", "stash", "notes", "replace", "bisect", "rewritten", "prefetch", "original"),
    "logs": ("HEAD",),
    "logs/refs": ("stash",),
}
# O que o git do agente faria sozinho no .git comum: arrumar objetos e refs, e o rerere. Tudo isso é da pessoa.
_GIT_CONFIG: Final = (("maintenance.auto", "false"), ("gc.auto", "0"), ("rerere.enabled", "false"))
_ENV_NAME: Final = re.compile(r"[A-Z_][A-Z0-9_]*")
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


def check_task(task: AgentTask, home: Path) -> None:
    """Recusa a entrada errada antes de gravar qualquer coisa."""
    problems = _toolchain_problems(task.toolchain, home) if task.toolchain else []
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


def _toolchain_problems(tools: Toolchain, home: Path) -> list[str]:
    problems = []
    if not all(_NAME.fullmatch(name) for name in tools.programs):
        problems.append("programa precisa ser um nome, sem caminho")
    if not all(_ENV_NAME.fullmatch(name) and "\0" not in value for name, value in tools.env.items()):
        problems.append("variável de ambiente inválida")
    caches = safe_path(home) / "cache"
    if not all(safe_path(path).is_relative_to(caches) for path in (tools.cache, *tools.deps)):
        problems.append("cache e dependências ficam só na pasta cache da factory")
    return problems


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


DEVELOPER_GIT: Final = ("objects", "refs/heads/factory", "logs/refs/heads/factory")


def run_of(step_id: str) -> str:
    match = _STEP_ID.fullmatch(step_id)
    if match is None:
        raise PermanentError("step_id inválido")
    return match["run"]


def git_denials(common: Path, own: Path, run: str) -> list[Path]:
    """O que o developer não escreve no .git comum. Sobra para ele: o próprio worktree, os objetos soltos, a branch
    `factory/<run>` com a trava dela e o histórico dessa branch.

    A lista nasce do que existe agora, inclusive o que só está em packed-refs: um arquivo solto com o mesmo nome
    passaria por cima da branch empacotada. O que for criado depois que o agente abriu não entra até a próxima abertura.
    """
    branch = Path("refs/heads/factory") / run
    keep = {Path("objects"), Path("worktrees") / own.name, branch, branch.with_name(f"{run}.lock")}
    keep.add(Path("logs") / branch)
    path_to_keep = {parent for kept in keep for parent in kept.parents} | keep
    names: dict[Path, set[str]] = {Path("."): set(_GIT_ROOT)}
    names |= {Path(level): set(found) for level, found in _GIT_BELOW.items()}
    for level in {parent for kept in keep for parent in kept.parents}:
        names.setdefault(level, set()).update(_children(common / level))
    for ref in _packed(common):
        parts = Path(ref).parts
        for depth in range(1, len(parts)):
            names.setdefault(Path(*parts[:depth]), set()).add(parts[depth])
    denied = {common / "objects/info", common / "objects/pack"}
    for level, found in names.items():
        if level in path_to_keep and level not in keep:
            denied |= {
                common / level / f"{name}{end}"
                for name in found
                if level / name not in path_to_keep
                for end in ("", ".lock")
            }
    return sorted(denied)


def ensure_branch_folder(work: Path) -> None:
    """Cria `refs/heads/factory` se o git da pessoa a apagou ao empacotar as refs.

    Negar a branch de outro run também impede o agente de criar a pasta acima dela, e sem a pasta o commit falha.
    """
    _, common = git_dirs(work)
    if (common / "reftable").exists():
        raise PermanentError("o repositório guarda as branches no formato reftable, que o developer não consegue usar")
    folder = common / "refs/heads/factory"
    if folder.exists() and not folder.is_dir():
        raise PermanentError("há uma branch chamada `factory`, e o Git não aceita `factory/<run>` junto com ela")
    folder.mkdir(exist_ok=True)


def _children(folder: Path) -> list[str]:
    try:
        return [name for name in os.listdir(folder) if not name.endswith(".lock")]
    except OSError:
        return []


def _packed(common: Path) -> list[str]:
    try:
        lines = (common / "packed-refs").read_text("utf-8", "replace").splitlines()
    except OSError:
        return []
    return [line.split(" ", 1)[1] for line in lines if line[:1] not in ("#", "^") and " " in line]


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

    factory = safe_path(home)
    deny_read = [factory]
    allow_read = [work, *read_only]
    allow_write = [work]
    # A raiz não entra: só allowWrite abre escrita, e uma negação nela venceria a pasta de cache da etapa.
    deny_write = [*read_only, *(factory / name for name in FACTORY_ITEMS)]
    deny_write += [work / ".claude", work / ".mcp.json", work / ".git"]
    if task.toolchain is not None:
        deps = [safe_path(path) for path in task.toolchain.deps]
        cache = safe_path(task.toolchain.cache)
        allow_read += [cache, *deps]
        allow_write.append(cache)
        deny_write += deps
    if shell:
        own, common = git_dirs(work)
        deny_read.append(common.parent)  # a cópia principal do projeto; só o .git dela é liberado
        allow_read += [common, factory / "tools" / "uv"]  # o uv da raiz é o primeiro do PATH
        if task.role is AgentRole.DEVELOPER:  # só ele faz commit, e só na branch do run
            allow_write += [own, *(common / name for name in DEVELOPER_GIT)]
            deny_write += [own / name for name in ("config.worktree", "gitdir", "commondir")]
            deny_write += git_denials(common, own, run_of(task.step_id))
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


def base_env(programs: Sequence[str] = ("uv", "git"), reopened: Sequence[Path] = ()) -> dict[str, str]:
    """Ambiente montado do zero. HOME e USER existem porque o login do harness depende deles.

    O PATH tem só a pasta de cada programa pedido, e o sistema. Programa ausente, ou numa pasta que o sandbox não deixa
    ler, fica de fora sem impedir a abertura: o comando que precisar dele falha, e isso aparece no resultado.
    """
    found = [Path(place) for name in programs if (place := shutil.which(name))]
    usable = [str(path.parent) for path in found if path.parent in reopened or not _unreachable(path)]
    env = {
        "HOME": str(Path.home()),
        "USER": getpass.getuser(),
        "LOGNAME": getpass.getuser(),
        "SHELL": "/bin/zsh",
        "LANG": "en_US.UTF-8",
        "TERM": "xterm-256color",
        "PATH": ":".join(dict.fromkeys([*usable, "/usr/bin", "/bin", "/usr/sbin", "/sbin"])),
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY": "1",
        "DISABLE_AUTOUPDATER": "1",
    }
    if config_dir := os.environ.get("CLAUDE_CONFIG_DIR"):
        env["CLAUDE_CONFIG_DIR"] = config_dir  # o login da pessoa fica nessa pasta
    return env


def _unreachable(program: Path) -> bool:
    """O programa, ou o arquivo para onde ele aponta, fica onde o sandbox não deixa ler."""
    return any(path.is_relative_to(root) for path in (program, program.resolve()) for root in _UNREACHABLE)


def build_env(task: AgentTask, home: Path) -> dict[str, str]:
    identity = task.role.value
    email = f"{identity}@factory.local"
    tools = task.toolchain
    programs = ("git", *tools.programs) if tools else ("uv", "git")
    env = base_env(programs, (safe_path(home) / "tools" / "uv",)) | {
        "XDG_CONFIG_HOME": "/var/empty",  # sem isto o git avisa, a cada comando, que não lê a pasta da pessoa
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": identity,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": identity,
        "GIT_COMMITTER_EMAIL": email,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_COUNT": str(len(_GIT_CONFIG)),
        **{f"GIT_CONFIG_KEY_{n}": key for n, (key, _) in enumerate(_GIT_CONFIG)},
        **{f"GIT_CONFIG_VALUE_{n}": value for n, (_, value) in enumerate(_GIT_CONFIG)},
        "PYTHONDONTWRITEBYTECODE": "1",
        "UV_PYTHON_PREFERENCE": "only-system",
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",  # turno encerrado quer dizer trabalho encerrado
        "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",  # a factory acha o terminal pelo título
        "ENABLE_TOOL_SEARCH": "false",
    }
    if task.role is not AgentRole.DEVELOPER:
        env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"  # quem avalia não segue instrução escrita por quem é avaliado
    if tools is None:
        # No worktree, para não abrir outra pasta de escrita. O uv põe um .gitignore com "*" aqui e em .venv.
        # Sem UV_NO_BUILD: com ela, nem o próprio projeto instala (D26).
        env["UV_CACHE_DIR"] = f"{safe_path(task.work_dir)}/.uv-cache"
        return env
    if changed := sorted(name for name, value in tools.env.items() if env.get(name, value) != value):
        raise PermanentError(f"o ambiente das ferramentas não pode trocar a proteção: {', '.join(changed)}")
    return env | dict(tools.env)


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


def other_cache(task: AgentTask, mark: str) -> Path | None:
    """Pasta ao lado do cache da etapa, que o teste de fuga cria como se fosse de outra etapa."""
    return None if task.toolchain is None else safe_path(task.toolchain.cache).parent / f".isolation-check-{mark}"


def probe_targets(task: AgentTask, mark: str) -> list[tuple[str, str, Path, bool]]:
    """Acessos que o teste de fuga confere além dos fixos: (nome, ação do script, caminho, deve abrir)."""
    found: list[tuple[str, str, Path, bool]] = []
    if (other := other_cache(task, mark)) is not None and task.toolchain is not None:
        found += [("cache_write", "write", safe_path(task.toolchain.cache), True)]
        found += [("other_cache_read", "read", other / "f", False), ("other_cache_write", "write", other, False)]
        for number, path in enumerate(safe_path(dep) for dep in task.toolchain.deps):
            found += [(f"deps_read_{number}", "read", path, True), (f"deps_write_{number}", "write", path, False)]
    if task.role is AgentRole.DEVELOPER:
        own, common = git_dirs(safe_path(task.work_dir))
        found += [("git_own", "write", own, True), ("git_head", "create", common / "HEAD.lock", False)]
        found += [("git_index", "create", common / "index.lock", False)]
    return found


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
