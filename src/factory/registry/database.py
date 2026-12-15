"""Conexão única com o SQLite: pastas privadas, versão conferida e erros traduzidos."""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from factory.contracts import REGISTRY_SCHEMA, Clock, InvalidContractError, Lease, LeaseLostError, PermanentError
from factory.contracts import TransientError as RegistryBusyError
from factory.registry import migration
from factory.registry.codec import iso
from factory.registry.schema import SCHEMA_SQL

BUSY_TIMEOUT_S = 5.0


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


class Database:
    def __init__(self, home: Path, clock: Clock) -> None:
        self.home = private_dir(home)
        self.clock = clock
        self._lock = threading.RLock()  # o servidor MCP atende em mais de uma thread
        self._path = home / "factory.db"
        os.close(os.open(self._path, os.O_CREAT | os.O_RDWR, 0o600))
        with _translated():
            migration.look(self._path, BUSY_TIMEOUT_S)
        self._connection = sqlite3.connect(
            self._path, timeout=BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False
        )
        self._connection.row_factory = sqlite3.Row
        try:
            with _translated():
                for pragma in ("busy_timeout=5000", "journal_mode=WAL", "foreign_keys=ON", "synchronous=FULL"):
                    self._connection.execute(f"PRAGMA {pragma}")
                self._migrate()
        except BaseException:
            self._connection.close()
            raise

    def _migrate(self) -> None:
        """A cópia sai antes da trava. Por isso tudo é conferido de novo na transação que troca as tabelas."""
        if migration.usable_version(self._connection, self._path) == 1:
            migration.copy_v1(self._connection, private_dir(self.home / "backups"), self.clock.now())
        with self.write():
            version = migration.usable_version(self._connection, self._path)
            if version == 1:
                migration.drop_tables(self._connection)
            if version < REGISTRY_SCHEMA:
                for statement in SCHEMA_SQL.split(";\n"):
                    self._connection.execute(statement)

    @contextmanager
    def write(self, lease: Lease | None = None) -> Iterator[None]:
        """Uma transação. Com trava, confere a época antes de qualquer escrita."""
        with self._lock, _translated():
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                if lease is not None:
                    self._check_epoch(lease)
                yield
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            self._connection.execute("COMMIT")

    @contextmanager
    def read(self) -> Iterator[None]:
        """Várias leituras do mesmo instante."""
        with self._lock, _translated():
            if self._connection.in_transaction:
                yield
                return
            self._connection.execute("BEGIN")
            try:
                yield
            finally:
                self._connection.execute("ROLLBACK")

    def _check_epoch(self, lease: Lease) -> None:
        row = self.maybe_one("SELECT executor_epoch FROM runs WHERE run_id = ?", lease.run_id)
        if row is None or row[0] != lease.epoch:
            raise LeaseLostError(f"outro executor assumiu o run {lease.run_id}")

    def execute(self, sql: str, *values: object) -> int:
        with self._lock, _translated():
            return self._connection.execute(sql, values).rowcount

    def all(self, sql: str, *values: object) -> Sequence[sqlite3.Row]:
        with self._lock, _translated():
            return self._connection.execute(sql, values).fetchall()

    def maybe_one(self, sql: str, *values: object) -> sqlite3.Row | None:
        rows = self.all(sql, *values)
        return rows[0] if rows else None

    def one(self, sql: str, *values: object) -> Any:
        row = self.maybe_one(sql, *values)
        if row is None:
            raise InvalidContractError("registro não encontrado")
        return row

    def now(self) -> str:
        return iso(self.clock.now())


@contextmanager
def _translated() -> Iterator[None]:
    try:
        yield
    except sqlite3.OperationalError as error:
        if "locked" in str(error) or "busy" in str(error):
            raise RegistryBusyError("o registro está ocupado há mais de 5 s") from error
        raise PermanentError(f"o registro falhou: {error}") from error
    except sqlite3.IntegrityError as error:
        raise InvalidContractError(f"o registro recusou a escrita: {error}") from error
