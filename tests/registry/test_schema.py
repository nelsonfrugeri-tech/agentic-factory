from __future__ import annotations

import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest
from registry_samples import FakeClock, World

from factory.contracts import REGISTRY_SCHEMA, InvalidContractError
from factory.registry import open_person_registry
from factory.registry.schema import SCHEMA_SQL


def test_o_esquema_e_o_do_contrato() -> None:
    contract = (Path(__file__).parents[2] / "docs" / "contracts.md").read_text("utf-8")
    block = re.search(r"```sql\n(.*?)```", contract, re.S)
    assert block is not None
    assert block.group(1) == SCHEMA_SQL


def test_banco_e_pasta_sao_privados(world: World) -> None:
    assert stat.S_IMODE(world.home.stat().st_mode) == 0o700
    for file in world.home.glob("factory.db*"):
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_abrir_de_novo_preserva_os_dados(world: World, clock: FakeClock) -> None:
    run = world.draft()
    assert open_person_registry(world.home, clock).get_run(run.run_id) == run


def test_a_versao_do_esquema_e_a_do_contrato(world: World) -> None:
    with closing(sqlite3.connect(world.home / "factory.db")) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == REGISTRY_SCHEMA == 2


def test_run_de_projeto_desconhecido_nao_entra(world: World) -> None:
    with pytest.raises(InvalidContractError, match="desconhecido"):
        world.person.create_draft("p-nada", Path("/repo"), "003-x", "objetivo", "main")
