"""Do registro versão 1 para a 2: ele fica em uma das duas, e quem tem run não é tocado."""

from __future__ import annotations

import multiprocessing
import multiprocessing.synchronize
import os
import shutil
import signal
import sqlite3
import stat
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from registry_samples import ROOT, FakeClock, open_world

from factory.contracts import PermanentError
from factory.registry import database, migration, open_person_registry

V1 = (Path(__file__).parent / "schema_v1.sql").read_text(encoding="utf-8")
# Sem run, o banco antigo não tem linha nenhuma. Esta, que a factory não gravaria, mostra se a cópia veio inteira.
MARK = "INSERT INTO events (event_id, run_id, name, data_json, at) VALUES ('marca', 'r-1', 'n', '{}', 't')"
RUN = (
    "INSERT INTO runs (run_id, project_id, repo_path, feature, state, branch, created_at, updated_at)"
    " VALUES ('r-{0}', 'dono/projeto', '/repo', '003-x', '{1}', 'factory/r-{0}', 't', 't')"
)


def old_home(folder: Path, *statements: str, pending: bool = True) -> Path:
    """Um banco versão 1. Com `pending`, como o `kill -9` o deixa: o que foi gravado ainda está só no WAL."""
    made = folder / "feito"
    made.mkdir(parents=True)
    home = folder / "home"
    home.mkdir(mode=0o700)
    with closing(sqlite3.connect(made / "factory.db", isolation_level=None)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.executescript(V1)
        for statement in statements:
            connection.execute(statement)
        if pending:
            for name in ("factory.db", "factory.db-wal"):
                shutil.copy(made / name, home / name)
            assert (home / "factory.db-wal").stat().st_size > 0
    if not pending:
        shutil.copy(made / "factory.db", home / "factory.db")
    return home


def read(path: Path) -> tuple[int, list[str]]:
    """Versão e conteúdo, lidos de uma cópia para não mexer no original."""
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return connection.execute("PRAGMA user_version").fetchone()[0], list(connection.iterdump())


def files(home: Path) -> dict[str, bytes]:
    return {name: (home / name).read_bytes() for name in ("factory.db", "factory.db-wal") if (home / name).exists()}


def copies(home: Path) -> list[Path]:
    """As cópias prontas. A que ficou pela metade tem outro nome."""
    return sorted((home / "backups").glob("factory.db.v1-*"))


@pytest.fixture
def new(tmp_path: Path) -> list[str]:
    """O conteúdo de um banco versão 2 recém-criado."""
    open_world(tmp_path / "novo", FakeClock())
    return read(tmp_path / "novo" / "factory.db")[1]


@pytest.fixture
def old(tmp_path: Path) -> list[str]:
    return read(old_home(tmp_path / "antigo", MARK) / "factory.db")[1]


@pytest.mark.parametrize("pending", [False, True])
def test_banco_sem_run_vira_versao_2_e_deixa_copia_inteira(
    tmp_path: Path, pending: bool, old: list[str], new: list[str]
) -> None:
    home = old_home(tmp_path, MARK, pending=pending)
    world = open_world(home, FakeClock())
    assert read(home / "factory.db") == (2, new)
    (copy,) = copies(home)
    assert copy.name.startswith("factory.db.v1-20261212T140000Z")
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert stat.S_IMODE(copy.parent.stat().st_mode) == 0o700
    assert read(copy) == (1, old)
    assert world.draft().goal  # o banco novo já serve
    open_world(home, FakeClock())
    assert copies(home) == [copy]


@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("state", ["draft", "building", "delivered"])
def test_banco_com_run_e_recusado_e_fica_byte_a_byte_igual(tmp_path: Path, state: str, pending: bool) -> None:
    home = old_home(tmp_path, RUN.format(1, state), RUN.format(2, "cancelled"), pending=pending)
    before = files(home)
    with pytest.raises(PermanentError) as refused:
        open_person_registry(home, FakeClock())
    after = files(home)
    assert after.pop("factory.db-wal", b"") == before.pop("factory.db-wal", b"")
    assert after == before
    assert not (home / "backups").exists()
    assert "2 runs" in str(refused.value) and str(home / "factory.db") in str(refused.value)
    source = "git+https://github.com/nelsonfrugeri-tech/agentic-factory@v0.1.0-rc.1"
    assert f"FACTORY_SOURCE={source} " in str(refused.value)  # sem ela, o instalador antigo não sabe de onde instalar


@pytest.mark.parametrize("version", [3, 99])
def test_versao_maior_e_recusada_e_fica_igual(tmp_path: Path, version: int) -> None:
    home = old_home(tmp_path, MARK, f"PRAGMA user_version = {version}")
    before = files(home)
    with pytest.raises(PermanentError, match=f"versão {version}"):
        open_person_registry(home, FakeClock())
    assert files(home) == before


def test_run_que_nasce_depois_da_copia_impede_a_troca(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = old_home(tmp_path)
    copy = migration.copy_v1

    def then_a_run(connection: sqlite3.Connection, folder: Path, now: datetime) -> None:
        copy(connection, folder, now)
        with closing(sqlite3.connect(home / "factory.db")) as other, other:
            other.execute(RUN.format(1, "draft"))

    monkeypatch.setattr(migration, "copy_v1", then_a_run)
    with pytest.raises(PermanentError, match="1 run"):
        open_person_registry(home, FakeClock())
    version, dump = read(home / "factory.db")
    assert version == 1 and any("'r-1'" in line for line in dump)


def test_copia_tirada_depois_que_outro_processo_migrou_e_jogada_fora(tmp_path: Path) -> None:
    home = tmp_path / "home"
    open_person_registry(home, FakeClock())
    with closing(sqlite3.connect(home / "factory.db")) as connection:
        migration.copy_v1(connection, database.private_dir(home / "backups"), datetime.now(UTC))
    assert list((home / "backups").iterdir()) == []


# --------------------------------------------------------------------------- quedas e disputa


def _open_until(home: Path, step: int) -> bool:
    """Abre o registro em um processo que morre com `kill -9` antes da linha de número `step`. False: terminou antes."""
    pid = os.fork()
    if pid == 0:
        left = step

        def trace(frame: object, event: str, _: object) -> object:
            nonlocal left
            if frame.f_code.co_filename not in (database.__file__, migration.__file__):  # type: ignore[attr-defined]
                return None
            if event == "line":
                left -= 1
                if left == 0:
                    os.kill(os.getpid(), signal.SIGKILL)
            return trace

        try:
            sys.settrace(trace)  # type: ignore[arg-type]
            open_person_registry(home, FakeClock())
            sys.settrace(None)
            os._exit(0)
        except BaseException:
            os._exit(1)
    status = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    assert status in (0, -signal.SIGKILL)
    return status != 0


def test_kill_9_em_qualquer_passo_deixa_a_versao_1_intacta_ou_a_2_completa(
    tmp_path: Path, old: list[str], new: list[str]
) -> None:
    seen: list[int] = []
    for step in range(1, 1000):
        folder = tmp_path / str(step)
        home = old_home(folder, MARK)
        if not _open_until(home, step):
            break
        shutil.copytree(home, folder / "olhar")  # olhar o original já recuperaria o banco
        found = read(folder / "olhar" / "factory.db")
        assert found in ((1, old), (2, new)), step
        assert all(read(copy) == (1, old) for copy in copies(folder / "olhar")), step
        if found[0] == 2:
            assert copies(home), step
        seen.append(found[0])
        open_person_registry(home, FakeClock())
        assert read(home / "factory.db") == (2, new), step
    assert seen == sorted(seen) and set(seen) == {1, 2}  # houve queda antes e depois da troca
    assert seen.count(1) > 40  # cada DROP e cada CREATE conta como um passo


def _race(home: Path, start: multiprocessing.synchronize.Barrier, failed: multiprocessing.synchronize.Event) -> None:
    start.wait(30)
    try:
        open_person_registry(home, FakeClock()).save_project(Path("/repo"), ROOT)
    except BaseException:
        failed.set()
        raise


def test_processos_que_migram_ao_mesmo_tempo_terminam_todos_na_versao_2(tmp_path: Path, old: list[str]) -> None:
    context = multiprocessing.get_context("fork")
    for attempt in range(10):
        home = old_home(tmp_path / str(attempt), MARK)
        start, failed = context.Barrier(3), context.Event()
        racers = [context.Process(target=_race, args=(home, start, failed)) for _ in range(3)]
        for racer in racers:
            racer.start()
        for racer in racers:
            racer.join(30)
        assert not failed.is_set() and [racer.exitcode for racer in racers] == [0, 0, 0]
        version, dump = read(home / "factory.db")
        assert version == 2
        assert len([line for line in dump if line.startswith('INSERT INTO "projects"')]) == 1
        assert copies(home) and all(read(copy) == (1, old) for copy in copies(home))
