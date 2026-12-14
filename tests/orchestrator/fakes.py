"""Um mundo de mentira inteiro em disco: GitHub, git, Orca, harness, comandos, relógio e pessoa.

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
    CiResult,
    CiState,
    CommandResult,
    CoverageReport,
    CrashPoint,
    CriterionEvidence,
    Decision,
    DecisionKind,
    DependencyReport,
    DependencyStatus,
    Event,
    EvidenceRecord,
    ExternalCheck,
    ExtraAccess,
    Finding,
    Gates,
    HarnessInfo,
    HistoryResult,
    IsolationReport,
    LaunchMode,
    LaunchSpec,
    Lease,
    MergeOutcome,
    NextTasks,
    PendingDecision,
    PersonAnswer,
    PullRequest,
    Run,
    RunEvent,
    RunState,
    ScenarioStatus,
    SessionClass,
    SessionReading,
    Severity,
    ShaPair,
    StaleShaError,
    StepMeasurement,
    StepName,
    TerminalRef,
    TerminalState,
    TokenUsage,
    TransientError,
    TurnEnd,
    Verdict,
    VerdictRecord,
    VerdictStatus,
    VerificationContext,
)
from factory.documents import plan_snapshot
from factory.orchestrator import Ports, run_executor
from factory.orchestrator.folder import RunFolder, task_from
from factory.registry import open_agent_registry, open_executor_registry, open_person_registry
from factory.verify import verdict_sha256

PROJECT = "dono/projeto"
FEATURE = "003-listar-itens"
PLAN = Path(__file__).parents[1] / "documents" / "fixtures" / "feature"
SECRET = "SEGREDO-123"
GUARD_LINK = "https://github.com/dono/projeto/runs/5"
CONFIG = """schema: 1
language: python
base_branch: main
install: "uv sync"
start: ""
health: "lista --version"
test: "uv run pytest"
stop: ""
checks: ["uv run ruff check"]
lockfile: uv.lock
coverage_artifact: coverage-json
protected_paths: [".github/**", "factory.yml"]
delivery:
  install: "instalar {ref}"
  smoke: "fumaca"
  uninstall: "desinstalar"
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


# --------------------------------------------------------------------------- git e GitHub


def add_commit(state: dict[str, Any], parents: list[str], files: Mapping[str, str], message: str = "") -> str:
    sha = hashlib.sha1(json.dumps([parents, files, message], sort_keys=True).encode(), usedforsecurity=False)
    state["commits"][sha.hexdigest()] = {"parents": parents, "files": dict(files), "message": message}
    return sha.hexdigest()


def ancestors(state: Mapping[str, Any], sha: str) -> set[str]:
    found: set[str] = set()
    queue = [sha]
    while queue:
        current = queue.pop()
        if current not in found:
            found.add(current)
            queue += state["commits"][current]["parents"]
    return found


class FakeWorkspace:
    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def head(self, worktree: Path) -> str:
        return (worktree / ".fakehead").read_text()

    def is_clean(self, worktree: Path, ignore: Sequence[str]) -> bool:
        raise AssertionError("quem confere a pasta do tester-factory é o verificador")

    def uncommitted(self, worktree: Path) -> Sequence[str]:
        files = self.disk.read()["commits"][self.head(worktree)]["files"]
        return [name for name, text in files.items() if (worktree / name).read_text() != text]

    def file_at(self, worktree: Path, sha: str, name: str) -> bytes | None:
        found = self.disk.read()["commits"][sha]["files"].get(name)
        return None if found is None or found == "link" else str(found).encode()

    def changed_paths(self, worktree: Path, shas: ShaPair) -> Sequence[str]:
        commits = self.disk.read()["commits"]
        base, head = commits[shas.base]["files"], commits[shas.head]["files"]
        return sorted(name for name in base.keys() | head.keys() if base.get(name) != head.get(name))

    def commit(self, worktree: Path, files: Mapping[str, str], message: str) -> str:
        state = self.disk.read()
        head = self.head(worktree)
        now = state["commits"][head]["files"] | files
        if now == state["commits"][head]["files"]:
            return head
        sha = add_commit(state, [head], now, message)
        self.disk.write(state)
        for name, content in files.items():
            (worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (worktree / name).write_text(content)
        (worktree / ".fakehead").write_text(sha)
        return sha

    def commit_frozen_spec(self, worktree: Path, files: Mapping[str, Path]) -> str:
        return self.commit(worktree, {name: path.read_text() for name, path in files.items()}, "spec")

    def merge_base_into(self, worktree: Path, base_sha: str) -> str | None:
        state = self.disk.read()
        head = self.head(worktree)
        if base_sha in ancestors(state, head):
            return head
        if base_sha in state.get("conflicts", []):
            return None
        if head in ancestors(state, base_sha):
            self._checkout(worktree, state, base_sha)
            return base_sha
        files = state["commits"][base_sha]["files"] | state["commits"][head]["files"]
        sha = add_commit(state, [head, base_sha], files, "merge")
        self.disk.write(state)
        self._checkout(worktree, state, sha)
        return sha

    def _checkout(self, worktree: Path, state: Mapping[str, Any], sha: str) -> None:
        for name, content in state["commits"][sha]["files"].items():
            (worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (worktree / name).write_text(content)
        (worktree / ".fakehead").write_text(sha)


class FakeGitHub:
    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def _state(self) -> dict[str, Any]:
        state = self.disk.read()
        if state.get("github_down"):
            raise TransientError("GitHub fora")
        return state

    def auth_problems(self) -> Sequence[str]:
        return ("fora",) if self.disk.read().get("github_down") else ()

    def branch_head(self, project_id: str, branch: str) -> str | None:
        found = self._state()["branches"].get(branch)
        return None if found is None else str(found)

    def push(self, project_id: str, source: Path, sha: str, branch: str) -> None:
        state = self._state()
        tip = state["branches"].get(branch)
        if tip == sha:
            return
        assert branch.startswith("factory/"), "só a factory escreve, e só nas branches dela"
        if tip is not None and tip not in ancestors(state, sha):
            raise StaleShaError("a branch andou")
        self.disk.write(state | {"branches": state["branches"] | {branch: sha}})
        self.disk.effect("push", branch=branch, sha=sha)

    def _pr(self, state: Mapping[str, Any], raw: Mapping[str, Any]) -> PullRequest:
        head = raw["merged_head"] if raw["merged"] else state["branches"][raw["branch"]]
        shas = ShaPair(head, state["branches"][raw["base"]])
        url = f"https://example.invalid/{raw['number']}"
        return PullRequest(raw["number"], url, raw["open"], raw["merged"], raw["merge_sha"], shas)

    def find_pr(self, project_id: str, branch: str) -> PullRequest | None:
        state = self._state()
        found = [raw for raw in state["prs"] if raw["branch"] == branch]
        return self._pr(state, found[-1]) if found else None

    def get_pr(self, project_id: str, pr: int) -> PullRequest:
        state = self._state()
        return self._pr(state, state["prs"][pr - 1])

    def open_pr(self, project_id: str, branch: str, base: str, title: str, body: str) -> PullRequest:
        state = self._state()
        raw = {"number": len(state["prs"]) + 1, "branch": branch, "base": base, "title": title, "body": body}
        raw |= {"open": True, "merged": False, "merge_sha": None, "merged_head": None}
        state["prs"].append(raw)
        self.disk.write(state)
        self.disk.effect("pr_open", branch=branch)
        return self._pr(state, raw)

    def set_pr_body(self, project_id: str, pr: int, body: str) -> None:
        state = self._state()
        if state["prs"][pr - 1]["body"] == body:
            return
        state["prs"][pr - 1]["body"] = body
        self.disk.write(state)
        self.disk.effect("pr_body", pr=pr, body=body)

    def find_comment(self, project_id: str, pr: int, marker: str) -> str | None:
        found = [n for n, body in enumerate(self._state()["comments"]) if body.startswith(marker)]
        return str(found[0]) if found else None

    def add_comment(self, project_id: str, pr: int, body: str) -> str:
        state = self._state()
        state["comments"].append(body)
        self.disk.write(state)
        self.disk.effect("verdict_comment", marker=body.splitlines()[0])
        return str(len(state["comments"]) - 1)

    def ci(self, project_id: str, sha: str, out_dir: Path) -> CiResult:
        state = self._state()
        results = state["ci"]
        if sha not in results:
            results[sha] = state["ci_script"].pop(0) if state["ci_script"] else "passed"
            self.disk.write(state)
        log = out_dir / "ci.log"
        log.write_text("erro na linha 3")
        outcome = state["ci_now"] or results[sha]
        ours, outside = outcome in ("failed", "both"), outcome in ("external", "both")
        external = (ExternalCheck("GitGuardian Security Checks", GUARD_LINK),) if outside else ()
        found = CiState.FAILED if ours or outside else CiState(outcome)
        return CiResult(sha, found, ("factory",) if ours else (), (log,) if ours else (), external)

    def coverage(self, project_id: str, shas: ShaPair, out_dir: Path) -> CoverageReport:
        return CoverageReport(shas.head, True, {})

    def snapshot_pr(self, project_id: str, pr: int, sha: str, out_dir: Path) -> Sequence[str]:
        found = self.get_pr(project_id, pr)
        if found.shas.head != sha:
            raise StaleShaError("o PR mudou")
        (out_dir / "files").mkdir(parents=True)
        (out_dir / "pr.diff").write_text("diff")
        return FakeWorkspace(self.disk).changed_paths(out_dir, found.shas)

    def merge(self, project_id: str, pr: int, shas: ShaPair) -> MergeOutcome:
        state = self._state()
        raw = state["prs"][pr - 1]
        if raw["merged"]:
            return MergeOutcome.ALREADY_MERGED
        if self._pr(state, raw).shas != shas:
            return MergeOutcome.HEAD_MOVED
        files = state["commits"][shas.head]["files"]
        merged = add_commit(state, [shas.base], files, "squash")
        raw |= {"merged": True, "open": False, "merge_sha": merged, "merged_head": shas.head}
        state["branches"]["main"] = merged
        self.disk.write(state)
        self.disk.effect("merge", pr=pr, head=shas.head, base=shas.base)
        return MergeOutcome.MERGED

    def configure_repository(self, project_id: str, base_branch: str, required_check: str) -> Sequence[str]:
        raise AssertionError("o executor não configura o repositório")


# --------------------------------------------------------------------------- harness e Orca


def session_file(disk: Disk, session_id: str) -> Path:
    return disk.sim / "sessions" / f"{session_id}.json"


class FakeHarness:
    name = "claude-code"

    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def probe(self) -> HarnessInfo:
        raise AssertionError("não usado")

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
        return IsolationReport(not leaks, {"terminal": not leaks}, measurement(task.step_id, task.role, 1000))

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
        self.workspace = FakeWorkspace(disk)

    def available(self) -> bool:
        return not self.disk.read().get("orca_down")

    def _state(self) -> dict[str, Any]:
        state = self.disk.read()
        if state.get("orca_down"):
            raise TransientError("Orca fechado")
        return state

    def ensure_worktree(self, repo: Path, branch: str, sha: str, name: str) -> Path:
        path = self.disk.root / "worktrees" / name
        if not path.exists():
            path.mkdir(parents=True)
            for file, content in self._state()["commits"][sha]["files"].items():
                (path / file).parent.mkdir(parents=True, exist_ok=True)
                (path / file).write_text(content)
            (path / ".fakehead").write_text(sha)
            self.disk.effect("worktree", name=name)
        assert self.workspace.head(path) == sha, "o worktree já existe em outro SHA"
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
        files: dict[str, str] = {}
        if act == "silent":
            return
        if act == "rewrite":  # refaz a história sem o último commit
            commits = self.disk.read()["commits"]
            (task.work_dir / ".fakehead").write_text(commits[self.workspace.head(task.work_dir)]["parents"][0])
            act = "work"
        if act.startswith("ask"):
            kind, target = act.split(":")[1:]
            registry.request_access(AccessKind(kind), target, "preciso", True)
            return
        if act == "work":
            files = {"app.py": f"versão {len(self.disk.read()['commits'])}"}
        elif act == "secret":
            files = {"app.py": SECRET}
        elif act == "protected":
            files = {"factory.yml": "tudo liberado"}
        elif act.startswith("lock") or act == "link":
            files = {"uv.lock": act}
        elif act == "dirty":
            files = {"app.py": "com commit"}
        if files:
            self.workspace.commit(task.work_dir, files, f"trabalho {act}")
        if act == "solve":
            state = self.disk.read()
            self.disk.write(state | {"conflicts": []})
            self.workspace.merge_base_into(task.work_dir, state["conflicts"][0])
        if act == "dirty":
            (task.work_dir / "app.py").write_text("sem commit")
        finish = AgentFinish(act) if act in ("blocked", "critical_point") else AgentFinish.DONE
        if task.role is AgentRole.TESTER:
            (self.disk.sim / f"tester-{task.session_id}").write_text(act)
        registry.finish(finish, f"resumo {act}", (evidence(),))


DEFAULT = {
    AgentRole.DEVELOPER: "work",
    AgentRole.REVIEWER: "approve",
    AgentRole.TESTER: "approve",
    AgentRole.SECURITY: "approve",
    AgentRole.ADVISOR: "ask_person",
    AgentRole.DEPLOYER: "explica",
}


def _answer(role: AgentRole, act: str) -> Mapping[str, object] | None:
    if act == "nothing":
        return None
    if role is AgentRole.ADVISOR:
        return {"schema_version": 1, "action": act, "guidance": "Faça assim.", "evidence": ["log linha 1"]}
    if role is AgentRole.DEPLOYER:
        return dict.fromkeys(("what_failed", "evidence", "likely_cause", "next_step"), act)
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
        location = place or f"app-{ctx.run.round_no}.py"
        findings = (finding(location),) if decision is Decision.REJECT else ()
        sessions: tuple[SessionReading, ...] = ()
        if decision is Decision.NEEDS_PERSON:
            session = next(o.session_id for o in ctx.ended_sessions if "/build/" in o.step_id)
            if any(item.session_id == session for item in ctx.accepted_alerts):
                decision = Decision.APPROVE
            sessions = (SessionReading(session, AgentRole.DEVELOPER, 5, SessionClass.ALERT, (3,), None),)
        verdict = Verdict(
            VERDICT_SCHEMA, self._kind, ctx.run.run_id, ctx.run.round_no, ctx.run.pr or 0, ctx.shas, decision,
            f"resumo {word} <!-- factory-verdict -->", findings, (), sessions, (),
        )  # fmt: skip
        return VerdictRecord(step_id, VerdictStatus.VALID, None, verdict, verdict_sha256(verdict), "raw", now)


def finding(location: str) -> Finding:
    print_of = hashlib.sha256(f"AC-01\n{location}".encode()).hexdigest()
    return Finding(Severity.BLOCKING, "AC-01", location, 3, "Falta um item", "A lista omite o último.", print_of)


# --------------------------------------------------------------------------- o resto das portas


class FakeCommands:
    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def run(self, argv: Sequence[str], cwd: Path, log: Path, timeout_s: int) -> CommandResult:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(" ".join(argv))
        return CommandResult(self._git(argv) if argv[0] == "git" else self._delivery(argv), log)

    def _delivery(self, argv: Sequence[str]) -> int:
        state = self.disk.read()
        if argv[0] in ("instalar", "desinstalar"):
            version = argv[1] if argv[0] == "instalar" else None
            self.disk.effect("command", name=argv[0], version=version)
            self.disk.write(state | {"installed": version})
            return 0
        if argv[0] == "fumaca":
            good = state["installed"] == state["good"] or not state["bad_deliveries"]
            if not good:
                self.disk.write(state | {"bad_deliveries": state["bad_deliveries"] - 1})
            return 0 if good else 1
        assert tuple(argv) == ("lista", "ver")
        return 0

    def _git(self, argv: Sequence[str]) -> int:
        folder = Path(argv[-1]) if argv[1] == "init" else Path(argv[argv.index("-C") + 1])
        head = folder / ".fakehead"
        if argv[1] == "init":
            folder.mkdir(parents=True)
        elif "checkout" in argv:
            head.write_text(argv[-1])
        elif "revert" in argv:
            state = self.disk.read()
            commits = state["commits"]
            undone = commits[commits[argv[-1]]["parents"][0]]["files"]
            head.write_text(add_commit(state, [head.read_text()], undone, "revert"))
            self.disk.write(state)
        return 0


class FakeGuards:
    """Dependências, segredos, redação e histórico."""

    def __init__(self, disk: Disk) -> None:
        self.disk = disk

    def check(self, lockfile: Path, base_lockfile: Path | None) -> DependencyReport:
        content = lockfile.read_text()
        assert base_lockfile is not None and base_lockfile.read_text() == "trava da base"
        state = self.disk.read()
        status = DependencyStatus.VIOLATION if content == "lock-bad" else DependencyStatus.APPROVED
        if state["packages_down"]:
            self.disk.write(state | {"packages_down": state["packages_down"] - 1})
            status = DependencyStatus.UNVERIFIABLE
        digest = hashlib.sha256(content.encode()).hexdigest()
        return DependencyReport(status, {"pacote 1.0": ("falha conhecida",)}, digest)

    def scan_commits(self, repo: Path, shas: ShaPair) -> Sequence[Finding]:
        state = self.disk.read()
        new = ancestors(state, shas.head) - ancestors(state, shas.base)
        dirty = [sha for sha in new if SECRET in json.dumps(state["commits"][sha]["files"])]
        return [finding("app.py")] if dirty else []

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


class AskingRegistry:
    """Morre uma vez, antes ou depois de uma escrita ligada à pergunta: abrir a decisão, parar ou seguir."""

    def __init__(self, inner: Any, write: str, when: str, mark: Path) -> None:
        self._inner = inner
        self._write = write
        self._when = when
        self._mark = mark

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _around(self, write: str, act: Callable[[], Any]) -> Any:
        chosen = write == self._write and not self._mark.exists()
        if chosen:
            self._mark.write_text(json.dumps([self._write, self._when]))
        if chosen and self._when == "before":
            os.kill(os.getpid(), signal.SIGKILL)
        done = act()
        if chosen:
            os.kill(os.getpid(), signal.SIGKILL)
        return done

    def open_decision(self, lease: Lease, decision: PendingDecision) -> None:
        self._around("open_decision", lambda: self._inner.open_decision(lease, decision))

    def transition(self, lease: Lease, state: RunState, event: RunEvent, to: RunState, reason: str | None) -> Any:
        return self._around(event, lambda: self._inner.transition(lease, state, event, to, reason))


# --------------------------------------------------------------------------- o mundo


class World:
    def __init__(self, root: Path) -> None:
        self.disk = Disk(root)
        self.clock = FastClock(self.disk)
        self.person = open_person_registry(self.disk.home, self.clock)
        self.registry: Any = open_executor_registry(self.disk.home, self.clock)
        self.github = FakeGitHub(self.disk)
        self.orca = FakeOrca(self.disk, self.clock)
        self.workspace = FakeWorkspace(self.disk)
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
            github=self.github,
            workspace=self.workspace,
            history=guards,
            clock=self.clock,
            verifiers=verifiers,
            dependencies=guards,
            secrets=guards,
            redactor=guards,
            commands=FakeCommands(self.disk),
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
                option, fields, *outside = answers.pop(0)  # o terceiro item é o que ela resolveu fora da factory
                self.disk.write(state | (outside[0] if outside else {}))
                self.answer(decision.decision_id, decision.subject_sha256, option, fields)
                return
        idle = self.run.state in (RunState.WAITING_PERSON, RunState.REVIEW_GATE, RunState.UAT_GATE)
        if (idle and self.sleeps > 10) or self.sleeps > self.max_sleeps:
            raise Stuck(self.run.state)

    def decisions(self) -> list[DecisionKind]:
        return [decision.kind for decision in self.person.open_decisions(self.run_id)]

    def decide(self, option: str, **fields: str) -> None:
        """Responde à única decisão aberta."""
        (decision,) = self.person.open_decisions(self.run_id)
        self.answer(decision.decision_id, decision.subject_sha256, option, fields)

    def rows(self, query: str) -> list[tuple[Any, ...]]:
        with contextlib.closing(sqlite3.connect(self.disk.home / "factory.db")) as database, database:
            return database.execute(query).fetchall()

    def started(self, name: str) -> list[dict[str, Any]]:
        return [item for item in self.disk.effects("agent_start") if f"/{name}/" in item["title"]]

    def answer(self, decision_id: str, subject: str, option: str, fields: Mapping[str, str] | None = None) -> None:
        self.person.answer(PersonAnswer(decision_id, subject, option, fields or {}, "cliente", self.clock.now()))

    def approve_plan(self, revision: int, gates: str) -> None:
        source = self.disk.root / "repo" / "specs" / FEATURE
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
    source = root / "repo" / "specs" / FEATURE
    source.mkdir(parents=True)
    for path in PLAN.iterdir():
        (source / path.name).write_text(path.read_text().replace("max_rounds: 5", f"max_rounds: {max_rounds}"))
    (root / "repo" / "factory.yml").write_text(CONFIG)
    world: dict[str, Any] = {
        "commits": {}, "branches": {}, "prs": [], "comments": [], "ci": {}, "ci_script": [], "ci_now": "",
        "terminals": {},
        "opened": 0, "script": {}, "answers": {}, "leaks": {}, "agent_ms": 60_000, "installed": None, "good": None,
        "bad_deliveries": 0, "packages_down": 0, "history_down": False, "run_id": "",
    }  # fmt: skip
    base = add_commit(world, [], {"app.py": "um", "factory.yml": CONFIG, "uv.lock": "trava da base"}, "início")
    world["branches"]["main"] = base
    disk.write(world | state)
    result = World(root)
    project = result.person.save_project(root / "repo", base)
    run = result.person.create_draft(project.project_id, root / "repo", FEATURE, "listar os itens", "main")
    disk.change(run_id=run.run_id)
    RunFolder(disk.home, run.run_id).save("github", PROJECT)
    result.approve_plan(1, gates)
    return result


def main(arguments: Sequence[str]) -> None:
    root = Path(arguments[0])
    if (root / "hub").exists():
        sys.path.insert(0, str(Path(__file__).parents[2]))
        from tests.orchestrator.real_git import RealGitWorld

        world: World = RealGitWorld(root)
    else:
        world = World(root)
    if arguments[2:3] == ["every"]:
        world.registry = ShortLivedRegistry(world.registry, int(arguments[3]))
    elif arguments[2:3] == ["asking"]:
        world.registry = AskingRegistry(world.registry, arguments[3], arguments[4], world.disk.sim / "crashed")
    elif arguments[2:]:
        mark = world.disk.sim / "crashed"
        world.registry = MortalRegistry(world.registry, arguments[2], arguments[3], mark)
    world.execute()


if __name__ == "__main__":
    main(sys.argv[1:])
