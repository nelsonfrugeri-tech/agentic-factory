from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

from factory.contracts import (
    AgentRole,
    HistoryEntry,
    HistoryResult,
    InboxKind,
    Lease,
    RunState,
    ScenarioStatus,
    Step,
    StepName,
    StepStatus,
)
from factory.mcp_server.agent import build_agent_server
from factory.registry import open_agent_registry, open_executor_registry, open_person_registry

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
SHA = "a" * 40


class FakeClock:
    def now(self) -> datetime:
        return NOW

    def monotonic_ms(self) -> int:
        return 0

    def sleep(self, seconds: float) -> None: ...


class FakeHistory:
    def __init__(self) -> None:
        self.available = True
        self.asked: list[tuple[str, str, str | None, int]] = []

    def search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        self.asked.append((project_id, query, run_id, limit))
        return HistoryResult(self.available, (HistoryEntry("r-1", None, NOW, "erro antigo"),) * 30, False)


class Site:
    """Um run com duas etapas abertas: developer e tester."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.clock = FakeClock()
        person = open_person_registry(home, self.clock)
        project = person.save_project(home, SHA)
        self.run_id = person.create_draft(project.project_id, home, "001-x", "objetivo", "main").run_id
        self.executor = open_executor_registry(home, self.clock)
        self.lease: Lease = self.executor.acquire(self.run_id)
        self.history = FakeHistory()
        self.build = self.step(StepName.BUILD, AgentRole.DEVELOPER)
        self.test = self.step(StepName.TEST, AgentRole.TESTER)

    def step(self, name: StepName, role: AgentRole, status: StepStatus = StepStatus.RUNNING) -> str:
        step_id = f"{self.run_id}/{name}/0/1/main"
        unknown = {"session_id": None, "terminal_id": None, "harness": None, "model_requested": None, "effort": None}
        step = Step(
            step_id=step_id,
            run_id=self.run_id,
            name=name,
            role=role,
            round_no=0,
            sha=SHA,
            attempt=1,
            item="main",
            status=status,
            person_intervened=False,
            started_at=None,
            ended_at=None,
            **unknown,
        )
        self.executor.save_step(self.lease, step)
        return step_id

    def call(self, step_id: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async def talk() -> Any:
            registry = open_agent_registry(self.home, step_id, self.clock)
            server = build_agent_server(registry, self.history, "OWNER/REPO")  # type: ignore[arg-type]
            async with Client(server) as client:
                return await client.call_tool(tool, arguments)

        return dict(anyio.run(talk).structured_content)


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


def request(**change: Any) -> dict[str, Any]:
    reason = "a biblioteca X só existe ali"
    return {"kind": "registry", "target": "registry.example.org", "reason": reason, "blocking": False, **change}


def evidence(**change: Any) -> dict[str, Any]:
    record = {
        "path": "S-01/attempt-1.json",
        "sha256": "b" * 64,
        "sha": SHA,
        "command": ["uv", "run", "pytest"],
        "started_at": "2026-12-12T12:00:00Z",
        "ended_at": "2026-12-12T12:00:01Z",
        "exit_code": 0,
    }
    item = {"criterion": "AC-01", "status": "passed", "expected": "3 runs", "observed": "3 runs", "records": [record]}
    return {**item, **change}


def test_agent_tools_cannot_approve_or_name_the_step(site: Site) -> None:
    async def listed() -> Any:
        server = build_agent_server(open_agent_registry(site.home, site.build, site.clock), site.history, "OWNER/REPO")  # type: ignore[arg-type]
        async with Client(server) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: set(tool.input_schema["properties"]) for tool in anyio.run(listed)}
    assert tools == {
        "request_access": {"kind", "target", "reason", "blocking"},
        "access_status": {"request_id"},
        "search_history": {"query", "limit"},
        "finish_step": {"outcome", "summary", "evidence"},
    }


@pytest.mark.parametrize("tool", ["confirm_plan", "decide", "control_run", "prepare_project", "talk_to_agent"])
def test_person_tools_do_not_exist_for_the_agent(site: Site, tool: str) -> None:
    body = site.call(site.build, tool, {"run_id": site.run_id})
    assert body["error"]["code"] == "not_found"


def test_access_request_waits_and_belongs_to_one_step(site: Site) -> None:
    body = site.call(site.build, "request_access", request())
    assert body["data"]["status"] == "pending_person"
    mine = {"request_id": body["data"]["request_id"]}
    assert site.call(site.build, "access_status", mine)["data"]["status"] == "pending_person"
    other = site.call(site.test, "access_status", mine)
    unknown = site.call(site.test, "access_status", {"request_id": "acc-9999"})
    assert other == unknown and other["error"]["code"] == "not_found"


@pytest.mark.parametrize("change", [{"kind": "tudo"}, {"reason": "quero"}, {"target": None}, {"blocking": "talvez"}])
def test_bad_request_is_refused(site: Site, change: dict[str, Any]) -> None:
    assert site.call(site.build, "request_access", request(**change))["error"]["code"] == "invalid_input"


def test_history_is_limited_to_the_project(site: Site) -> None:
    body = site.call(site.build, "search_history", {"query": "erro", "limit": 20})
    assert len(body["data"]["entries"]) == 20
    assert site.history.asked == [("OWNER/REPO", "erro", None, 20)]
    assert site.call(site.build, "search_history", {"query": "erro", "limit": 21})["error"]["code"] == "invalid_input"
    site.history.available = False
    assert site.call(site.build, "search_history", {"query": "erro"})["error"]["code"] == "unavailable"


@pytest.mark.parametrize("who", ["build", "test"])
def test_finish_records_the_role_of_the_step(site: Site, who: str) -> None:
    arguments = {"outcome": "done", "summary": "pronto", "evidence": [evidence()]}
    assert site.call(getattr(site, who), "finish_step", arguments)["data"] == {"accepted": True}
    (item,) = site.executor.take_inbox(site.lease)
    assert (item.kind, item.step_id) == (InboxKind.AGENT_FINISH, getattr(site, who))
    (saved,) = item.payload["evidence"]  # type: ignore[misc]
    assert saved["producer"] == ("developer-factory" if who == "build" else "tester-factory")
    assert saved["status"] == ScenarioStatus.PASSED and saved["records"][0]["timed_out"] is False
    run = site.executor.get_run(site.run_id)
    assert run is not None and run.state is RunState.DRAFT


@pytest.mark.parametrize(
    "change",
    [
        {"records": []},
        {"status": "blocked", "records": []},
        {"producer": "reviewer-factory"},
        {"criterion": "tudo"},
        {"records": [{**evidence()["records"][0], "path": "../../segredo"}]},
        {"records": [{**evidence()["records"][0], "started_at": "2026-12-12T12:00:00"}]},
    ],
)
def test_incomplete_evidence_is_refused(site: Site, change: dict[str, Any]) -> None:
    arguments = {"outcome": "done", "summary": "pronto", "evidence": [evidence(**change)]}
    assert site.call(site.build, "finish_step", arguments)["error"]["code"] == "invalid_input"
    assert site.executor.take_inbox(site.lease) == []


def test_closed_step_accepts_nothing(site: Site) -> None:
    closed = site.step(StepName.BUILD, AgentRole.DEVELOPER, StepStatus.DONE)
    assert site.call(closed, "finish_step", {"outcome": "done", "summary": "de novo"})["error"]["code"] == "wrong_state"
    assert site.call(closed, "request_access", request())["error"]["code"] == "wrong_state"


# --------------------------------------------------------------------------- processo real


def test_agent_process_never_loads_the_person_server() -> None:
    script = (
        "import sys; from factory.mcp_server import serve_agent\n"
        "print(sorted(m for m in sys.modules if m.startswith('factory.mcp_server')))"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert "agent" in done.stdout
    for module in ("person", "forms", "desk", "hooks"):
        assert f"factory.mcp_server.{module}" not in done.stdout


def test_serves_over_stdio(site: Site, tmp_path: Path) -> None:
    script = tmp_path / "servidor.py"
    script.write_text(
        "import sys\nfrom datetime import UTC, datetime\nfrom pathlib import Path\n"
        "from factory.mcp_server import serve_agent\nfrom factory.registry import open_agent_registry\n"
        "class Clock:\n    def now(self): return datetime.now(UTC)\n"
        "serve_agent(open_agent_registry(Path(sys.argv[1]), sys.argv[2], Clock()), None, 'OWNER/REPO')\n",
        encoding="utf-8",
    )
    server = StdioServerParameters(command=sys.executable, args=[str(script), str(site.home), site.build])

    async def talk() -> Any:
        with anyio.fail_after(30):
            async with Client(server) as client:
                return await client.call_tool("finish_step", {"outcome": "blocked", "summary": "falta acesso"})

    assert anyio.run(talk).structured_content == {"ok": True, "data": {"accepted": True}}
    assert site.executor.take_inbox(site.lease)[0].payload["outcome"] == "blocked"
