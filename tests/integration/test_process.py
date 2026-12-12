"""O executor em um processo só dele, aberto pela conversa. Aqui os programas de fora são falsos, e não os adaptadores.

O PATH tem só os falsos e o básico do sistema: o claude, o orca e o gh da pessoa ficam fora do alcance.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from factory_world import World
from github_samples import script
from test_claude_code import FAKE as ESCAPE_TEST

from factory import wiring
from factory.adapters import SystemClock
from factory.contracts import DecisionKind, RunState
from factory.orchestrator import ProcessLauncher
from factory.registry import open_executor_registry

HERE = Path(__file__).parent
DEADLINE_S = 180


@pytest.fixture
def terminals(tmp_path: Path) -> Path:
    folder = tmp_path / "orca"
    (folder / "trees").mkdir(parents=True)
    return folder


@pytest.fixture
def world(factory_home: Path, tmp_path: Path, terminals: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    clock = SystemClock()
    launcher = ProcessLauncher(factory_home, wiring.own_command("executor"), clock)
    world = World(tmp_path, factory_home, clock, launcher)
    _put_programs_in_the_path(tmp_path / "programs", world, terminals, monkeypatch)
    trusted = {"projects": {str(world.hub.clone.resolve()): {"hasTrustDialogAccepted": True}}}
    (Path.home() / ".claude.json").write_text(json.dumps(trusted), encoding="utf-8")
    yield world
    for pid in _executors(world):
        os.killpg(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    _wait(lambda: len(list(terminals.glob("*.done"))) == len(list(terminals.glob("*.log"))), 30)


def test_executor_in_its_own_process_goes_from_the_plan_to_the_manual_gate(world: World, terminals: Path) -> None:
    world.confirm(review_gate="manual", uat_gate="auto")
    (pid,) = _executors(world)
    assert pid != os.getpid()
    assert _wait(lambda: len(world.person.open_decisions(world.run_id)) > 0), _said(terminals)

    (gate,) = world.person.open_decisions(world.run_id)
    assert gate.kind is DecisionKind.REVIEW_GATE, f"{gate.context}\n{_said(terminals)}"
    assert world.run.state is RunState.REVIEW_GATE
    events = open_executor_registry(world.home, SystemClock()).unexported_events(1000)  # sem Langfuse, a fila fica
    verdicts = {event.data["kind"]: event.data["decision"] for event in events if event.name == "verdict"}
    assert verdicts == dict.fromkeys(("review", "test", "security"), "approve")
    assert len(world.hub.effects("pr_open")) == 1
    assert world.hub.effects("merge") == []
    assert len(list(terminals.glob("*.log"))) >= 4  # developer, reviewer, tester e segurança, cada um no seu terminal
    assert os.waitpid(pid, os.WNOHANG) == (0, 0)  # continua vivo, à espera da pessoa


def _put_programs_in_the_path(folder: Path, world: World, terminals: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.mkdir()
    real_git = shutil.which("git")
    escape_test = folder / "escape_test.py"
    escape_test.write_text(ESCAPE_TEST, encoding="utf-8")
    start = f'#!/bin/sh\nexport FAKE_ORCA_DIR="{terminals}" FAKE_ESCAPE_TEST="{escape_test}"\nexec "{sys.executable}"'
    script(folder / "claude", f'{start} "{HERE / "fake_claude.py"}" "$@"\n')
    script(folder / "orca", f'{start} -I "{HERE / "fake_orca.py"}" "$@"\n')
    shutil.copy(world.hub.root / "gh", folder / "gh")
    swap = f"url.{world.hub.remote}.insteadOf=https://github.com/{world.run.project_id}.git"
    script(folder / "git", f'#!/bin/sh\nexec "{real_git}" -c "{swap}" "$@"\n')
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}/usr/bin{os.pathsep}/bin")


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
