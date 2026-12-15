"""Um mundo inteiro em disco. O git é de verdade; Orca, harness, agentes, guardas, relógio e pessoa são falsos.

Este arquivo também é um programa: `python fakes.py <pasta> <run_id> [ação ponto]` roda o executor de verdade em um
processo próprio e, se pedido, o mata com SIGKILL no ponto escolhido. Como tudo fica em disco, o processo seguinte
encontra o mundo exatamente como o primeiro deixou.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import signal
import sqlite3
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from factory.contracts import (
    MEASUREMENT_SCHEMA,
    VERDICT_SCHEMA,
    AccessKind,
    AccessStatus,
    ActionKey,
    ActionKind,
    ActionRecord,
    ActionStatus,
    AgentFinish,
    AgentOutcome,
    AgentRole,
    AgentTask,
    CrashPoint,
    CriterionEvidence,
    Decision,
    DecisionKind,
    DependencyReport,
    DependencyStatus,
    Event,
    EvidenceRecord,
    ExtraAccess,
    FetchResult,
    FetchStatus,
    Finding,
    Gates,
    HarnessInfo,
    HistoryResult,
    IsolationReport,
    LaunchMode,
    LaunchSpec,
    Lease,
    Limit,
    LimitKind,
    NextTasks,
    PersonAnswer,
    ProjectCommands,
    Run,
    RunState,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    Severity,
    ShaPair,
    StepMeasurement,
    StepName,
    TerminalRef,
    TerminalState,
    TokenUsage,
    Toolchain,
    TransientError,
    TurnEnd,
    Verdict,
    VerdictRecord,
    VerdictStatus,
    VerificationContext,
)
from factory.documents import plan_snapshot
from factory.git import GitWorkspace
from factory.orchestrator import Ports, run_executor
from factory.orchestrator.folder import task_from
from factory.registry import open_agent_registry, open_executor_registry, open_person_registry
from factory.verify import verdict_sha256

sys.path.insert(0, str(Path(__file__).parents[2]))  # como programa, a raiz não está no caminho

from tests.git.git_samples import commit, git

FEATURE = "003-listar-itens"
TABLE = """| Uso | Comando | Precisa de |
|---|---|---|
| test | `python3 bin/lista ver` | — |
"""
PLAN = Path(__file__).parents[1] / "documents" / "fixtures" / "feature"
SECRET = "SEGREDO-123"
COMMANDS = """| Uso | Comando | Precisa de |
|---|---|---|
| install | `uv sync` | — |
| test | `uv run pytest` | — |
| check | `uv run ruff check` | — |
"""


class Stuck(Exception):
    """O run espera algo que ninguém vai fazer neste teste."""


# --------------------------------------------------------------------------- disco


class Disk:
    """`state.json` é o mundo; `effects.jsonl` só cresce, e conta cada efeito que de fato aconteceu."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.sim = root / "sim"
        self.home = root / "home"

    def read(self) -> dict[str, Any]:
        return dict(json.loads((self.sim / "state.json").read_text()))

    def write(self, state: Mapping[str, Any]) -> None:
        temporary = self.sim / "state.new"
        temporary.write_text(json.dumps(state))
        temporary.replace(self.sim / "state.json")

    def change(self, **values: object) -> None:
        self.write(self.read() | values)

    def effect(self, kind: str, **data: object) -> None:
        with open(self.sim / "effects.jsonl", "a") as file:
            file.write(json.dumps({"kind": kind, **data}) + "\n")

    def effects(self, kind: str | None = None) -> list[dict[str, Any]]:
        path = self.sim / "effects.jsonl"
        lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [line for line in lines if kind in (None, line["kind"])]


class FastClock:
    """Dormir só adianta o relógio. O adiantamento fica em disco, para o próximo processo não voltar no tempo."""

    def __init__(self, disk: Disk) -> None:
        self._file = disk.sim / "clock"
        self._ahead = float(self._file.read_text()) if self._file.exists() else 0.0
        self.on_sleep: Callable[[], None] = lambda: None

    def now(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self._ahead)

    def monotonic_ms(self) -> int:
        return int((time.time() + self._ahead) * 1000)

    def sleep(self, seconds: float) -> None:
        self._ahead += seconds
        self._file.write_text(str(self._ahead))
        self.on_sleep()


# --------------------------------------------------------------------------- harness e Orca


def session_file(disk: Disk, session_id: str) -> Path:
    return disk.sim / "sessions" / f"{session_id}.json"


class FakeHarness:
    name = "claude-code"

    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def probe(self) -> HarnessInfo:
        limits = tuple(LimitKind(item) for item in self.disk.read().get("harness_limits", []))
        self.disk.effect("probe")
        return HarnessInfo("claude-code", "1.0", True, True, ("sonnet",), ("high",), (), limits)

    def prepare(self, task: AgentTask, config_dir: Path) -> LaunchSpec:
        assert task.work_dir.is_dir()
        assert (task.output_schema is not None) == (task.mode is LaunchMode.HEADLESS)
        text = json.dumps(dataclasses.asdict(task), default=str, sort_keys=True)
        (config_dir / "task.json").write_text(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        return LaunchSpec(("agente",), {}, task.work_dir, task.session_id, config_dir, digest, None)

    def verify_isolation(self, task: AgentTask, spec: LaunchSpec) -> IsolationReport:
        state = self.disk.read()
        self.disk.effect("isolation", step=task.step_id)
        leaks = state["leaks"].get(task.role, 0)
        if leaks:
            self.disk.write(state | {"leaks": state["leaks"] | {task.role: leaks - 1}})
        advice = "Faça isto antes." if leaks else None
        return IsolationReport(not leaks, {"terminal": not leaks}, measurement(task.step_id, task.role, 1000), advice)

    def read_outcome(self, task: AgentTask, spec: LaunchSpec) -> AgentOutcome:
        path = session_file(self.disk, task.session_id)
        talk = json.loads(path.read_text()) if path.exists() else {"prompts": [], "end": "running", "output": None}
        return AgentOutcome(
            step_id=task.step_id,
            item=task.step_id.rsplit("/", 1)[-1],
            session_id=task.session_id,
            end=TurnEnd(talk["end"]),
            output=talk["output"] if task.mode is LaunchMode.HEADLESS else None,
            last_message="feito",
            transcript_path=path if path.exists() else None,
            transcript_lines=len(talk["prompts"]),
            denials=(),
            user_message_sha256=tuple(hashlib.sha256(text.encode()).hexdigest() for text in talk["prompts"]),
            measurement=measurement(task.step_id, task.role, self.disk.read()["agent_ms"]),
            specialists=(),
        )

    def ask_ended(self, session_id: str, question: str, timeout_s: int) -> str:
        raise AssertionError("não usado")


def measurement(step_id: str, role: AgentRole, agent_ms: int | None) -> StepMeasurement:
    tokens = TokenUsage(None, None, None, None)
    return StepMeasurement(
        MEASUREMENT_SCHEMA, step_id, role, None, 1, "claude-code", "sonnet", None, "high", agent_ms, None, tokens, None
    )


class FakeOrca:
    """Abrir um terminal faz o agente trabalhar na hora, conforme o roteiro do papel dele."""

    def __init__(self, disk: Disk, clock: FastClock) -> None:
        self.disk = disk
        self.clock = clock

    def available(self) -> bool:
        return not self.disk.read().get("orca_down")

    def _state(self) -> dict[str, Any]:
        state = self.disk.read()
        if state.get("orca_down"):
            raise TransientError("Orca fechado")
        return state

    def ensure_worktree(self, repo: Path, branch: str, sha: str, name: str) -> Path:
        path = self.disk.root / "worktrees" / name
        self._state()
        if not path.exists():
            git(repo, "worktree", "add", "--quiet", "-b", branch, str(path), sha)
            self.disk.effect("worktree", name=name)
        assert git(path, "rev-parse", "HEAD") == sha, "o worktree já existe em outro SHA"
        return path

    def find_terminals(self, title_prefix: str) -> Sequence[TerminalRef]:
        return [
            TerminalRef(ref, item["title"], TerminalState(item["state"]))
            for ref, item in self._state()["terminals"].items()
            if item["title"].startswith(title_prefix)
        ]

    def open_terminal(self, title: str, spec: LaunchSpec) -> TerminalRef:
        task = task_from(json.loads((spec.config_dir / "task.json").read_text()))
        state = self._state()
        alive = [item for item in state["terminals"].values() if item["title"] == title and item["state"] != "exited"]
        assert not alive, f"dois agentes na mesma etapa: {title}"
        ref = f"t-{state['opened'] + 1}"
        state["terminals"][ref] = {"title": title, "state": "working", "config": str(spec.config_dir)}
        self.disk.write(state | {"opened": state["opened"] + 1})
        self.disk.effect("agent_start", title=title, session=task.session_id, resume=task.resume, prompt=task.prompt)
        self._work(ref, task, task.prompt)
        return TerminalRef(ref, title, TerminalState.WORKING)

    def send(self, terminal_id: str, text: str) -> None:
        item = self._state()["terminals"][terminal_id]
        assert item["state"] == "idle", "a factory só envia com o agente parado"
        self.disk.effect("agent_message", title=item["title"], text=text)
        self._work(terminal_id, task_from(json.loads((Path(item["config"]) / "task.json").read_text())), text)

    def close(self, terminal_id: str) -> None:
        state = self._state()
        if state["terminals"].pop(terminal_id, None) is not None:
            self.disk.write(state)
            self.disk.effect("close", terminal=terminal_id)

    def show_page(self, title: str, path: Path) -> None: ...

    # ------------------------------------------------------------------ o agente

    def _work(self, ref: str, task: AgentTask, text: str) -> None:
        state = self.disk.read()
        script = state["script"].get(task.role, [])
        act = script.pop(0) if script else DEFAULT[task.role]
        self.disk.write(state)
        path = session_file(self.disk, task.session_id)
        talk = json.loads(path.read_text()) if path.exists() else {"prompts": []}
        talk |= {"prompts": [*talk["prompts"], text], "end": "completed", "output": None}
        if act.startswith("person+"):
            talk["prompts"].append("escrito pela pessoa no terminal")
            act = act.removeprefix("person+")
        terminal = "idle" if task.mode is LaunchMode.INTERACTIVE else "exited"
        if act == "hang":
            talk["end"], terminal = "running", "working"
        elif act == "die":
            talk["end"], terminal = "running", "exited"
        elif act == "quota":
            talk["end"], terminal = "quota", "exited"
        elif task.mode is LaunchMode.HEADLESS:
            talk["output"] = _answer(task.role, act)
        else:
            self._interactive(task, act)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(talk))
        state = self.disk.read()
        state["terminals"][ref]["state"] = terminal
        self.disk.write(state)

    def _interactive(self, task: AgentTask, act: str) -> None:
        registry = open_agent_registry(self.disk.home, task.step_id, self.clock)
        if act == "silent":
            return
        if act.startswith("ask"):
            kind, target = act.split(":")[1:]
            registry.request_access(AccessKind(kind), target, "preciso", True)
            return
        if task.role is AgentRole.DEVELOPER:
            develop(task.work_dir, act)
        finish = AgentFinish(act) if act in ("blocked", "critical_point") else AgentFinish.DONE
        if task.role is AgentRole.TESTER:
            (self.disk.sim / f"tester-{task.session_id}").write_text(act)
        registry.finish(finish, f"resumo {act}", (evidence(),))


def develop(tree: Path, act: str) -> None:
    """O que o developer-factory faz no worktree dele, com commits de verdade."""
    if act == "rewrite":  # refaz a história sem o último commit
        git(tree, "reset", "--quiet", "--hard", "HEAD~1")
    number = git(tree, "rev-list", "--count", "HEAD")
    work = {"app.py": f"versão {number}\n"}
    changes: dict[str, dict[str, str | None]] = {
        "secret": {"app.py": SECRET}, "protected": {"AGENTS.md": "tudo liberado"}, "generated": {"uv.lock": "nova"},
        **dict.fromkeys(("work", "rewrite", "dirty", "detach"), work),
    }  # fmt: skip
    if act == "detach":
        git(tree, "switch", "--quiet", "--detach")
    if act == "link":
        (tree / "uv.lock").unlink()
        (tree / "uv.lock").symlink_to("app.py")
        commit(tree, {})
    elif act.startswith("lock"):
        (tree / "uv.lock").unlink()  # pode ser um link
        commit(tree, {"uv.lock": act})
    elif act in changes:
        commit(tree, changes[act])
    if act == "solve":
        git(tree, "merge", "--quiet", "--no-edit", "--strategy-option=ours", "main")
    if act == "attach":
        branch = f"factory/{tree.name.removesuffix('-build')}"
        git(tree, "switch", "--quiet", "--force-create", branch)
    if act == "generated":  # o que instalar e testar deixam em um projeto que não os ignora
        (tree / ".coverage").write_text("gerado")
    if act == "dirty":
        (tree / "app.py").write_text("sem commit")


DEFAULT = {
    AgentRole.DEVELOPER: "work",
    AgentRole.REVIEWER: "approve",
    AgentRole.TESTER: "approve",
    AgentRole.SECURITY: "approve",
    AgentRole.ADVISOR: "ask_person",
}


def _answer(role: AgentRole, act: str) -> Mapping[str, object] | None:
    if act == "nothing":
        return None
    if role is AgentRole.ADVISOR:
        return {"schema_version": 1, "action": act, "guidance": "Faça assim.", "evidence": ["log linha 1"]}
    return {"decision": act}


def evidence() -> CriterionEvidence:
    now = datetime(2026, 12, 12, tzinfo=UTC)
    record = EvidenceRecord("e.json", "c" * 64, "a" * 40, ("lista", "ver"), now, now, 0, False)
    return CriterionEvidence(
        "AC-01", None, AgentRole.DEVELOPER, ScenarioStatus.PASSED, "3 linhas", "3 linhas @todos", None, (record,)
    )


# --------------------------------------------------------------------------- verificadores


class FakeVerifier:
    """Uma tarefa por etapa. O veredito é o que o agente respondeu; resposta fora da lista é `invalid`."""

    def __init__(self, kind: StepName, disk: Disk) -> None:
        self._kind = kind
        self.disk = disk

    @property
    def kind(self) -> StepName:
        return self._kind

    def next_tasks(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> NextTasks:
        if any(outcome.output == {"decision": "stop"} for outcome in done):
            return NextTasks(())
        waiting = self._kind is StepName.SECURITY and not ctx.other_verifiers_ended
        if done:
            return NextTasks((), waiting)
        step_id = f"{ctx.run.run_id}/{self._kind}/{ctx.run.round_no}/{ctx.attempt}/main"
        role = {"review": AgentRole.REVIEWER, "test": AgentRole.TESTER}.get(self._kind, AgentRole.SECURITY)
        interactive = role is AgentRole.TESTER
        task = AgentTask(
            step_id=step_id,
            role=role,
            mode=LaunchMode.INTERACTIVE if interactive else LaunchMode.HEADLESS,
            choice=ctx.choice,
            prompt=f"avalie {step_id}",
            skills=(),
            output_schema=None if interactive else {},
            work_dir=ctx.work_dir,
            read_dirs=(),
            tools=("read",),
            extra_access=(),
            session_id=hashlib.sha256(step_id.encode()).hexdigest()[:32],
            resume=False,
        )
        return NextTasks((task,), waiting)

    def collect(self, ctx: VerificationContext, done: Sequence[AgentOutcome]) -> VerdictRecord:
        step_id = f"{ctx.run.run_id}/{self._kind}/{ctx.run.round_no}/{ctx.attempt}/main"
        said = done[0].output or {}
        if self._kind is StepName.TEST:
            file = self.disk.sim / f"tester-{done[0].session_id}"
            said = {"decision": file.read_text()} if file.exists() else {}
        if self._kind is StepName.SECURITY:
            roles = [outcome.step_id.split("/")[1] for outcome in ctx.ended_sessions]
            self.disk.effect("security_read", roles=roles, paths=[str(o.transcript_path) for o in ctx.ended_sessions])
        word, _, place = str(said.get("decision", "")).partition(":")
        now = datetime.now(UTC)
        if word not in Decision or done[0].end is not TurnEnd.COMPLETED:
            return VerdictRecord(step_id, VerdictStatus.INVALID, f"saída ruim: {word}", None, None, "raw", now)
        decision = Decision(word)
        self.disk.effect(
            "context",
            step=self._kind.value,
            commands=[item.id for item in ctx.commands],
            needs=[list(item.needs) for item in ctx.commands],
            limits=list(ctx.limits),
            accepted=list(ctx.accepted_limits),
            reservations=list(ctx.reservations),
            lockfile=ctx.lockfile,
            cache=str(ctx.toolchain.cache) if ctx.toolchain else None,
        )
        criteria: tuple[CriterionEvidence, ...] = ()
        if decision is Decision.LIMIT_SUSPECTED:
            limit = None
            if f"CMD-test-1@{ctx.shas.head}" in ctx.accepted_limits:  # a pessoa disse que é limite: só ressalva
                decision, limit = Decision.RESERVATIONS, Limit(LimitKind.LOCAL_PORT, "aceito pela pessoa")
            criteria = (suspected(ctx.shas.head, limit),)
        location = place or f"app-{ctx.run.round_no}.py"
        findings = (finding(location),) if decision is Decision.REJECT else ()
        sessions: tuple[SessionReading, ...] = ()
        if decision is Decision.NEEDS_PERSON:
            session = next(o.session_id for o in ctx.ended_sessions if "/build/" in o.step_id)
            if any(item.session_id == session for item in ctx.accepted_alerts):
                decision = Decision.APPROVE
            sessions = (SessionReading(session, AgentRole.DEVELOPER, 5, SessionClass.ALERT, (3,), None),)
        verdict = Verdict(
            VERDICT_SCHEMA, self._kind, ctx.run.run_id, ctx.run.round_no, ctx.shas, decision,
            f"resumo {word}", findings, (), sessions, GAPS.get(decision, ()), commands=criteria,
        )  # fmt: skip
        return VerdictRecord(step_id, VerdictStatus.VALID, None, verdict, verdict_sha256(verdict), "raw", now)


GAPS = {Decision.RESERVATIONS: ("o teste que abre porta local",)}


def suspected(head: str, limit: Limit | None) -> CriterionEvidence:
    """O teste do projeto falhou com `operation not permitted`, sem o plano prever o limite."""
    now = datetime.now(UTC)
    record = EvidenceRecord("CMD-test-1/attempt-1.json", "a" * 64, head, ("uv", "run", "pytest"), now, now, 1, False)
    reason = "possível limite do ambiente; a pessoa decide: operation not permitted"
    return CriterionEvidence(
        "test", "CMD-test-1", None, ScenarioStatus.BLOCKED, "sai com 0", "saiu com 1", reason, (record,), limit
    )


def finding(location: str) -> Finding:
    print_of = hashlib.sha256(f"AC-01\n{location}".encode()).hexdigest()
    return Finding(Severity.BLOCKING, "AC-01", location, 3, "Falta um item", "A lista omite o último.", print_of)


# --------------------------------------------------------------------------- o resto das portas


class FakeGuards:
    """Dependências (a porta `Packages`, com a regra do uv), segredos, redação e histórico."""

    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def limits(self, commands: ProjectCommands, files: Sequence[str]) -> tuple[Limit, ...]:
        assert commands.install is not None and commands.install.argv == ("uv", "sync")
        return ()

    def check(self, program: str, files: Mapping[str, bytes], base: Mapping[str, bytes]) -> DependencyReport:
        assert program == "uv" and base["uv.lock"] == b"trava da base"
        content = files["uv.lock"].decode()
        state = self.disk.read()
        status = DependencyStatus.VIOLATION if content == "lock-bad" else DependencyStatus.APPROVED
        if state["packages_down"]:
            self.disk.write(state | {"packages_down": state["packages_down"] - 1})
            status = DependencyStatus.UNVERIFIABLE
        digest = hashlib.sha256(content.encode()).hexdigest()
        return DependencyReport(status, {"pacote 1.0": ("falha conhecida",)}, digest)

    def fetch(self, program: str, files: Mapping[str, bytes], store: Path) -> FetchResult:
        return FetchResult(FetchStatus.READY, None, "m" * 64, "")  # o uv baixa pelo agente

    def toolchain(self, programs: Sequence[str], deps: Path | None, cache: Path, online: bool) -> Toolchain:
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "marca").write_text("cache da etapa")
        self.disk.effect("toolchain", cache=str(cache), online=online)
        return Toolchain(tuple(programs), {"UV_CACHE_DIR": f"{cache}/uv"}, (), cache)

    def lockfile(self, program: str) -> str | None:
        return "uv.lock" if program == "uv" else None

    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        new = git(repo, "log", "--patch", "--format=%H", f"{shas.base}..{shas.head}")
        return [finding("app.py")] if SECRET in new else []

    def redact(self, text: str) -> str:
        return text.replace(SECRET, "[oculto]")

    def learn(self, text: str) -> None: ...

    def export(self, events: Sequence[Event], steps: Sequence[StepMeasurement]) -> bool:
        if self.disk.read()["history_down"]:
            return False
        for event in events:
            self.disk.effect("exported", id=event.event_id, name=event.name, project=event.data.get("project_id"))
        return True

    def search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        raise AssertionError("não usado")


class MortalRegistry:
    """O registro de verdade, com um ponto em que o processo morre. Cada ponto mata uma vez só."""

    def __init__(self, inner: Any, kind: str, point: str, mark: Path) -> None:
        self._inner = inner
        name, _, step = kind.partition("@")
        self._kind, self._step = ActionKind(name), step
        self._point = CrashPoint(point)
        self._mark = mark

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _die(self, key: ActionKey, point: CrashPoint) -> None:
        chosen = key.kind is self._kind and self._step in ("", key.step)
        if chosen and point is self._point and not self._mark.exists():
            self._mark.write_text(json.dumps([key.kind, point]))
            os.kill(os.getpid(), signal.SIGKILL)

    def begin_action(self, lease: Lease, key: ActionKey, request_sha256: str) -> ActionRecord:
        self._die(key, CrashPoint.BEFORE_INTENT)
        record: ActionRecord = self._inner.begin_action(lease, key, request_sha256)
        self._die(key, CrashPoint.AFTER_INTENT)
        return record

    def finish_action(
        self, lease: Lease, key: ActionKey, status: ActionStatus, external_id: str | None, error: str | None
    ) -> None:
        self._die(key, CrashPoint.AFTER_EFFECT)
        self._inner.finish_action(lease, key, status, external_id, error)
        self._die(key, CrashPoint.AFTER_RECORD)


class ShortLivedRegistry:
    """Morre depois de um número fixo de chamadas, em toda vida. Serve para cair em pontos que ninguém escolheu."""

    def __init__(self, inner: Any, calls: int) -> None:
        self._inner = inner
        self._left = calls

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._inner, name)
        if name in ("acquire", "release", "get_run"):
            return found

        def counted(*args: Any) -> Any:
            self._left -= 1
            if self._left <= 0:
                os.kill(os.getpid(), signal.SIGKILL)
            return found(*args)

        return counted


class DyingAt:
    """Uma porta do executor que morre uma vez, antes ou depois de uma chamada. `label` a escolhe por um argumento."""

    def __init__(self, inner: Any, method: str, label: str, when: str, mark: Path) -> None:
        self._inner = inner
        self._method = method
        self._label = label
        self._when = when
        self._mark = mark

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._inner, name)
        if name != self._method:
            return found

        def call(*args: Any) -> Any:
            chosen = not self._mark.exists() and any(self._label in str(arg) for arg in args)
            if chosen:
                self._mark.write_text(json.dumps([name, self._when]))
            if chosen and self._when == "before":
                os.kill(os.getpid(), signal.SIGKILL)
            done = found(*args)
            if chosen:
                os.kill(os.getpid(), signal.SIGKILL)
            return done

        return call


# --------------------------------------------------------------------------- o mundo


class World:
    def __init__(self, root: Path) -> None:
        self.disk = Disk(root)
        self.clock = FastClock(self.disk)
        self.person = open_person_registry(self.disk.home, self.clock)
        self.registry: Any = open_executor_registry(self.disk.home, self.clock)
        self.orca: Any = FakeOrca(self.disk, self.clock)
        self.workspace: Any = GitWorkspace()
        self.repo = root / "repo"  # a pasta da pessoa
        self.sleeps = 0
        self.max_sleeps = 4000
        self.before_sleep: Callable[[], None] = lambda: None
        self.clock.on_sleep = self._person_acts

    @property
    def run_id(self) -> str:
        return str(self.disk.read()["run_id"])

    @property
    def run(self) -> Run:
        run = self.person.get_run(self.run_id)
        assert run is not None
        return run

    @property
    def folder(self) -> Path:
        return self.disk.home / "runs" / self.run_id

    @property
    def worktree(self) -> Path:
        return self.disk.root / "worktrees" / f"{self.run_id}-build"

    def branches(self) -> list[str]:
        return git(self.repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()

    def worktrees(self) -> list[str]:
        """Os que a factory abriu, pelo nome."""
        return sorted(path.name for path in (self.disk.root / "worktrees").glob("*"))

    def ports(self) -> Ports:
        guards = FakeGuards(self.disk)
        verifiers = {
            kind: FakeVerifier(kind, self.disk) for kind in (StepName.REVIEW, StepName.TEST, StepName.SECURITY)
        }
        return Ports(
            home=self.disk.home,
            assets=self.disk.root / "assets",
            registry=self.registry,
            harnesses={"claude-code": FakeHarness(self.disk)},
            orca=self.orca,
            workspace=self.workspace,
            history=guards,
            clock=self.clock,
            verifiers=verifiers,
            packages=guards,
            secrets=guards,
            redactor=guards,
            access_rule=_access_rule,
        )

    def execute(self) -> Run:
        """Roda o executor até o fim do run, ou até ele esperar alguém que não vai agir."""
        self.sleeps = 0
        with contextlib.suppress(Stuck):
            run_executor(self.ports(), self.run_id)
        return self.run

    def _person_acts(self) -> None:
        """A pessoa responde pelo registro dela, com as opções que a decisão mostra."""
        self.before_sleep()
        self.sleeps += 1
        state = self.disk.read()
        for decision in self.person.open_decisions(self.run_id):
            answers = state["answers"].get(decision.kind, [])
            if answers:
                option, fields = answers.pop(0)
                self.disk.write(state)
                self.answer(decision.decision_id, decision.subject_sha256, option, fields)
                return
        idle = self.run.state in (RunState.WAITING_PERSON, RunState.REVIEW_GATE, RunState.UAT_GATE)
        if (idle and self.sleeps > 10) or self.sleeps > self.max_sleeps:
            raise Stuck(self.run.state)

    def decisions(self) -> list[DecisionKind]:
        return [decision.kind for decision in self.person.open_decisions(self.run_id)]

    def decide(self, option: str, **fields: str) -> None:
        """Responde à única decisão aberta que tem esta opção."""
        (decision,) = [item for item in self.person.open_decisions(self.run_id) if option in item.options]
        self.answer(decision.decision_id, decision.subject_sha256, option, fields)

    def rows(self, query: str) -> list[tuple[Any, ...]]:
        with contextlib.closing(sqlite3.connect(self.disk.home / "factory.db")) as database, database:
            return database.execute(query).fetchall()

    def started(self, name: str) -> list[dict[str, Any]]:
        return [item for item in self.disk.effects("agent_start") if f"/{name}/" in item["title"]]

    def answer(self, decision_id: str, subject: str, option: str, fields: Mapping[str, str] | None = None) -> None:
        self.person.answer(PersonAnswer(decision_id, subject, option, fields or {}, "cliente", self.clock.now()))

    def approve_plan(self, revision: int, gates: str) -> None:
        source = self.repo / "specs" / FEATURE
        frozen = self.folder / "frozen" / str(revision)
        frozen.mkdir(parents=True)
        for path in source.iterdir():
            (frozen / path.name).write_bytes(path.read_bytes())
        decision = self.person.open_plan_decision(self.run_id, plan_snapshot(frozen, revision, Gates()))
        fields = {"review_gate": gates, "uat_gate": gates}
        self.answer(decision.decision_id, decision.subject_sha256, decision.options[0], fields)


def _access_rule(kind: AccessKind, target: str, extra: Sequence[ExtraAccess]) -> AccessStatus:
    rules = {"proibido": AccessStatus.DENIED_BY_RULE, "pypi.org": AccessStatus.GRANTED_BY_RULE}
    return rules.get(target, AccessStatus.PENDING_PERSON)


def create(root: Path, gates: str = "auto", max_rounds: int = 5, **state: object) -> World:
    """Projeto preparado, plano aprovado e nenhum executor ainda."""
    disk = Disk(root)
    for folder in (disk.sim, disk.home, root / "assets" / "team-factory" / "agents"):
        folder.mkdir(parents=True)
    for role in AgentRole:
        (root / "assets" / "team-factory" / "agents" / f"{role}.md").write_text(
            f"---\nname: {role}\nskills:\n  - test\n---\nVocê é {role}.\n"
        )
    (root / "repo").mkdir()
    git(root / "repo", "init", "--quiet", "--initial-branch=main")
    base = commit(root / "repo", {"app.py": "um\n", "uv.lock": "trava da base"}, "início")
    source = root / "repo" / "specs" / FEATURE  # solto, como a conversa o deixa
    source.mkdir(parents=True)
    for path in PLAN.iterdir():
        text = path.read_text().replace("max_rounds: 5", f"max_rounds: {max_rounds}")
        (source / path.name).write_text(text.replace(TABLE, COMMANDS))
    world: dict[str, Any] = {
        "terminals": {}, "opened": 0, "script": {}, "answers": {}, "leaks": {}, "agent_ms": 60_000,
        "packages_down": 0, "history_down": False, "run_id": "",
    }  # fmt: skip
    disk.write(world | state)
    result = World(root)
    project = result.person.save_project(root / "repo", base)
    run = result.person.create_draft(project.project_id, root / "repo", FEATURE, "listar os itens", "main")
    disk.change(run_id=run.run_id)
    result.approve_plan(1, gates)
    return result


def main(arguments: Sequence[str]) -> None:
    root = Path(arguments[0])
    world = World(root)
    if arguments[2:3] == ["every"]:
        world.registry = ShortLivedRegistry(world.registry, int(arguments[3]))
    elif arguments[2:3] == ["at"]:  # at porta.chamada@argumento before|after
        port, _, rest = arguments[3].partition(".")
        method, _, label = rest.partition("@")
        mark = world.disk.sim / "crashed"
        setattr(world, port, DyingAt(getattr(world, port), method, label, arguments[4], mark))
    elif arguments[2:]:
        mark = world.disk.sim / "crashed"
        world.registry = MortalRegistry(world.registry, arguments[2], arguments[3], mark)
    world.execute()


if __name__ == "__main__":
    main(sys.argv[1:])
