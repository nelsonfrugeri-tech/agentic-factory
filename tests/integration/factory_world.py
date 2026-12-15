"""Um Mac inteiro em pasta temporária: módulos reais, e só o que é de fora é falso.

Falsos: o Claude Code (os agentes), o Orca, o Langfuse, o programa gitleaks e o relógio.
Reais: ligação da CLI, orquestrador, registro, servidor MCP da pessoa, verificadores, guardas e git. O projeto não tem
remoto, e a pessoa está no meio do trabalho dela.

O executor roda na mesma thread do teste e "morre" quando só resta esperar a pessoa: cada volta dele também prova que
ele retoma de onde parou.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
from factory_agents import Cast, Shell, act, write_bash, write_line
from mcp import Client
from mcp_types import ElicitResult, Implementation

from factory import wiring
from factory.adapters.claude_transcript import shell_runs
from factory.assets import assets_dir
from factory.contracts import (
    CONSTITUTION_PATH,
    FACTORY_PRESET,
    AgentFinish,
    AgentOutcome,
    AgentRole,
    AgentTask,
    Clock,
    CriterionEvidence,
    Event,
    ExecutorLauncher,
    HarnessInfo,
    HistoryResult,
    IsolationReport,
    LaunchMode,
    LaunchSpec,
    Run,
    ScenarioStatus,
    ShellRun,
    StepMeasurement,
    StepName,
    TerminalRef,
    TerminalState,
    TokenUsage,
    TurnEnd,
)
from factory.git import GitWorkspace
from factory.mcp_server.desk import Desk
from factory.mcp_server.hooks import HookSettings
from factory.mcp_server.person import build_person_server
from factory.orchestrator import Ports, run_executor
from factory.registry import open_agent_registry, open_executor_registry, open_person_registry
from factory.setup import gitleaks_path
from tests.git.git_samples import commit, git, loose_commit, picture
from tests.mcp_server.test_person import criticize

FEATURE = "003-listar-itens"
CONSTITUTION = b"# Lista\n\n## Core Principles\n\n### Testes\nTodo comando roda pelo gravador.\n\n" + (
    b"## Specs antigas\n\n- Spec aprovada fica.\n"
)
PLAN = Path(__file__).parents[1] / "documents" / "fixtures" / "feature"
SEEN = CriterionEvidence("AC-01", None, AgentRole.DEVELOPER, ScenarioStatus.PASSED, "3 linhas", "3 linhas", None, ())

ADD_ONLY = "#!/usr/bin/env python3\nprint('uso: lista add')\n"


class NoSetup:
    """O ciclo não adota spec-kit nem faz mapa: o projeto já chega pronto, com o mapa feito."""

    def speckit_env(self) -> dict[str, str]:
        return {"SPECKIT_PYTHON_EXECUTABLE": "/opt/factory/tools/specify/1.4.9/env/specify-cli/bin/python"}

    def project_map(self, project_id: str, base_sha: str | None) -> object:
        return object()


def ready_project(root: Path) -> None:
    """O spec-kit e a constitution em commit na `main`, sem mexer no índice nem na pasta da pessoa além deles."""
    files = {FACTORY_PRESET: b"preset\n", CONSTITUTION_PATH: CONSTITUTION}
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "HOME": str(root)}
    who = {"GIT_AUTHOR_NAME": "P", "GIT_AUTHOR_EMAIL": "p@example.org", "GIT_COMMITTER_NAME": "P"}
    who |= {"GIT_COMMITTER_EMAIL": "p@example.org"}
    with tempfile.TemporaryDirectory() as folder:
        index = {**env, **who, "GIT_INDEX_FILE": str(Path(folder) / "index")}

        def plumbing(*args: str, stdin: bytes = b"") -> str:
            done = subprocess.run(["git", "-C", str(root), *args], input=stdin, capture_output=True, env=index)
            assert done.returncode == 0, done.stderr
            return done.stdout.decode().strip()

        head = plumbing("rev-parse", "refs/heads/main")
        plumbing("read-tree", head)
        for name, content in files.items():
            blob = plumbing("hash-object", "-w", "--stdin", stdin=content)
            plumbing("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(content)
        made = plumbing("commit-tree", plumbing("write-tree"), "-p", head, "-m", "spec-kit e constitution")
        plumbing("update-ref", "refs/heads/main", made, head)


class Parked(BaseException):
    """O executor não tem mais o que fazer sem a pessoa, e o processo dele acaba aqui."""


class FakeClock:
    """O tempo só anda quando alguém espera."""

    def __init__(self) -> None:
        self._now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
        self._ms = 0
        self.patience = 0

    def now(self) -> datetime:
        return self._now

    def monotonic_ms(self) -> int:
        return self._ms

    def sleep(self, seconds: float) -> None:
        if self.patience == 0:
            raise Parked
        self.patience -= 1
        self._ms += round(seconds * 1000)
        self._now += timedelta(seconds=seconds)


# --------------------------------------------------------------------------- agentes


@dataclass
class Talk:
    path: Path
    sent: list[str] = field(default_factory=list)


class FakeClaude:
    """Harness e agentes. A conversa é gravada no formato do Claude Code, porque a segurança a lê de verdade."""

    name = "claude-code"

    def __init__(self, folder: Path, home: Path, clock: FakeClock, cast: Cast) -> None:
        self._folder = folder
        self._home = home
        self._clock = clock
        self.cast = cast
        self._tasks: dict[str, AgentTask] = {}
        self._talks: dict[str, Talk] = {}
        self._outputs: dict[str, dict[str, Any] | None] = {}
        self.opened: list[str] = []
        self.prompts: dict[str, str] = {}
        folder.mkdir()

    def probe(self) -> HarnessInfo:
        return HarnessInfo(self.name, "2.1", True, True, ("sonnet",), ("high",), ())

    def prepare(self, task: AgentTask, config_dir: Path) -> LaunchSpec:
        self._tasks[str(config_dir)] = task
        digest = hashlib.sha256(f"{task.step_id}\n{task.prompt}".encode()).hexdigest()
        return LaunchSpec(("claude",), {}, task.work_dir, task.session_id, config_dir, digest, None)

    def verify_isolation(self, task: AgentTask, spec: LaunchSpec) -> IsolationReport:
        return IsolationReport(True, {"escape": True}, None)

    def ask_ended(self, session_id: str, question: str, timeout_s: int) -> str:
        raise AssertionError("nenhum teste pergunta a um agente encerrado")

    def read_outcome(self, task: AgentTask, spec: LaunchSpec) -> AgentOutcome:
        talk = self._talks.get(task.session_id)
        done = task.step_id in self._outputs
        tokens = TokenUsage(None, None, None, None)
        measured = StepMeasurement(
            "step-measurement/v1", task.step_id, task.role, None, int(task.step_id.split("/")[2]), self.name,
            task.choice.model, None, task.choice.effort, None, None, tokens, None,
        )  # fmt: skip
        return AgentOutcome(
            step_id=task.step_id,
            item=task.step_id.split("/", 4)[4],
            session_id=task.session_id,
            end=TurnEnd.COMPLETED if done else TurnEnd.RUNNING,
            output=self._outputs.get(task.step_id),
            last_message="Pronto." if done else None,
            transcript_path=talk.path if talk else None,
            transcript_lines=None,
            denials=(),
            shell_runs=self._runs(talk),
            user_message_sha256=tuple(hashlib.sha256(text.encode()).hexdigest() for text in talk.sent) if talk else (),
            measurement=measured,
            specialists=(),
        )

    @staticmethod
    def _runs(talk: Talk | None) -> tuple[ShellRun, ...]:
        """O que o adaptador real tira da conversa gravada: os comandos que o harness rodou, e só eles."""
        if talk is None or not talk.path.exists():
            return ()
        entries = [json.loads(line) for line in talk.path.read_text(encoding="utf-8").splitlines() if line]
        return tuple(ShellRun(*found) for found in shell_runs(entries))

    def work(self, spec: LaunchSpec) -> LaunchMode:
        """O agente inteiro: lê o pedido, trabalha e para."""
        task = self._tasks[str(spec.config_dir)]
        self.opened.append(task.step_id)
        self.prompts[task.step_id] = task.prompt
        talk = self._talks.setdefault(task.session_id, Talk(self._folder / f"{task.session_id}.jsonl"))
        write_line(talk.path, task.session_id, task.work_dir, "user", task.prompt)
        talk.sent.append(task.prompt)

        def finish() -> None:
            registry = open_agent_registry(self._home, task.step_id, self._clock)
            registry.finish(AgentFinish.DONE, "Terminei.", (SEEN,))

        own = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}  # o do pytest não vai
        env = {**own, **(task.toolchain.env if task.toolchain else {})}

        def ran(command: str, output: str) -> None:
            write_bash(talk.path, task.session_id, task.work_dir, command, output)

        shell = Shell(task.work_dir, env, ran)
        self._outputs[task.step_id] = act(self.cast, task.step_id, task.prompt, shell, finish)
        write_line(talk.path, task.session_id, task.work_dir, "assistant", "Pronto.")
        return task.mode


# --------------------------------------------------------------------------- Orca e Langfuse


class FakeOrca:
    """Worktrees reais do git. Abrir um terminal roda o agente até ele parar."""

    def __init__(self, folder: Path, claude: FakeClaude) -> None:
        self.folder = folder
        self._claude = claude
        self._terminals: dict[str, TerminalRef] = {}
        self._count = 0

    def available(self) -> bool:
        return True

    def ensure_worktree(self, repo: Path, branch: str, sha: str, name: str) -> Path:
        path = self.folder / name
        if not path.exists():
            git(repo, "worktree", "add", "--quiet", "-b", branch, str(path), sha)
        return path

    def find_terminals(self, title_prefix: str) -> Sequence[TerminalRef]:
        return [item for item in self._terminals.values() if item.title.startswith(title_prefix)]

    def open_terminal(self, title: str, spec: LaunchSpec) -> TerminalRef:
        mode = self._claude.work(spec)
        state = TerminalState.IDLE if mode is LaunchMode.INTERACTIVE else TerminalState.EXITED
        self._count += 1
        terminal = TerminalRef(f"term-{self._count}", title, state)
        self._terminals[terminal.terminal_id] = terminal
        return terminal

    def send(self, terminal_id: str, text: str) -> None:
        raise AssertionError("nenhum agente deste teste para sem encerrar a etapa")

    def close(self, terminal_id: str) -> None:
        self._terminals.pop(terminal_id, None)

    def show_page(self, title: str, path: Path) -> None: ...


class FakeHistory:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def export(self, events: Sequence[Event], steps: Sequence[StepMeasurement]) -> bool:
        self.events += events
        return True

    def search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        return HistoryResult(False, (), False)


class Doorbell:
    """O lançador da conversa. Só anota quem deve rodar; o teste dá a vez ao executor."""

    def __init__(self) -> None:
        self.rung: list[str] = []

    def ensure_running(self, run_id: str) -> bool:
        self.rung.append(run_id)
        return True


# --------------------------------------------------------------------------- mundo


class World:
    def __init__(
        self,
        tmp: Path,
        home: Path,
        clock: Clock | None = None,
        launcher: ExecutorLauncher | None = None,
        project: Callable[[Path], None] | None = None,
        plan: Path | None = PLAN,
        setup: object | None = None,
        mode: str = "auto",
    ) -> None:
        """Com relógio e lançador reais, o executor roda em outro processo, e `work` não é usado.

        `project` faz a pasta do projeto; `plan` é a pasta da feature, solta no projeto. Com `plan` None, nada é
        preparado: o projeto começa em project_status, e a conversa faz tudo pelo MCP, com `setup` no lugar do
        spec-kit e do Graphify. `mode` é o jeito de o SDK levar o form.
        """
        self.home = home
        self.mode = mode
        self.clock = FakeClock()
        self.cast = Cast()
        self.repo = tmp / "projeto"
        (project or _busy_project)(self.repo)
        _fake_gitleaks(gitleaks_path(home))
        (tmp / "worktrees").mkdir()
        self.claude = FakeClaude(tmp / "claude", home, self.clock, self.cast)
        self.orca = FakeOrca(tmp / "worktrees", self.claude)
        self.history = FakeHistory()
        self.bell = Doorbell()
        self.person = open_person_registry(home, clock or self.clock)
        packages = wiring.executor_ports(home, assets_dir()).packages
        self._desk = Desk(
            home, assets_dir(), self.person, launcher or self.bell, {"claude-code": self.claude}, self.orca,
            self.history, setup or NoSetup(), GitWorkspace(), clock or self.clock, packages,
            None,  # type: ignore[arg-type]
        )  # fmt: skip
        hooks = HookSettings(tmp / "conta", self.repo, tmp / "empresa")
        self._server = build_person_server(self._desk, hooks.deciding_hook)
        self.forms: list[str] = []
        self.run_id = ""
        if plan is not None:
            ready_project(self.repo)
            shutil.copytree(plan, self.repo / "specs" / FEATURE)
            project_id = self.person.save_project(*self._desk.workspace.locate_project(self.repo)).project_id
            approved = hashlib.sha256(CONSTITUTION).hexdigest()
            self.person.approve_constitution(project_id, approved, "claude-code")
            run = self.person.create_draft(project_id, self.repo, FEATURE, "listar os itens", "main")
            self.run_id = run.run_id
        self.before = picture(self.repo) if self.repo.exists() else {}

    @property
    def run(self) -> Run:
        run = self.person.get_run(self.run_id)
        assert run is not None
        return run

    def ports(self) -> Ports:
        """As peças que a CLI liga. Só muda o que é de fora do Mac."""
        real = wiring.executor_ports(self.home, assets_dir())
        return replace(
            real,
            registry=open_executor_registry(self.home, self.clock),
            harnesses={"claude-code": self.claude},
            orca=self.orca,
            history=self.history,
            clock=self.clock,
        )

    def work(self, patience: int = 40) -> Run:
        """Dá a vez ao executor, se a conversa o chamou. Ele para no fim do run ou depois de `patience` esperas."""
        assert self.run_id in self.bell.rung, "a conversa não abriu o executor"
        self.clock.patience = patience
        with contextlib.suppress(Parked):
            run_executor(self.ports(), self.run_id)
        return self.run

    def call(self, tool: str, extra: dict[str, str] | None = None, **answers: object) -> dict[str, Any]:
        """Uma tool do run pelo cliente MCP real. `answers` é o que a pessoa marca no form."""
        return self.ask(tool, {"run_id": self.run_id, **(extra or {})}, **answers)

    def ask(self, tool: str, arguments: dict[str, str], **answers: object) -> dict[str, Any]:
        """Uma tool qualquer pelo cliente MCP real, no modo do SDK deste mundo."""

        async def answer(_: object, params: Any) -> ElicitResult:
            self.forms.append(params.message)
            return ElicitResult(action="accept", content=dict(answers))  # type: ignore[arg-type]

        async def talk() -> Any:
            info = Implementation(name="claude-code", version="1")  # B-27: só o cliente provado abre form
            async with Client(self._server, mode=self.mode, elicitation_callback=answer, client_info=info) as client:  # type: ignore[arg-type]
                return await client.call_tool(tool, arguments)

        body: dict[str, Any] = anyio.run(talk).structured_content
        return body

    def confirm(self, review_gate: str = "manual", uat_gate: str = "manual") -> None:
        """A crítica da spec, como o executor a grava, e o form do plano. O caminho inteiro está em test_flow.py."""
        criticize(self.home, self.run_id, self.repo / "specs" / FEATURE)
        body = self.call(
            "confirm_plan", aprovar_plano=True, aprovar_time=True, review_gate=review_gate, uat_gate=uat_gate
        )
        assert body["ok"], body

    def decide(self, option: str, comment: str = "") -> None:
        body = self.call("decide", decisao_1=option, comentario=comment)
        assert body["ok"], body

    def move_base(self) -> str:
        """A pessoa avança a `main` por outro caminho, sem tocar no que está na pasta."""
        sha = loose_commit(self.repo, git(self.repo, "rev-parse", "main"), "outro.txt", "novo\n")
        git(self.repo, "update-ref", "refs/heads/main", sha)
        self.before = picture(self.repo)
        return sha

    def branches(self) -> list[str]:
        return git(self.repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()

    def worktree_of(self, name: StepName, round_no: int = 1) -> Path:
        (found,) = self.orca.folder.glob(f"{self.run_id}-{name}-{round_no}-*")
        return found

    def verdicts(self) -> dict[str, list[tuple[str, str | None]]]:
        """Por etapa, na ordem em que saíram: a decisão e o motivo do registro."""
        found: dict[str, list[tuple[str, str | None]]] = {}
        for event in self.history.events:
            if event.name == "verdict":
                found.setdefault(str(event.data["kind"]), []).append(
                    (str(event.data["decision"]), event.data["reason"])  # type: ignore[arg-type]
                )
        return found


def _busy_project(root: Path) -> None:
    """Um projeto sem remoto, com um trabalho pela metade: stash, índice, pasta, arquivo solto e um hook."""
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    commit(root, {"bin/lista": ADD_ONLY, "dados/itens.txt": "pão\nleite\ncafé\n", "LEIA": "x\n"})
    (root / "LEIA").write_text("guardado\n")
    git(root, "stash", "push", "--quiet")
    (root / "novo.txt").write_text("no índice\n")
    git(root, "add", "novo.txt")
    (root / "novo.txt").write_text("e na pasta\n")
    (root / "LEIA").write_text("sem commit\n")
    (root / "solto.txt").write_text("não rastreado\n")
    hook = root / ".git" / "hooks" / "post-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch {root}/hook-rodou\n")
    hook.chmod(0o755)


def _fake_gitleaks(path: Path) -> None:
    """Nenhum achado. O programa real é testado em tests/guards, quando está instalado."""
    path.parent.mkdir(parents=True)
    path.write_text(
        '#!/bin/sh\nwhile [ "$1" != --report-path ]; do shift; done\ncat > /dev/null\necho "[]" > "$2"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)
