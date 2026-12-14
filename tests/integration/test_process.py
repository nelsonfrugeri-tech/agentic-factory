"""O executor em um processo só dele, aberto pela conversa. Aqui os programas de fora são falsos, e não os adaptadores.

O PATH tem só os falsos e o básico do sistema, sem `gh`: o claude e o orca da pessoa ficam fora do alcance.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from factory_world import World
from test_claude_code import FAKE as ESCAPE_TEST

from factory.adapters import SystemClock
from factory.contracts import DecisionKind, RunState, StepName
from factory.registry import open_executor_registry
from tests.git.git_samples import git, picture

HERE = Path(__file__).parent
DEADLINE_S = 180


class Conversation:
    """A conversa é outro processo: abre o executor com o lançador de verdade e fica viva até alguém a fechar."""

    CODE = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from factory import wiring\n"
        "from factory.adapters import SystemClock\n"
        "from factory.orchestrator import ProcessLauncher\n"
        "home = Path(sys.argv[1])\n"
        "launcher = ProcessLauncher(home, wiring.own_command('executor'), SystemClock())\n"
        "print(launcher.ensure_running(sys.argv[2]), flush=True)\n"
        "time.sleep(600)\n"
    )

    def __init__(self, home: Path) -> None:
        self._home = home
        self.open: list[subprocess.Popen[str]] = []

    def ensure_running(self, run_id: str) -> bool:
        command = [sys.executable, "-c", self.CODE, str(self._home), run_id]
        talk = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.open.append(talk)
        assert talk.stdout is not None
        return talk.stdout.readline() == "True\n"

    def close(self) -> None:
        """Fechar a janela do terminal: todo processo do grupo dela morre."""
        while self.open:
            talk = self.open.pop()
            os.killpg(talk.pid, signal.SIGKILL)
            talk.wait(10)


@pytest.fixture
def terminals(tmp_path: Path) -> Path:
    folder = tmp_path / "orca"
    (folder / "trees").mkdir(parents=True)
    return folder


@pytest.fixture
def conversation(factory_home: Path) -> Iterator[Conversation]:
    made = Conversation(factory_home)
    yield made
    made.close()


@pytest.fixture
def world(
    factory_home: Path,
    tmp_path: Path,
    terminals: Path,
    programs: Path,
    conversation: Conversation,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[World]:
    _put_programs_in_the_path(tmp_path / "programs", programs, terminals, monkeypatch)
    world = World(tmp_path, factory_home, SystemClock(), conversation)
    trusted = {"projects": {str(world.repo.resolve()): {"hasTrustDialogAccepted": True}}}
    (Path.home() / ".claude.json").write_text(json.dumps(trusted), encoding="utf-8")
    yield world
    for pid in _executors(world):
        with contextlib.suppress(ProcessLookupError):  # terminou sozinho
            os.killpg(pid, signal.SIGKILL)
    _wait(lambda: len(list(terminals.glob("*.done"))) == len(list(terminals.glob("*.log"))), 30)


def test_closing_the_conversation_does_not_stop_the_run(
    world: World, terminals: Path, conversation: Conversation
) -> None:
    """B-25: a pessoa aprova e fecha tudo. O run vai sozinho até o gate e, com a resposta, até a branch pronta."""
    world.confirm(review_gate="manual", uat_gate="auto")
    (pid,) = _executors(world)
    conversation.close()
    assert os.getsid(pid) == pid  # vivo, e fora da sessão da conversa
    assert _wait(lambda: len(world.person.open_decisions(world.run_id)) > 0), _said(terminals)

    (gate,) = world.person.open_decisions(world.run_id)
    assert gate.kind is DecisionKind.REVIEW_GATE, f"{gate.context}\n{_said(terminals)}"
    assert world.run.state is RunState.REVIEW_GATE
    events = open_executor_registry(world.home, SystemClock()).unexported_events(1000)  # sem Langfuse, a fila fica
    verdicts = {event.data["kind"]: event.data["decision"] for event in events if event.name == "verdict"}
    assert verdicts == dict.fromkeys(("review", "test", "security"), "approve")
    assert len(list(terminals.glob("*.log"))) >= 4  # developer, reviewer, tester e segurança, cada um no seu terminal
    assert _executors(world) == [pid] and os.getsid(pid) == pid  # continua vivo, à espera da pessoa

    world.decide("aceitar")
    conversation.close()
    assert _wait(lambda: world.run.state is RunState.DELIVERED), _log(world)
    run = world.run
    assert run.shas is not None and git(world.repo, "rev-parse", run.branch) == run.shas.head
    assert world.branches() == [run.branch, "main"]
    assert [path.name for path in (terminals / "trees").iterdir()] == [f"{run.run_id}-{StepName.BUILD}"]
    assert picture(world.repo) == world.before
    assert "delivery" in world.call("run_status")["data"]


def _put_programs_in_the_path(folder: Path, system: Path, terminals: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.mkdir()
    escape_test = folder / "escape_test.py"
    escape_test.write_text(ESCAPE_TEST, encoding="utf-8")
    start = f'#!/bin/sh\nexport FAKE_ORCA_DIR="{terminals}" FAKE_ESCAPE_TEST="{escape_test}"\nexec "{sys.executable}"'
    for name, options in (("claude", f'"{HERE / "fake_claude.py"}"'), ("orca", f'-I "{HERE / "fake_orca.py"}"')):
        (folder / name).write_text(f'{start} {options} "$@"\n', encoding="utf-8")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{system}")


def _executors(world: World) -> list[int]:
    return [int(pid) for pid in re.findall(r"executor aberto, processo (\d+)", _log(world))]


def _log(world: World) -> str:
    path = world.home / "runs" / world.run_id / "logs" / "executor.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _said(terminals: Path) -> str:
    """O que cada agente mostrou, para explicar uma falha."""
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(terminals.glob("*.log")))


def _wait(ready: Callable[[], bool], seconds: float = DEADLINE_S) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.2)
    return False
