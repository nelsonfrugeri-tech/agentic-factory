"""Processos de verdade: o lançador do executor, os comandos de entrega e o sono do Mac."""

import os
import signal
import stat
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from factory.contracts import InvalidContractError, TimeKind
from factory.orchestrator import ProcessLauncher, SubprocessRunner
from factory.orchestrator.session import Session
from factory.orchestrator.timekeeper import Timekeeper
from tests.orchestrator.fakes import World

RUN = "r-20261212-abc123"
HOLDER = """import fcntl, os, sys, time
open(sys.argv[1], "a").write(f"{os.getpid()} {os.getsid(0)}\\n")
lock = open(os.path.join(sys.argv[2], "runs", sys.argv[3], "executor.lock"), "w")
fcntl.flock(lock, fcntl.LOCK_EX)
time.sleep(60)
"""


class RealClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic_ms(self) -> int:
        return int(time.monotonic() * 1000)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def test_lancador_abre_um_executor_separado_e_so_um(tmp_path: Path) -> None:
    script, pids = tmp_path / "executor.py", tmp_path / "pids"
    script.write_text(HOLDER)
    argv = [sys.executable, str(script), str(pids), str(tmp_path)]
    launcher = ProcessLauncher(tmp_path, argv, RealClock())
    try:
        assert launcher.ensure_running(RUN)
        assert launcher.ensure_running(RUN)
        assert ProcessLauncher(tmp_path, argv, RealClock()).ensure_running(RUN)  # outra conversa, mesmo run
        ((pid, session),) = (line.split() for line in pids.read_text().splitlines())
        assert pid == session != str(os.getsid(0))  # fechar a conversa não o encerra
        os.kill(int(pid), signal.SIGKILL)
        os.waitpid(int(pid), 0)
        assert launcher.ensure_running(RUN)
        assert len(pids.read_text().splitlines()) == 2
    finally:
        for line in pids.read_text().splitlines():
            try:
                os.kill(int(line.split()[0]), signal.SIGKILL)
            except ProcessLookupError:
                continue


def test_lancador_diz_que_nao_ha_executor_quando_ele_sai_na_hora(tmp_path: Path) -> None:
    launcher = ProcessLauncher(tmp_path, [sys.executable, "-c", "pass"], RealClock())
    assert not launcher.ensure_running(RUN)
    with pytest.raises(InvalidContractError):
        launcher.ensure_running("../fora")


def test_comando_sem_shell_sem_segredo_e_com_log_privado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "segredo")
    monkeypatch.setenv("FACTORY_HOME", "/raiz")  # a entrega da própria factory instala na raiz em uso
    code = "import os, sys; print(sys.argv[1], 'GH_TOKEN' in os.environ, os.environ['FACTORY_HOME']); sys.exit(3)"
    log = tmp_path / "logs" / "a.log"
    result = SubprocessRunner().run([sys.executable, "-c", code, "$(id); x"], tmp_path, log, 20)
    assert result.exit_code == 3
    assert log.read_text() == "$(id); x False /raiz\n"
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_comando_que_nao_existe_ou_demora(tmp_path: Path) -> None:
    runner = SubprocessRunner()
    assert runner.run(["nao-existe-mesmo"], tmp_path, tmp_path / "a.log", 5).exit_code == 127
    child = (
        "import subprocess, sys, time; p = subprocess.Popen(['sleep', '60']); print(p.pid, flush=True); time.sleep(60)"
    )
    assert runner.run([sys.executable, "-c", child], tmp_path, tmp_path / "b.log", 1).exit_code is None
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "b.log").read_text()), 0)


class SleepyClock(RealClock):
    """Relógio de parede e monotônico que andam separados, como em um Mac que dormiu."""

    def __init__(self) -> None:
        self.wall = datetime.now(UTC) + timedelta(minutes=1)
        self.mono = 0.0
        self.oversleep = 0.0

    def now(self) -> datetime:
        return self.wall

    def monotonic_ms(self) -> int:
        return int(self.mono * 1000)

    def pass_time(self, wall: float, mono: float) -> None:
        self.wall += timedelta(seconds=wall)
        self.mono += mono

    def sleep(self, seconds: float) -> None:
        self.pass_time(seconds + self.oversleep, seconds + self.oversleep)


def _timed(world: World, clock: SleepyClock) -> Timekeeper:
    ports = world.ports()
    object.__setattr__(ports, "clock", clock)
    return Timekeeper(Session(ports, world.registry.acquire(world.run_id)))


def _seconds(world: World) -> dict[TimeKind, int]:
    found: dict[TimeKind, int] = {}
    for item in world.person.time_segments(world.run_id):
        found[item.kind] = found.get(item.kind, 0) + round((item.ended_at - item.started_at).total_seconds())
    return found


def test_mac_que_dormiu_vira_trecho_proprio(make: Callable[..., World]) -> None:
    world, clock = make(), SleepyClock()
    keeper = _timed(world, clock)
    clock.pass_time(wall=3610, mono=10)
    keeper.tick(TimeKind.AGENT)
    seconds = _seconds(world)
    assert (seconds[TimeKind.AGENT], seconds[TimeKind.ASLEEP]) == (10, 3600)


def test_espera_longa_demais_tambem_conta_como_sono(make: Callable[..., World]) -> None:
    world, clock = make(), SleepyClock()
    keeper = _timed(world, clock)
    clock.oversleep = 600
    keeper.wait(5, TimeKind.GITHUB)
    seconds = _seconds(world)
    assert (seconds[TimeKind.GITHUB], seconds[TimeKind.ASLEEP]) == (5, 600)
