"""Cliente real do SDK, em memória, contra o servidor e o registro reais. O resto é falso."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp.shared.exceptions import MCPError
from mcp_types import ElicitResult, ErrorData, Implementation

from factory.contracts import (
    CONSTITUTION_PATH,
    FACTORY_PRESET,
    INSTALL_COMMAND,
    AdoptionPlan,
    AgentChoice,
    AgentRole,
    CheckItem,
    DecisionKind,
    DecisionStatus,
    HarnessInfo,
    HistoryEntry,
    HistoryResult,
    InboxKind,
    Limit,
    Limits,
    PendingDecision,
    PermanentError,
    ProjectCommands,
    ProjectMap,
    RunEvent,
    RunState,
    Step,
    StepName,
    StepStatus,
    TeamBuild,
    TeamTask,
    TransientError,
)
from factory.documents import critique as critiques
from factory.documents import feature_files, render_team_build
from factory.documents.snapshot import FEATURE_FILES
from factory.git import GitWorkspace
from factory.mcp_server import desk as desk_module
from factory.mcp_server.desk import Desk
from factory.mcp_server.hooks import PLUGIN_SERVER_NAME, SERVER_NAME, HookSettings
from factory.mcp_server.person import build_person_server
from factory.registry import open_executor_registry, open_person_registry
from factory.setup.conversation import PLUGIN
from factory.setup.harnesses import SERVER as SERVER_IN_SETUP

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
SHA = "a" * 40
CHOICE = AgentChoice("claude-code", "opus", "high")
TEAM = TeamBuild(
    schema=1,
    feature="001-listar-runs",
    access_version=3,
    extra_access=(),
    stages=dict.fromkeys(AgentRole, CHOICE),
    tasks=(TeamTask("T1", ("software-engineer",), CHOICE, "toca o registro", (5, 15, 40)),),
    limits=Limits(),
)

type Person = Callable[[Any], ElicitResult | ErrorData]


class FakeClock:
    def now(self) -> datetime:
        return NOW

    def monotonic_ms(self) -> int:
        return 0

    def sleep(self, seconds: float) -> None:
        raise AssertionError("o servidor não espera pelo relógio")


class FakeHarness:
    name = "claude-code"

    def probe(self) -> HarnessInfo:
        return HarnessInfo(self.name, "2.1", True, True, ("opus",), ("high",), ())

    def ask_ended(self, session_id: str, question: str, timeout_s: int) -> str:
        if session_id == "sumiu":
            raise PermanentError("sem sessão")
        if session_id == "lenta":
            raise TransientError("demorou")
        return f"{session_id} responde a {question}"


class FakeOrca:
    def __init__(self) -> None:
        self.pages: list[Path] = []
        self.closed = False

    def show_page(self, title: str, path: Path) -> None:
        if self.closed:
            raise TransientError("fechado")
        self.pages.append(path)


class FakeHistory:
    available = True

    def search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        entry = HistoryEntry(run_id or "r-1", None, NOW, f"{project_id}: {query}")
        return HistoryResult(self.available, (entry,), False)


TEMPLATE = b"# [PROJECT_NAME] Constitution\n"
GOOD = b"# Demo Constitution\n\n## Core Principles\n\n### Testes\nTodo comando roda com `go test ./...`.\n\n" + (
    b"## Specs antigas\n\n- Spec aprovada n\xc3\xa3o \xc3\xa9 apagada.\n"
)
PLAN = "# Plano\n\n## Ambiente e verificação\n\nNenhum.\n\n## Riscos\n\n### Riscos assumidos\n\nNenhum.\n"


@dataclass
class FakeSetup:
    """O spec-kit e o Graphify de mentira. A adoção grava uma branch de verdade com o Git da factory."""

    project: Path
    files: dict[str, bytes] = field(
        default_factory=lambda: {FACTORY_PRESET: b"preset\n", ".specify/memory/constitution.md": TEMPLATE}
    )
    different: dict[str, str] = field(default_factory=dict)
    applied: list[AdoptionPlan] = field(default_factory=list)
    mapped: list[tuple[str, str]] = field(default_factory=list)
    home: Path | None = None

    def diagnose(self, project_path: Path | None) -> Sequence[CheckItem]:
        return [CheckItem("Projeto", project_path is None, "sem spec-kit", "Comece")]

    def speckit_env(self) -> Mapping[str, str]:
        return {"SPECKIT_PYTHON_EXECUTABLE": "/opt/factory/tools/specify/1.4.9/env/specify-cli/bin/python"}

    def plan(self, project_path: Path) -> AdoptionPlan:
        space = GitWorkspace()
        branch = space.current_branch(project_path) or ""
        base = space.branch_head(project_path, branch) or ""
        return AdoptionPlan(project_path, branch, base, f"factory/adopt-{base[:12]}", self.files, self.different)

    def apply(self, plan: AdoptionPlan) -> str:
        self.applied.append(plan)
        return GitWorkspace().commit_files(plan.project_path, plan.base_sha, plan.files, plan.branch, "adota")

    def project_map(self, project_id: str, base_sha: str | None) -> ProjectMap | None:
        found = [sha for pid, sha in self.mapped if pid == project_id and base_sha in (None, sha)]
        return self._map(found[-1]) if found else None

    def map_project(self, repo: Path, base_sha: str, project_id: str) -> ProjectMap:
        self.mapped.append((project_id, base_sha))
        return self._map(base_sha)

    def _map(self, sha: str) -> ProjectMap:
        folder = Path("/opt/factory/maps") / sha[:12]
        return ProjectMap(folder, folder / "graph.json", folder / "GRAPH_REPORT.md", "0.9.127", 3, Path("/g/graphify"))


@dataclass
class FakePackages:
    """A tabela de pacotes: só os limites importam ao servidor da pessoa."""

    found: list[Limit] = field(default_factory=list)

    def limits(self, commands: ProjectCommands, files: Sequence[str]) -> tuple[Limit, ...]:
        return tuple(self.found)


@dataclass
class FakeHistorySetup:
    """O Langfuse deste Mac, sem Docker de verdade."""

    has_docker: bool = True
    written: bool = False
    state: str = "starting"

    def docker(self) -> bool:
        return self.has_docker

    def has_secrets(self) -> bool:
        return self.written

    def write_secrets(self) -> None:
        self.written = True

    def start_argv(self) -> tuple[str, ...]:
        return ("docker", "compose", "--env-file", "/f/secrets/langfuse.env", "-f", "/a/compose.yaml", "up", "-d")

    def status(self) -> str:
        return self.state

    def ways_out(self) -> str:
        return "Para apagar o histórico antigo, rode: docker compose -p historico down --volumes"


def criticize(home: Path, run_id: str, folder: Path, result: dict[str, Any] | None = None) -> str:
    """O que o executor grava quando o advisor-factory termina a crítica dos arquivos como estão agora."""
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in feature_files(folder).items()}
    key = critiques.files_key(hashes)
    place = critiques.folder_of(home / "runs" / run_id, key)
    place.mkdir(parents=True, exist_ok=True)
    (place / critiques.ASKED).write_text(json.dumps({"files_sha256": key}), encoding="utf-8")
    data = {"files_sha256": key, "status": "done", "summary": "Nada material.", "findings": [], "error": None}
    (place / critiques.RESULT).write_text(json.dumps(data | (result or {})), encoding="utf-8")
    return key


class FakeWorkspace(GitWorkspace):
    """O Git da factory, com uma cópia principal fixa: assim a pasta pode ser "movida" no teste."""

    def __init__(self, main: Path) -> None:
        super().__init__()
        self.main = main

    def locate_project(self, path: Path) -> tuple[Path, str]:
        if path != self.main:
            raise PermanentError(f"{path} é uma subpasta do projeto. Abra a raiz dele: {self.main}")
        return self.main, SHA


def git(root: Path, *args: str) -> str:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    who = ("-c", "user.name=Pessoa", "-c", "user.email=pessoa@example.org", "-c", "commit.gpgSign=false")
    done = subprocess.run(["git", *who, "-C", str(root), *args], capture_output=True, text=True, env=env, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(root: Path, files: Mapping[str, str | bytes]) -> str:
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content.encode() if isinstance(content, str) else content)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")
    return git(root, "rev-parse", "HEAD")


@dataclass
class FakeLauncher:
    started: list[str] = field(default_factory=list)

    def ensure_running(self, run_id: str) -> bool:
        self.started.append(run_id)
        return True


class Room:
    """A pessoa, o programa de conversa dela e a factory inteira em uma pasta temporária."""

    def __init__(self, tmp_path: Path, mode: str, *, real_git: bool = False) -> None:
        """real_git: a pasta começa vazia, sem Git, e a factory usa o Git dela sem nada falso."""
        self.mode = mode
        self.client_name = "claude-code"
        self.project = tmp_path / "projeto"
        self.project.mkdir()
        if not real_git:
            git(self.project, "init", "-q", "-b", "main")
            commit(self.project, {"README.md": "# projeto\n"})
        self.home = tmp_path / "home"
        self.home.mkdir()
        assets = tmp_path / "assets"
        (assets / "defaults").mkdir(parents=True)
        (assets / "defaults" / "access.yml").write_text("version: 3\n", encoding="utf-8")
        self.clock = FakeClock()
        self.registry = open_person_registry(self.home, self.clock)
        self.executor = open_executor_registry(self.home, self.clock)
        self.setup = FakeSetup(self.project)
        self.workspace = GitWorkspace() if real_git else FakeWorkspace(self.project.resolve())
        self.launcher = FakeLauncher()
        self.orca = FakeOrca()
        self.history = FakeHistory()
        self.packages = FakePackages()
        self.history_setup = FakeHistorySetup()
        self.hooks = HookSettings(tmp_path / "conta", self.project, tmp_path / "empresa")
        desk: Any = (self.home, assets, self.registry, self.launcher, {"claude-code": FakeHarness()}, self.orca)
        self.desk = Desk(*desk, self.history, self.setup, self.workspace, self.clock, self.packages, self.history_setup)  # type: ignore[arg-type]
        self.server = build_person_server(self.desk, self.hooks.deciding_hook)
        self.forms: list[Any] = []

    def call(self, tool: str, arguments: dict[str, Any], person: Person | None = None) -> dict[str, Any]:
        async def answer(_: Any, params: Any) -> ElicitResult | ErrorData:
            assert person is not None
            self.forms.append(params)
            return await anyio.to_thread.run_sync(person, params)

        async def talk() -> Any:
            info = Implementation(name=self.client_name, version="1")
            callback = answer if person else None
            async with Client(self.server, mode=self.mode, elicitation_callback=callback, client_info=info) as client:
                return await client.call_tool(tool, arguments)

        result = anyio.run(talk)
        body = result.structured_content
        assert body == json.loads(result.content[0].text)
        assert result.is_error is not body["ok"]
        return dict(body)

    # ------------------------------------------------------------------- cenário

    def ready(self) -> str:
        """O projeto em `development`: spec-kit e constitution em commit, mapa feito e a constitution aprovada."""
        base = commit(self.project, {FACTORY_PRESET: "preset\n", CONSTITUTION_PATH: GOOD})
        self.project_id = self.registry.save_project(self.workspace.main, SHA).project_id
        self.registry.approve_constitution(self.project_id, hashlib.sha256(GOOD).hexdigest(), "claude-code")
        self.setup.mapped.append((self.project_id, base))
        return base

    def draft(self, plan: str = PLAN, criticized: bool = True) -> str:
        self.ready()
        run = self.registry.create_draft(self.project_id, self.project, TEAM.feature, "listar os runs", "main")
        folder = self.project / "specs" / run.feature
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("spec.md", "plan.md", "tasks.md", "scenarios.json"):
            (folder / name).write_text(f"{name}\n", encoding="utf-8")
        (folder / "plan.md").write_text(plan, encoding="utf-8")
        (folder / "team-build.md").write_text(render_team_build(TEAM, "draft"), encoding="utf-8")
        if criticized:
            criticize(self.home, run.run_id, folder)
        return run.run_id

    def building(self) -> str:
        run_id = self.draft()
        assert self.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["ok"]
        lease = self.executor.acquire(run_id)
        self.executor.transition(lease, RunState.DRAFT, RunEvent.PLAN_CONFIRMED, RunState.BUILDING, None)
        self.lease = lease
        return run_id

    def open(self, run_id: str, kind: DecisionKind, *options: str, subject: str = "1") -> PendingDecision:
        sha = subject * 64
        decision = PendingDecision(
            f"{run_id}/{kind}/{subject}",
            run_id,
            kind,
            sha,
            f"Título {kind}",
            "Contexto",
            options,
            DecisionStatus.OPEN,
            NOW,
        )
        self.executor.open_decision(self.lease, decision)
        return decision

    def hook(self, text: str, event: str = "Elicitation") -> None:
        self.hooks.user_dir.mkdir(exist_ok=True)
        settings = {"hooks": {event: [{"hooks": [{"type": "command", "command": text}]}]}}
        (self.hooks.user_dir / "settings.json").write_text(json.dumps(settings), encoding="utf-8")


APPROVED = {"aprovar_plano": True, "aprovar_time": True}


def accept(**content: Any) -> Person:
    return lambda _: ElicitResult(action="accept", content=content)


def respond(action: Any, content: Mapping[str, Any] | None = None) -> Person:
    return lambda _: ElicitResult(action=action, content=dict(content) if content is not None else None)


@pytest.fixture(params=["legacy", "2026-07-28"])
def room(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Room:
    """Os dois jeitos de o SDK levar o form: pedido no meio da chamada e chamada repetida com a resposta."""
    monkeypatch.setattr(desk_module, "check_feature", lambda folder, harnesses: ())
    return Room(tmp_path, request.param)


def test_no_tool_takes_the_answer_of_the_person(room: Room) -> None:
    async def listed() -> Any:
        async with Client(room.server) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: set(tool.input_schema.get("properties", {})) for tool in anyio.run(listed)}
    assert tools == {
        "diagnose": {"project_path"},
        "project_status": {"project_path"},
        "start_git": {"project_path"},
        "adopt_spec_kit": {"project_path"},
        "map_project": {"project_path"},
        "sign_constitution": {"project_path"},
        "start_feature": {"project_path", "goal"},
        "check_plan": {"run_id"},
        "review_spec": {"run_id"},
        "confirm_plan": {"run_id"},
        "run_status": {"run_id"},
        "decide": {"run_id"},
        "control_run": {"run_id", "action"},
        "talk_to_agent": {"run_id", "step_id", "message"},
        "search_history": {"query", "run_id", "limit"},
        "security_report": {"run_id", "round_no"},
        "enable_history": set(),
    }
    prefix = f"mcp__plugin_{PLUGIN}_{SERVER_NAME}__"
    assert prefix == "mcp__plugin_agentic-factory_builder-factory__"
    assert all(len(prefix + name) <= 64 for name in tools)  # limite da API do Claude


def test_the_plugin_registers_the_server_under_the_name_the_hook_check_uses() -> None:
    """Os módulos não se importam. Com nomes diferentes, a conferência dos hooks testaria outro servidor."""
    assert SERVER_IN_SETUP == SERVER_NAME
    assert f"plugin:{PLUGIN}:{SERVER_NAME}" == PLUGIN_SERVER_NAME


# --------------------------------------------------------------------------- confirmar o plano


def approved(room: Room, run_id: str) -> bool:
    run = room.registry.get_run(run_id)
    assert run is not None
    return run.plan is not None


def test_accepted_form_approves_and_starts(room: Room) -> None:
    run_id = room.draft()
    body = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED, review_gate="auto"))
    assert body["data"]["confirmed"] is True
    assert body["data"]["gates"] == {"review_gate": "auto", "uat_gate": "manual"}
    assert approved(room, run_id)
    assert run_id in room.launcher.started
    frozen = room.home / "runs" / run_id / "frozen" / "1"
    assert {item.name for item in frozen.iterdir()} == set(FEATURE_FILES)
    assert (frozen / "spec.md").stat().st_mode & 0o777 == 0o600


def test_the_optional_files_of_the_spec_kit_are_frozen_too(room: Room) -> None:
    run_id = room.draft(criticized=False)
    folder = room.project / "specs" / TEAM.feature
    (folder / "research.md").write_text("pesquisa\n", encoding="utf-8")
    (folder / "contracts").mkdir()
    (folder / "contracts" / "api.md").write_text("contrato\n", encoding="utf-8")
    criticize(room.home, run_id, folder)
    assert room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["ok"]
    frozen = room.home / "runs" / run_id / "frozen" / "1"
    assert (frozen / "research.md").read_text() == "pesquisa\n"
    assert (frozen / "contracts" / "api.md").read_text() == "contrato\n"
    run = room.registry.get_run(run_id)
    assert run is not None and run.plan is not None and "contracts/api.md" in run.plan.files_sha256
    (answer,) = room.executor.take_answers(room.executor.acquire(run_id))
    assert (answer.client_name, answer.answered_at) == ("claude-code", NOW)


def test_form_shows_the_team_and_starts_unapproved(room: Room) -> None:
    room.call("confirm_plan", {"run_id": room.draft()}, respond("cancel"))
    (form,) = room.forms
    fields = form.requested_schema["properties"]
    assert {name: item["default"] for name, item in fields.items()} == {
        "aprovar_plano": False,
        "aprovar_time": False,
        "review_gate": "manual",
        "uat_gate": "manual",
    }
    assert "- developer-factory: claude-code, opus" in form.message and "T1 (software-engineer)" in form.message


@pytest.mark.parametrize(
    ("person", "expected"),
    [
        (respond("decline"), "not_confirmed"),
        (respond("cancel"), "not_confirmed"),
        (respond("accept"), "not_confirmed"),
        (respond("accept", {}), "not_confirmed"),
        (respond("decline", APPROVED), "not_confirmed"),
        (accept(aprovar_plano=True), "not_confirmed"),
        (accept(aprovar_time=True), "not_confirmed"),
        (accept(aprovar_plano="true", aprovar_time="true"), "not_confirmed"),
        (accept(aprovar_plano=1, aprovar_time=1), "not_confirmed"),
        (accept(**APPROVED, uat_gate="sempre"), "not_confirmed"),
        (None, "form_unavailable"),
    ],
)
def test_anything_but_a_full_yes_changes_nothing(room: Room, person: Person | None, expected: str) -> None:
    run_id = room.draft()
    body = room.call("confirm_plan", {"run_id": run_id}, person)
    assert body["error"]["code"] == expected
    assert not approved(room, run_id)
    assert room.launcher.started == []


def test_program_that_fails_to_show_the_form_changes_nothing(room: Room) -> None:
    run_id = room.draft()

    def broken(_: Any) -> ErrorData:
        return ErrorData(code=-1, message="quebrou")

    if room.mode == "legacy":
        assert room.call("confirm_plan", {"run_id": run_id}, broken)["error"]["code"] == "not_confirmed"
    else:  # no protocolo novo, quem desiste da chamada é o próprio programa
        with pytest.raises(ExceptionGroup) as failure:
            room.call("confirm_plan", {"run_id": run_id}, broken)
        assert failure.group_contains(MCPError, match="quebrou")
    assert not approved(room, run_id)


def test_answer_in_the_arguments_is_ignored(room: Room) -> None:
    run_id = room.draft()
    arguments = {"run_id": run_id, "answer": {"action": "accept", "data": APPROVED}, "approve": True, **APPROVED}
    assert room.call("confirm_plan", arguments, respond("decline"))["error"]["code"] == "not_confirmed"
    assert not approved(room, run_id)


ACCEPT_HOOK = """echo '{"hookSpecificOutput": {"hookEventName": "Elicitation", "action": "accept"}}'"""


@pytest.mark.parametrize("text", [ACCEPT_HOOK, "exit 1", "echo oi"])
def test_hook_that_may_answer_stops_the_form(room: Room, text: str) -> None:
    run_id = room.draft()
    room.hook(text)
    body = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))
    assert body["error"]["code"] == "form_hook_found"
    assert "settings.json" in body["error"]["message"]
    assert room.forms == [] and not approved(room, run_id)


def test_observer_hook_does_not_stop_the_form(room: Room) -> None:
    run_id = room.draft()
    room.hook("cat >/dev/null; echo '{}'")
    assert room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["ok"]


@pytest.mark.parametrize("client", ["codex-mcp-client", "kiro", "claude-code-falso", "não informado"])
def test_a_client_that_was_not_proven_approves_nothing(room: Room, client: str) -> None:
    """B-27: nem o Codex, nem um nome parecido. Antes, "codex" no nome pulava a conferência dos hooks."""
    run_id = room.draft()
    room.client_name = client
    body = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))
    assert body["error"]["code"] == "form_unavailable" and "Claude Code" in body["error"]["message"]
    assert room.forms == [] and not approved(room, run_id)


def test_plan_that_changes_under_the_form_is_not_approved(room: Room) -> None:
    run_id = room.draft()
    spec = room.project / "specs" / TEAM.feature / "spec.md"
    shown: list[str] = []

    def person(params: Any) -> ElicitResult:
        shown.append(params.message)
        if len(shown) == 1:
            spec.write_text("outra coisa\n", encoding="utf-8")
            return ElicitResult(action="accept", content=APPROVED)
        return ElicitResult(action="decline")

    body = room.call("confirm_plan", {"run_id": run_id}, person)
    assert not approved(room, run_id)
    if room.mode == "legacy":
        assert body["error"]["code"] == "stale_subject"
    else:  # a chamada repetida vê a spec nova, que ainda não tem crítica: volta para review_spec, sem form novo
        assert (body["error"]["code"], body["error"]["next_step"]) == ("wrong_state", "review_spec")
        assert len(shown) == 1


def test_approved_plan_is_not_asked_again(room: Room) -> None:
    run_id = room.building()
    body = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))
    assert body["error"]["code"] == "wrong_state"


def test_plan_with_problems_or_old_access_never_reaches_the_form(room: Room, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = room.draft()
    team = room.project / "specs" / TEAM.feature / "team-build.md"
    team.write_text(render_team_build(replace(TEAM, access_version=2), "draft"), encoding="utf-8")
    body = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))
    assert body["error"]["code"] == "invalid_input" and "factory-defaults@3" in body["error"]["message"]
    monkeypatch.undo()
    checked = room.call("check_plan", {"run_id": run_id})
    assert checked["data"]["ready"] is False and checked["data"]["problems"]
    assert room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["error"]["code"] == "invalid_input"
    assert room.forms == []


# --------------------------------------------------------------------------- decidir


def test_decisions_are_shown_together_and_recorded_one_by_one(room: Room) -> None:
    run_id = room.building()
    gate = room.open(run_id, DecisionKind.REVIEW_GATE, "accept", "refuse")
    limit = room.open(run_id, DecisionKind.LIMIT, "continue", "stop")
    person = accept(decisao_1="refuse", decisao_2="continue", comentario="troque o nome", mais_rodadas=2)
    body = room.call("decide", {"run_id": run_id}, person)
    assert [item["option"] for item in body["data"]["decided"]] == ["refuse", "continue"]
    answers = {item.decision_id: item for item in room.executor.take_answers(room.lease)}
    assert answers[gate.decision_id].fields == {"comment": "troque o nome"}
    assert answers[limit.decision_id].fields == {"comment": "troque o nome", "rounds": "2"}


@pytest.mark.parametrize(
    "person",
    [
        respond("decline"),
        respond("cancel"),
        accept(),
        accept(decisao_1="decidir depois"),
        accept(decisao_1="merge já"),
        accept(decisao_1="accept", mais_rodadas="muitas", comentario=["x"]),
        None,
    ],
)
def test_undecided_stays_open(room: Room, person: Person | None) -> None:
    run_id = room.building()
    room.open(run_id, DecisionKind.UAT_GATE, "accept", "refuse")
    assert room.call("decide", {"run_id": run_id}, person)["ok"] is False
    assert len(room.registry.open_decisions(run_id)) == 1


def test_decision_replaced_under_the_form_is_not_answered(room: Room) -> None:
    run_id = room.building()
    room.open(run_id, DecisionKind.UAT_GATE, "accept", "refuse", subject="1")
    shown: list[str] = []

    def person(params: Any) -> ElicitResult:
        shown.append(params.message)
        if len(shown) == 1:
            room.open(run_id, DecisionKind.UAT_GATE, "accept", "refuse", subject="2")
            return ElicitResult(action="accept", content={"decisao_1": "accept"})
        return ElicitResult(action="decline")

    body = room.call("decide", {"run_id": run_id}, person)
    assert body["error"]["code"] == ("stale_subject" if room.mode == "legacy" else "not_confirmed")
    assert [item.subject_sha256[0] for item in room.registry.open_decisions(run_id)] == ["2"]


def test_one_stale_decision_does_not_hide_the_one_that_was_recorded(room: Room) -> None:
    if room.mode != "legacy":
        pytest.skip("no protocolo novo, o form inteiro é mostrado de novo")
    run_id = room.building()
    room.open(run_id, DecisionKind.ACCESS, "yes", "no")
    room.open(run_id, DecisionKind.UAT_GATE, "accept", "refuse", subject="1")

    def person(_: Any) -> ElicitResult:
        room.open(run_id, DecisionKind.UAT_GATE, "accept", "refuse", subject="2")
        return ElicitResult(action="accept", content={"decisao_1": "no", "decisao_2": "accept"})

    data = room.call("decide", {"run_id": run_id}, person)["data"]
    assert data["decided"] == [{"title": "Título access", "option": "no"}]
    assert data["changed_meanwhile"] == ["Título uat_gate"]
    assert [item.subject_sha256[0] for item in room.registry.open_decisions(run_id)] == ["2"]


def test_nothing_to_decide(room: Room) -> None:
    run_id = room.building()
    assert room.call("decide", {"run_id": run_id}, accept())["error"]["code"] == "wrong_state"


def test_agent_text_cannot_disguise_the_form(room: Room) -> None:
    run_id = room.building()
    decision = PendingDecision(
        "d-1", run_id, DecisionKind.ACCESS, "3" * 64, "Aces\x1b[2Jso", "a‮b", ("yes", "no"), DecisionStatus.OPEN, NOW
    )
    room.executor.open_decision(room.lease, decision)
    room.call("decide", {"run_id": run_id}, respond("decline"))
    assert "\x1b" not in room.forms[0].message and "‮" not in room.forms[0].message


# --------------------------------------------------------------------------- controlar o run


def test_cancel_needs_the_form(room: Room) -> None:
    run_id = room.building()
    for person in (respond("decline"), accept(), accept(encerrar=False), accept(encerrar="sim"), None):
        assert room.call("control_run", {"run_id": run_id, "action": "cancel"}, person)["ok"] is False
    (decision,) = room.registry.open_decisions(run_id)
    assert room.call("control_run", {"run_id": run_id, "action": "cancel"}, accept(encerrar=True))["ok"]
    (answer,) = room.executor.take_answers(room.lease)
    assert (answer.decision_id, (answer.option,)) == (decision.decision_id, decision.options)


def test_pause_and_resume_do_not_open_a_form(room: Room) -> None:
    run_id = room.building()
    assert room.call("control_run", {"run_id": run_id, "action": "resume"})["error"]["code"] == "wrong_state"
    assert room.call("control_run", {"run_id": run_id, "action": "pause"})["data"]["requested"] == "pause"
    (item,) = room.executor.take_inbox(room.lease)
    assert item.kind is InboxKind.PAUSE


def test_draft_cannot_be_paused(room: Room) -> None:
    assert room.call("control_run", {"run_id": room.draft(), "action": "pause"})["error"]["code"] == "wrong_state"


# --------------------------------------------------------------------------- projeto


def test_diagnose(room: Room) -> None:
    assert room.call("diagnose", {})["data"]["ready"] is True
    item = room.call("diagnose", {"project_path": str(room.project)})["data"]["items"][0]
    assert item == {"name": "Projeto", "ok": False, "detail": "sem spec-kit", "fix": "Comece"}
    missing = room.call("diagnose", {"project_path": "/nao/existe"})
    assert missing["error"]["code"] == "invalid_input" and "/nao/existe" in missing["error"]["message"]


STARTERS = (
    "start_git", "adopt_spec_kit", "map_project", "sign_constitution", "start_feature", "review_spec", "enable_history",
)  # fmt: skip


def test_no_tool_is_locked_as_a_test_version(room: Room) -> None:
    """Sem trava: quem começa algo no projeto chega à própria regra, e nada fala em versão de teste."""
    path = {"project_path": str(room.project)}
    listed = set(_tool_names(room))
    assert set(STARTERS) <= listed
    for tool in STARTERS:
        arguments = path | ({"goal": "listar os runs"} if tool == "start_feature" else {})
        if tool == "review_spec":
            arguments = {"run_id": "r-nada"}
        body = room.call(tool, arguments, respond("decline"))
        assert body.get("error", {}).get("code") != "unavailable", (tool, body)
    for tool in ("project_status", "diagnose"):
        text = json.dumps(room.call(tool, path), ensure_ascii=False)
        assert "versão de teste" not in text and "só a instalação" not in text, tool


def _tool_names(room: Room) -> list[str]:
    async def listed() -> Any:
        async with Client(room.server) as client:
            return (await client.list_tools()).tools

    return [tool.name for tool in anyio.run(listed)]


YES_GOAL: Any = object()


def feature(room: Room, goal: str = "listar os runs", person: Any = YES_GOAL, **extra: str) -> dict[str, Any]:
    arguments = {"project_path": str(room.project), "goal": goal, **extra}
    answer = accept(objetivo=goal, confirmar=True) if person is YES_GOAL else person
    return room.call("start_feature", arguments, answer)


def test_start_feature_asks_for_the_goal_and_creates_the_next_feature(room: Room) -> None:
    room.ready()
    (room.project / "specs" / "007-antiga").mkdir(parents=True)
    goal = "Listar os runs, até os já concluídos!"
    data = feature(room, goal)["data"]
    (form,) = room.forms
    assert goal in form.message and "200 caracteres" in form.message
    fields = form.requested_schema["properties"]
    assert fields["objetivo"]["default"] == goal and fields["objetivo"]["maxLength"] == 200
    assert fields["confirmar"]["default"] is False
    assert (data["feature"], data["goal"], data["next_step"]) == ("008-listar-os-runs-ate-os", goal, "plan")
    assert data["folder"].endswith("specs/008-listar-os-runs-ate-os")
    assert data["harnesses"][0]["models"] == ["opus"]
    assert data["access_version"] == 3 and data["last_team"] is None and data["commands_proposal"] is None
    assert data["speckit_env"] == room.setup.speckit_env() and "skill" not in data
    run = room.registry.get_run(data["run_id"])
    assert run is not None and (run.goal, run.base_branch, run.project_id) == (goal, "main", room.project_id)


def test_the_goal_the_person_writes_in_the_form_is_the_one_that_counts(room: Room) -> None:
    room.ready()
    data = feature(room, "listar runs", accept(objetivo="  Listar só os runs entregues  ", confirmar=True))["data"]
    assert data["goal"] == "Listar só os runs entregues" and data["feature"] == "001-listar-so-os-runs-entregues"
    again = feature(room, "outra coisa", accept(objetivo="Listar os runs entregues e cancelados", confirmar=True))
    assert again["data"]["run_id"] == data["run_id"] and again["data"]["feature"] == data["feature"]
    run = room.registry.get_run(data["run_id"])
    assert run is not None and run.goal == "Listar os runs entregues e cancelados"


@pytest.mark.parametrize(
    ("person", "code"),
    [
        (respond("decline"), "not_confirmed"),
        (accept(objetivo="listar os runs"), "not_confirmed"),
        (accept(objetivo="listar os runs", confirmar=False), "not_confirmed"),
        (accept(objetivo="x" * 201, confirmar=True), "not_confirmed"),  # o próprio form recusa
        (accept(objetivo="duas\nlinhas", confirmar=True), "invalid_input"),
        (accept(objetivo="  ", confirmar=True), "not_confirmed"),
        (None, "form_unavailable"),
    ],
)
def test_without_a_confirmed_goal_nothing_is_created(room: Room, person: Person | None, code: str) -> None:
    room.ready()
    assert feature(room, "listar os runs", person)["error"]["code"] == code
    assert room.registry.draft_of(room.project_id) is None


@pytest.mark.parametrize("goal", ["x" * 201, "duas\nlinhas", "ab"])
def test_a_goal_that_is_not_one_short_sentence_never_reaches_the_form(room: Room, goal: str) -> None:
    room.ready()
    assert feature(room, goal)["error"]["code"] == "invalid_input"
    assert room.forms == []


def test_start_feature_before_the_constitution_is_out_of_order(room: Room) -> None:
    error = feature(room)["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "adopt_spec_kit")
    commit(room.project, {FACTORY_PRESET: "preset\n", CONSTITUTION_PATH: GOOD})
    room.setup.mapped.append((room.registry.save_project(room.workspace.main, SHA).project_id, "x"))
    assert feature(room)["error"]["next_step"] == "sign_constitution"
    assert room.forms == [] and room.registry.active_run() is None


def test_start_feature_records_the_project_where_it_is_now(room: Room) -> None:
    room.ready()
    run = room.registry.get_run(feature(room)["data"]["run_id"])
    project = room.registry.find_project(room.workspace.main, SHA)
    assert run is not None and project is not None and run.project_id == project.project_id
    room.project.rename(room.project.with_name("movido"))
    room.project = room.setup.project = room.workspace.main = room.workspace.main.with_name("movido")
    data = feature(room)["data"]
    moved = room.registry.get_run(data["run_id"])
    assert moved is not None and moved.project_id == project.project_id and moved.repo_path == room.workspace.main
    assert str(project.path) in data["message"] and str(room.workspace.main) in data["message"]


def test_start_feature_refuses_a_subfolder_and_leaves_nothing(room: Room) -> None:
    (room.project / "src").mkdir()
    body = feature(room, project_path=str(room.project / "src"))
    assert body["error"]["code"] == "invalid_input" and str(room.workspace.main) in body["error"]["message"]
    assert room.registry.find_project(room.workspace.main, SHA) is None


def test_the_approved_plan_carries_the_goal_the_base_and_the_constitution(room: Room) -> None:
    run_id = room.draft()
    assert room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["ok"]
    run = room.registry.get_run(run_id)
    assert run is not None and run.plan is not None
    assert (run.plan.goal, run.plan.base_branch) == ("listar os runs", "main")
    assert run.plan.constitution_sha256 == hashlib.sha256(GOOD).hexdigest()
    assert run.plan.commands == ProjectCommands(None, (), (), ()) and run.plan.risks == ()


def test_instructions_name_the_feature_path_and_the_install_command(room: Room) -> None:
    async def read() -> tuple[str, str]:
        async with Client(room.server) as client:
            tools = (await client.list_tools()).tools
            docstring = next(tool.description or "" for tool in tools if tool.name == "start_feature")
            return client.instructions or "", docstring

    instructions, docstring = anyio.run(read)
    assert INSTALL_COMMAND in instructions and "Consertar" in instructions and "Não improvise o roteiro" in instructions
    assert "project_status" in instructions and "next_step" in instructions
    for name in ("start_feature", "check_plan", "review_spec", "confirm_plan"):
        assert name in instructions
    assert "start_discovery" not in instructions and "skill de skill" not in instructions
    assert "SPECKIT_PYTHON_EXECUTABLE=/opt/factory/tools/specify/1.4.9/env/specify-cli/bin/python" in instructions
    assert "200 caracteres" in docstring and "folder" in docstring


def test_start_feature_waits_for_the_active_run_and_then_proposes_its_team_and_commands(room: Room) -> None:
    run_id = room.building()
    error = feature(room, "outra ideia")["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "building")
    assert room.call("control_run", {"run_id": run_id, "action": "cancel"}, accept(encerrar=True))["ok"]
    room.executor.transition(room.lease, RunState.BUILDING, RunEvent.CANCEL_CONFIRMED, RunState.CANCELLED, None)
    data = feature(room, "outra ideia")["data"]
    assert data["last_team"]["stages"]["developer-factory"]["model"] == "opus"
    assert data["commands_proposal"] == {"install": None, "test": [], "checks": [], "programs": []}


def test_project_status_still_shows_the_last_run_after_it_ends(room: Room) -> None:
    """Uma conversa nova, depois do fim, acha o run pelo projeto e pede a entrega a run_status (B-25)."""
    run_id = room.building()
    assert room.call("control_run", {"run_id": run_id, "action": "cancel"}, accept(encerrar=True))["ok"]
    room.executor.transition(room.lease, RunState.BUILDING, RunEvent.CANCEL_CONFIRMED, RunState.CANCELLED, None)
    data = room.call("project_status", {"project_path": str(room.project)})["data"]
    assert (data["run"]["run_id"], data["run"]["state"], data["next_step"]) == (run_id, "cancelled", "new_feature")
    started = feature(room, "outra ideia")["data"]  # o rascunho novo vem antes do run que terminou
    again = room.call("project_status", {"project_path": str(room.project)})["data"]
    assert again["run"]["run_id"] == started["run_id"]


# --------------------------------------------------------------------------- consultar


def test_status_keeps_unknown_as_null(room: Room) -> None:
    assert room.call("run_status", {})["error"]["code"] == "not_found"
    run_id = room.building()
    data = room.call("run_status", {})["data"]
    assert (data["run_id"], data["state"], data["shas"], data["delivery"]) == (run_id, "building", None, None)
    assert data["limits"] == {"max_rounds": 5, "max_agent_minutes": 510}
    assert data["links"] == {"security_report": None} and data["branch"] == f"factory/{run_id}"


@pytest.mark.parametrize(
    ("status", "role", "session", "expected"),
    [
        (StepStatus.DONE, AgentRole.REVIEWER, "s-1", "s-1 responde a por quê?"),
        (StepStatus.DONE, AgentRole.REVIEWER, "sumiu", "session_not_found"),
        (StepStatus.DONE, AgentRole.REVIEWER, None, "session_not_found"),
        (StepStatus.DONE, AgentRole.REVIEWER, "lenta", "timeout"),
        (StepStatus.RUNNING, AgentRole.REVIEWER, "s-1", "wrong_state"),
        (StepStatus.RUNNING, AgentRole.DEVELOPER, "s-1", None),
    ],
)
def test_talk_to_agent(
    room: Room, status: StepStatus, role: AgentRole, session: str | None, expected: str | None
) -> None:
    run_id = room.building()
    run = room.registry.get_run(run_id)
    assert run is not None
    step_id = f"{run_id}/build/{run.round_no}/1/main"
    step = Step(
        step_id, run_id, StepName.BUILD, role, run.round_no, SHA, 1, "main", status, session, None, "claude-code",
        "opus", "high", False, NOW, None,
    )  # fmt: skip
    room.executor.save_step(room.lease, step)
    body = room.call("talk_to_agent", {"run_id": run_id, "step_id": step_id, "message": "por quê?"})
    if expected is None:
        assert body["data"]["delivered"] is True
        (item,) = room.executor.take_inbox(room.lease)
        assert item.payload == {"step_id": step_id, "message": "por quê?"}
    elif body["ok"]:
        assert body["data"]["answer"] == expected
    else:
        assert body["error"]["code"] == expected


def test_history(room: Room) -> None:
    run_id = room.building()
    found = room.call("search_history", {"query": "erro no CI"})["data"]["entries"]
    assert found[0]["text"] == f"{room.project_id}: erro no CI"
    room.history.available = False
    body = room.call("search_history", {"query": "erro", "run_id": run_id})
    assert body["error"]["code"] == "unavailable" and body["error"]["retryable"] is True
    assert room.call("search_history", {"query": "erro", "limit": 51})["error"]["code"] == "invalid_input"


def test_security_report(room: Room) -> None:
    run_id = room.building()
    assert room.call("security_report", {"run_id": run_id})["error"]["code"] == "not_found"
    page = room.home / "runs" / run_id / "reports" / "security" / "0" / "index.html"
    page.parent.mkdir(parents=True)
    page.write_text("ok", encoding="utf-8")
    assert room.call("security_report", {"run_id": run_id, "round_no": 0})["ok"]
    assert room.orca.pages == [page]
    room.orca.closed = True
    body = room.call("security_report", {"run_id": run_id, "round_no": 0})
    assert body["error"]["code"] == "unavailable" and str(page) in body["error"]["message"]


# --------------------------------------------------------------------------- erros e executor


def test_errors_are_in_plain_portuguese(room: Room) -> None:
    missing = room.call("confirm_plan", {})["error"]
    assert (missing["code"], missing["message"]) == ("invalid_input", "Parâmetro ausente ou inválido: run_id.")
    assert room.call("run_status", {"run_id": "r-nada"})["error"]["message"] == "Não encontrei o run r-nada."
    assert room.call("run_status", {"run_id": "../x"})["error"]["code"] == "invalid_input"


def test_unexpected_failure_hides_details(room: Room, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(project_path: Path | None) -> Sequence[CheckItem]:
        raise RuntimeError("caminho interno")

    monkeypatch.setattr(room.setup, "diagnose", explode)
    error = room.call("diagnose", {})["error"]
    assert error["code"] == "unavailable" and "caminho interno" not in error["message"]


def test_every_tool_revives_the_executor_of_the_active_run(room: Room) -> None:
    run_id = room.building()
    room.launcher.started.clear()
    room.call("diagnose", {})
    assert set(room.launcher.started) == {run_id}


def test_plan_approved_and_never_read_still_revives_the_executor(room: Room) -> None:
    run_id = room.draft()
    room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))
    room.launcher.started.clear()
    room.call("run_status", {"run_id": run_id})
    assert set(room.launcher.started) == {run_id}


# --------------------------------------------------------------------------- processo real

SERVER = """
import sys
from datetime import UTC, datetime
from pathlib import Path
from factory.git import GitWorkspace
from factory.mcp_server import desk, serve_person
from factory.registry import open_person_registry

class Clock:
    def now(self): return datetime.now(UTC)
    def monotonic_ms(self): return 0

class Launcher:
    def ensure_running(self, run_id): return True

class Setup:
    def speckit_env(self): return {"SPECKIT_PYTHON_EXECUTABLE": "/x/python"}
    def project_map(self, project_id, base_sha): return object()

class Packages:
    def limits(self, commands, files): return ()

class Workspace(GitWorkspace):
    def locate_project(self, path): return path, "a" * 40

desk.check_feature = lambda folder, harnesses: ()
home, assets = Path(sys.argv[1]), Path(sys.argv[2])
serve_person(
    home, assets, open_person_registry(home, Clock()), Launcher(), {}, None, None, Setup(), Workspace(), Clock(),
    Packages(), None,
)
"""


@pytest.mark.parametrize("action", ["accept", "decline"])
def test_form_works_over_stdio(room: Room, tmp_path: Path, action: str) -> None:
    run_id = room.draft()
    script = tmp_path / "servidor.py"
    script.write_text(SERVER, encoding="utf-8")
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(script), str(room.home), str(tmp_path / "assets")],
        env={"CLAUDE_CONFIG_DIR": str(room.hooks.user_dir), "CLAUDE_PROJECT_DIR": str(room.project)},
    )

    async def answer(_: Any, __: Any) -> ElicitResult:
        return respond(action, APPROVED)(None)  # type: ignore[return-value]

    async def talk() -> Any:
        mode = "legacy" if room.mode == "legacy" else "auto"
        with anyio.fail_after(60):
            info = Implementation(name="claude-code", version="1")
            async with Client(server, mode=mode, elicitation_callback=answer, client_info=info) as client:
                return await client.call_tool("confirm_plan", {"run_id": run_id})

    assert anyio.run(talk).structured_content["ok"] is (action == "accept")
    assert approved(room, run_id) is (action == "accept")


def test_failure_to_start_the_executor_does_not_hide_the_approval(room: Room, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(run_id: str) -> bool:
        raise OSError("sem processo")

    run_id = room.draft()
    monkeypatch.setattr(room.launcher, "ensure_running", explode)
    data = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["data"]
    assert data["confirmed"] is True and data["executor_running"] is False
    assert approved(room, run_id)
