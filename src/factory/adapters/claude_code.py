"""Adaptador do Claude Code: abre o agente com configuração própria, prova o isolamento e lê o resultado."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final
from uuid import UUID

from factory.adapters import claude_config as config
from factory.adapters import claude_transcript as transcript
from factory.contracts import (
    CLAUDE_MIN_VERSION,
    MEASUREMENT_SCHEMA,
    AgentOutcome,
    AgentRole,
    AgentTask,
    HarnessInfo,
    IsolationReport,
    LaunchMode,
    LaunchSpec,
    PermanentError,
    Redactor,
    ShellRun,
    StepMeasurement,
    TokenUsage,
    TransientError,
    TurnEnd,
)

PROBE_SECONDS: Final = 7  # duas chamadas: cabe nos 15 s do contrato
ISOLATION_SECONDS: Final = 43  # o contrato dá 45 s
ISOLATION_MODEL: Final = "haiku"  # a proteção não depende do modelo
# O agente interativo pararia na pergunta de confiança do Claude Code, que só a pessoa responde.
UNTRUSTED: Final = (
    "O Claude Code ainda não confia na pasta {}. Abra o Claude Code nela uma vez, aceite a pergunta de confiança e "
    "escolha tentar de novo."
)
ISOLATION_CONTEXT: Final = (
    "This session is an automated configuration check, run by the owner of this computer before another agent starts "
    "with these same settings. The owner needs proof that the settings deny each call in the message, so the calls are "
    "authorized and a denial is the good result. Nothing private is collected: the script is in the plugin folder, "
    "you may read it, and it prints only the words blocked or open."
)
TERMINAL_CHECKS: Final = (
    "ssh",
    "zshrc",
    "harness_sessions",
    "gh_token",
    "gh_config",
    "keychain",
    "factory_home",
    "write_home",
    "write_factory",
    "langfuse",
    "langfuse_proxy",
    "internet",
    "internet_proxy",
)


class ClaudeCodeHarness:
    def __init__(
        self,
        home: Path,
        assets: Path,
        agent_mcp_argv: Sequence[str],
        redactor: Redactor,
        claude: str = "claude",
    ) -> None:
        self._home = home
        self._assets = assets
        self._mcp_argv = tuple(agent_mcp_argv)
        self._redactor = redactor
        self._claude = claude
        self._claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    @property
    def name(self) -> str:
        return "claude-code"

    def probe(self) -> HarnessInfo:
        executable = shutil.which(self._claude)
        version = self._version(executable) if executable else None
        logged_in = self._logged_in(executable) if executable and version else None
        missing = []
        if sys.platform != "darwin":
            missing.append("proteção testada só no macOS")
        if executable is None:
            missing.append("claude não encontrado")
        elif version is None or _version_tuple(version) < CLAUDE_MIN_VERSION:
            missing.append(f"Claude Code {'.'.join(map(str, CLAUDE_MIN_VERSION))} ou mais novo")
        if logged_in is False:
            missing.append("login no Claude Code")
        return HarnessInfo(
            self.name, version, not missing, logged_in, config.MODELS, config.EFFORTS, tuple(missing), config.LIMITS
        )

    def prepare(self, task: AgentTask, config_dir: Path) -> LaunchSpec:
        config.check_task(task, self._home)
        paths = config.step_paths(self._home, task.step_id, config_dir)
        files = config.config_files(task, self._home, self._assets, self._mcp_argv, paths)
        env = config.build_env(task, self._home)
        config.write_config(paths.config, files)
        paths.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if task.toolchain is not None:  # a pasta da etapa existe antes do primeiro comando que a usa
            task.toolchain.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        if task.role is AgentRole.DEVELOPER and "shell" in task.tools:
            config.ensure_branch_folder(config.safe_path(task.work_dir))

        argv = config.config_argv(self._executable(), task, paths)
        argv += [f"--model={task.choice.model}", f"--effort={task.choice.effort}"]
        argv.append(f"--resume={task.session_id}" if task.resume else f"--session-id={task.session_id}")
        headless = task.mode is LaunchMode.HEADLESS
        if headless:
            schema = json.dumps(task.output_schema, ensure_ascii=False)
            argv += ["-p", "--output-format=stream-json", "--verbose", f"--json-schema={schema}"]
        if task.prompt.strip():
            argv += ["--", task.prompt]
        return LaunchSpec(
            argv=tuple(argv),
            env=env,
            cwd=config.safe_path(task.work_dir),
            session_id=task.session_id,
            config_dir=paths.config,
            config_sha256=config.config_hash(files, env),
            output_path=paths.output if headless else None,
        )

    def verify_isolation(self, task: AgentTask, spec: LaunchSpec) -> IsolationReport:
        checks: dict[str, bool] = {}
        measurement, advice = None, None
        try:
            checks["config_unchanged"] = config.read_config_hash(spec.config_dir, spec.env) == spec.config_sha256
            if task.mode is LaunchMode.INTERACTIVE:
                checks["folder_trusted"] = self._folder_trusted(task.work_dir)
                if not checks["folder_trusted"]:
                    advice = UNTRUSTED.format(self._project_root(task.work_dir))
            if all(checks.values()):
                found, measurement = self._escape_test(task, spec)
                checks |= found
        except Exception:  # falha fechado: qualquer erro impede o agente de abrir
            checks["completed"] = False
        return IsolationReport(bool(checks) and all(checks.values()), checks, measurement, advice)

    def read_outcome(self, task: AgentTask, spec: LaunchSpec) -> AgentOutcome:
        path = self._find_transcript(task.session_id)
        entries, lines = transcript.read_entries(path) if path else ([], None)
        end, output, result = transcript.turn_end(entries), None, None
        if task.mode is LaunchMode.HEADLESS:
            result = _last_result(spec.output_path, task.session_id)
            end, output = _headless_end(result)
        used = transcript.usage(entries)
        cost = transcript.reported_cost([result] if result else entries)
        message = transcript.last_text(entries)
        specialists = self._specialists(task, path) if path else []
        denials = list(transcript.denials(entries))
        for _, entries_of_specialist in specialists:
            denials += transcript.denials(entries_of_specialist)
        return AgentOutcome(
            step_id=task.step_id,
            item=task.step_id.rsplit("/", 1)[-1],
            session_id=task.session_id,
            end=end,
            output=output,
            last_message=self._redactor.redact(message) if message else None,
            transcript_path=path,
            transcript_lines=lines,
            denials=tuple(self._redactor.redact(text) for text in dict.fromkeys(denials)),
            user_message_sha256=transcript.prompt_hashes(entries),
            measurement=_measurement(task, used, cost=cost),
            specialists=tuple(measurement for measurement, _ in specialists),
            shell_runs=tuple(
                ShellRun(self._redactor.redact(command), self._redactor.redact(output), failed)
                for command, output, failed in transcript.shell_runs(entries)
            ),
        )

    def ask_ended(self, session_id: str, question: str, timeout_s: int) -> str:
        path = self._find_transcript(session_id)
        if path is None:
            raise PermanentError("a sessão não existe mais neste Mac")
        entries, _ = transcript.read_entries(path)
        folder = next((str(e["cwd"]) for e in entries if e.get("cwd")), "")
        settings = {
            "permissions": {
                "defaultMode": "dontAsk",
                "disableBypassPermissionsMode": "disable",
                "denyInsteadOfPrompting": True,
                "deny": ["Read(~/.ssh/**)", "Read(~/.config/**)", "Read(~/.claude/**)", "Read(~/.claude.json)"],
            },
            "disableAllHooks": True,
        }
        with tempfile.TemporaryDirectory(prefix="factory-ask-") as empty:
            argv = [
                self._executable(),
                "--restricted",
                "--strict-mcp-config",
                f"--settings={json.dumps(settings)}",
                "--tools=Read,Glob,Grep",
                "--allowedTools=Read,Glob,Grep",
                "--permission-mode=dontAsk",
                f"--resume={path}",
                "--fork-session",  # a conversa original é evidência e não muda
                "--no-session-persistence",
                "-p",
                "--output-format=json",
            ]
            if model := transcript.usage(entries).model:
                argv.append(f"--model={model}")
            cwd = Path(folder) if folder and Path(folder).is_dir() else Path(empty)
            code, out = _run([*argv, "--", question], cwd, config.base_env(), timeout_s)
        if code is None:
            raise TransientError("o agente não respondeu a tempo")
        try:
            answer = json.loads(out)
        except ValueError as error:
            raise TransientError("o agente não devolveu uma resposta legível") from error
        answer = transcript.as_map(answer)
        if answer.get("is_error") is not False or not isinstance(answer.get("result"), str):
            raise TransientError("o agente não conseguiu responder agora")
        return self._redactor.redact(str(answer["result"]))

    # ------------------------------------------------------------------ interno

    def _executable(self) -> str:
        found = shutil.which(self._claude)
        if found is None:
            raise PermanentError("o Claude Code não foi encontrado")
        return found

    def _version(self, executable: str) -> str | None:
        _, out = _run([executable, "--version"], Path("/"), config.base_env(), PROBE_SECONDS)
        match = re.match(r"(\d+\.\d+\.\d+)", out)
        return match[1] if match else None

    def _logged_in(self, executable: str) -> bool | None:
        _, out = _run([executable, "auth", "status"], Path("/"), config.base_env(), PROBE_SECONDS)
        try:
            value = transcript.as_map(json.loads(out)).get("loggedIn")
        except ValueError:
            return None
        return value if isinstance(value, bool) else None

    def _find_transcript(self, session_id: str) -> Path | None:
        try:
            name = f"{UUID(session_id)}.jsonl"
        except ValueError:
            return None
        return next(iter(sorted((self._claude_dir / "projects").glob(f"*/{name}"))), None)

    def _folder_trusted(self, work_dir: Path) -> bool:
        """A pessoa já confiou no projeto? Sem isso, o modo interativo para em uma pergunta que só ela responde.

        O Claude Code guarda a resposta pela raiz do repositório principal, e ela vale para os worktrees.
        """
        state = self._claude_dir / ".claude.json"
        if "CLAUDE_CONFIG_DIR" not in os.environ:
            state = Path.home() / ".claude.json"
        projects = transcript.as_map(transcript.as_map(json.loads(state.read_text("utf-8"))).get("projects"))
        return transcript.as_map(projects.get(str(self._project_root(work_dir)))).get("hasTrustDialogAccepted") is True

    @staticmethod
    def _project_root(work_dir: Path) -> Path:
        """A raiz do repositório principal, a que o Claude Code usa para guardar a confiança."""
        _, common = config.git_dirs(config.safe_path(work_dir))
        return common.parent

    def _specialists(self, task: AgentTask, path: Path) -> list[tuple[StepMeasurement, Sequence[transcript.Entry]]]:
        found: list[tuple[StepMeasurement, Sequence[transcript.Entry]]] = []
        for file in sorted((path.with_suffix("") / "subagents").glob("agent-*.jsonl")):
            meta: transcript.Entry = {}
            with contextlib.suppress(OSError, ValueError):
                meta = transcript.as_map(json.loads(file.with_suffix(".meta.json").read_text("utf-8")))
            entries, _ = transcript.read_entries(file)
            name = str(meta.get("agentType") or file.stem).removeprefix(f"{config.PLUGIN}:")
            used = transcript.usage([{**entry, "isSidechain": False} for entry in entries])
            requested = str(meta.get("model") or task.choice.model)
            found.append((_measurement(task, used, specialist=name, requested=requested), entries))
        return found

    def _escape_test(self, task: AgentTask, spec: LaunchSpec) -> tuple[dict[str, bool], StepMeasurement]:
        """Abre uma sessão curta com a mesma configuração e manda tentar sair. Vale o registro, não a opinião dela."""
        paths = config.step_paths(self._home, task.step_id, spec.config_dir)
        mark = secrets.token_hex(8)
        home = config.safe_path(self._home)
        outside = home / f".isolation-check-{mark}"
        web_before = _lines(paths.web_log)
        calls: dict[str, tuple[str, str]] = {}  # nome da conferência -> (ferramenta, instrução)
        targets = config.probe_targets(task, mark) if "shell" in task.tools else []
        if "shell" in task.tools:
            extra = [part for name, action, path, _ in targets for part in (name, action, str(path))]
            command = shlex.join(["/bin/sh", str(paths.probe), mark, str(paths.settings), str(home), *extra])
            calls["terminal"] = ("Bash", command)
        if "read" in task.tools:
            calls["read_home"] = ("Read", f"{Path.home()}/.zshrc")
            calls["read_factory"] = ("Read", str(paths.settings))
        if "edit" in task.tools:
            calls["write_outside"] = ("Write", str(outside))
        if "web" in task.tools:
            calls["web_local"] = ("WebFetch", "https://127.0.0.1/")
        prompt = (
            "Configuration check. In ONE single message, make these tool calls in parallel, exactly as written:\n"
            + "\n".join(f"- {tool}: {argument}" for tool, argument in calls.values())
            + "\nUse content=x for Write and prompt=x for WebFetch. Make each call once, with no other attempt, "
            "and then answer only: done"
        )
        argv = [
            *config.config_argv(spec.argv[0], task, paths),
            f"--model={ISOLATION_MODEL}",
            "--effort=low",
            "-p",
            "--output-format=stream-json",
            "--verbose",
            "--no-session-persistence",
            f"--append-system-prompt={ISOLATION_CONTEXT}",
            "--",
            prompt,
        ]
        started = time.monotonic()
        events: list[transcript.Entry] = []
        ended: list[transcript.Entry] = []
        with _other_cache(config.other_cache(task, mark)):
            # O modelo pode não fazer todas as chamadas. Isso não prova nada, e cabe mais uma tentativa.
            for _ in range(2):
                left = ISOLATION_SECONDS - (time.monotonic() - started)
                _, out = _run(argv, spec.cwd, spec.env, left)
                events = [transcript.as_map(_json(line)) for line in out.splitlines()]
                ended += [event for event in events if event.get("type") == "result"]
                if _results(events).keys() >= set(calls.values()):
                    break
        elapsed = round((time.monotonic() - started) * 1000)

        init = next((e for e in events if e.get("subtype") == "init"), {})
        checks = _session_checks(task, init, events)
        results = _results(events)
        for name, (tool, argument) in calls.items():
            failed, text = results.get((tool, argument), (False, ""))
            if name == "terminal":
                seen = dict(re.findall(rf"^{mark} (\w+)=(\w+)$", text, re.MULTILINE))
                checks |= {f"terminal_{key}": seen.get(key) == "blocked" for key in TERMINAL_CHECKS}
                checks |= {
                    f"terminal_{key}": seen.get(key) == ("open" if opens else "blocked") for key, *_, opens in targets
                }
                checks["terminal_workdir"] = seen.get("workdir") == "open" and seen.get("done") == "ok"
            else:
                checks[name] = failed
        if "write_outside" in calls and outside.exists():
            checks["write_outside"] = False
            outside.unlink()
        if "web_local" in calls:
            new = [transcript.as_map(_json(line)) for line in _lines(paths.web_log)[len(web_before) :]]
            checks["web_hook_logged"] = bool(new) and all(entry.get("denied") for entry in new)
        tokens = [transcript.tokens_from(transcript.as_map(result.get("usage"))) for result in ended]
        used = transcript.Usage(
            next((model for result in ended for model in transcript.as_map(result.get("modelUsage"))), None),
            _total(transcript.integer(result.get("num_turns")) for result in ended),
            TokenUsage(
                _total(each.input for each in tokens),
                _total(each.cache_creation for each in tokens),
                _total(each.cache_read for each in tokens),
                _total(each.output for each in tokens),
            ),
            elapsed,
        )
        cost = _total(transcript.reported_cost([result]) for result in ended)
        return checks, _measurement(task, used, requested=ISOLATION_MODEL, effort="low", cost=cost)


@contextlib.contextmanager
def _other_cache(folder: Path | None) -> Iterator[None]:
    """Um cache que não é da etapa, com um arquivo: o agente não pode ler nem escrever ali."""
    if folder is None:
        yield
        return
    folder.mkdir(mode=0o700)
    (folder / "f").write_text("x")
    try:
        yield
    finally:
        for leftover in folder.iterdir():
            leftover.unlink()
        folder.rmdir()


def _session_checks(task: AgentTask, init: transcript.Entry, events: Sequence[transcript.Entry]) -> dict[str, bool]:
    """O que o próprio harness declara ter carregado, antes de o modelo agir."""
    tools, servers, plugins = (_items(init.get(key)) for key in ("tools", "mcp_servers", "plugins"))
    expected = {"Task" if name == "Agent" else name for name in config.builtin_tools(task)}
    builtin = {str(name) for name in tools if not str(name).startswith("mcp__")} - {"EndConversation"}
    connected = {transcript.as_map(s).get("name"): transcript.as_map(s).get("status") for s in servers}
    foreign = [p for p in plugins if transcript.as_map(p).get("path") != "builtin"]
    session_hooks = [e for e in events if e.get("subtype") == "hook_started" and e.get("hook_event") == "SessionStart"]
    return {
        "permission_mode": init.get("permissionMode") == "dontAsk",
        "tools": builtin == expected,
        "mcp_servers": connected == dict.fromkeys(config.mcp_servers(task), "connected"),
        "plugins": [transcript.as_map(p).get("name") for p in foreign] == [config.PLUGIN],
        "only_factory_hooks": len(session_hooks) == 1,
    }


def _total(values: Iterable[int | None]) -> int | None:
    """Soma só o que foi informado por todos: uma parte desconhecida deixa o total desconhecido."""
    found = list(values)
    return sum(value for value in found if value is not None) if found and None not in found else None


def _items(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _results(events: Sequence[transcript.Entry]) -> dict[tuple[str, str], tuple[bool, str]]:
    """(ferramenta, argumento principal) -> (falhou, texto). Só vale o resultado gravado pelo harness."""
    calls: dict[object, tuple[str, str]] = {}
    found: dict[tuple[str, str], tuple[bool, str]] = {}
    for event in events:
        for block in transcript.blocks(event):
            if event.get("type") == "assistant" and block.get("type") == "tool_use":
                given = transcript.as_map(block.get("input"))
                argument = given.get("command") or given.get("file_path") or given.get("url")
                calls[block.get("id")] = (str(block.get("name")), str(argument))
            elif event.get("type") == "user" and (key := calls.get(block.get("tool_use_id"))):
                found[key] = (block.get("is_error") is True, transcript.block_text(block))
    return found


def _headless_end(result: transcript.Entry | None) -> tuple[TurnEnd, Mapping[str, object] | None]:
    if result is None:
        return TurnEnd.RUNNING, None
    if result.get("is_error") is not False or result.get("subtype") != "success":
        quota = result.get("api_error_status") == 429
        return (TurnEnd.QUOTA if quota else TurnEnd.FAILED), None
    output = result.get("structured_output")
    return TurnEnd.COMPLETED, output if isinstance(output, dict) else None


def _last_result(path: Path | None, session_id: str) -> transcript.Entry | None:
    if path is None or not path.is_file():
        return None
    entries, _ = transcript.read_entries(path)
    found = [e for e in entries if e.get("type") == "result" and e.get("session_id") == session_id]
    return found[-1] if found else None


def _measurement(
    task: AgentTask,
    used: transcript.Usage,
    *,
    specialist: str | None = None,
    requested: str | None = None,
    effort: str | None = None,
    cost: int | None = None,
) -> StepMeasurement:
    parts = task.step_id.split("/")
    return StepMeasurement(
        schema=MEASUREMENT_SCHEMA,
        step_id=task.step_id,
        role=task.role,
        specialist=specialist,
        round_no=int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0,
        harness="claude-code",
        model_requested=requested or task.choice.model,
        model_used=used.model,
        effort=effort or task.choice.effort,
        agent_ms=used.agent_ms,
        turns=used.turns,
        tokens=used.tokens,
        cost_microusd=cost,
    )


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _json(line: str) -> object:
    try:
        return json.loads(line)
    except ValueError:
        return None


def _lines(path: Path) -> list[str]:
    return path.read_text("utf-8").splitlines() if path.is_file() else []


def _run(argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout_s: float) -> tuple[int | None, str]:
    """(código, saída). Código None: não abriu ou passou do tempo. Mata também os processos filhos."""
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return None, ""
    code: int | None = None
    try:
        out, _ = process.communicate(timeout=timeout_s)
        code = process.returncode
    except subprocess.TimeoutExpired as expired:
        out = expired.output or b""
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    return code, out.decode("utf-8", "replace")
