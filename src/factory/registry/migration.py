"""Do registro versão 1 para a 2. Qualquer passo pode ser o último: o banco fica em uma das duas, nunca no meio."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from factory.contracts import REGISTRY_SCHEMA, PermanentError

_BEFORE = "git+https://github.com/nelsonfrugeri-tech/agentic-factory@v0.1.0-rc.1"
# O mesmo que installer/install.sh roda: o site só publica a versão mais nova.
_GO_BACK = (
    f"FACTORY_SOURCE={_BEFORE} uvx --isolated --no-config --managed-python --python 3.14"
    f" --exclude-newer '7 days' --from {_BEFORE} factory install"
)


def look(path: Path, timeout_s: float) -> None:
    """Recusa, sem mudar um byte, o banco que esta versão não pode usar.

    Com `mode=ro`, porque abrir para escrita e fechar já passaria o WAL pendente para o arquivo principal.
    """
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=timeout_s)) as connection:
        usable_version(connection, path)


def usable_version(connection: sqlite3.Connection, path: Path) -> int:
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if version > REGISTRY_SCHEMA:
        raise PermanentError(f"o registro é da versão {version}; esta factory conhece até a {REGISTRY_SCHEMA}")
    if version == 1 and (runs := connection.execute("SELECT count(*) FROM runs").fetchone()[0]):
        raise PermanentError(
            f"o registro {path} é da versão anterior da factory e tem {runs} {'run' if runs == 1 else 'runs'}. Esta "
            f"versão não os converte, e nada foi mudado. Para voltar à anterior, rode no terminal: {_GO_BACK}"
        )
    return version


def copy_v1(connection: sqlite3.Connection, folder: Path, now: datetime) -> None:
    """Grava em `folder`, que já é privada, e só dá o nome final à cópia inteira.

    `backup()` inclui o que ainda está só no WAL; copiar o arquivo, não.
    """
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    handle, name = tempfile.mkstemp(prefix=f".factory.db.v1-{stamp}-", dir=folder)  # já nasce 0600
    os.close(handle)
    temporary = Path(name)
    with closing(sqlite3.connect(temporary)) as copy:
        connection.backup(copy)
        version = copy.execute("PRAGMA user_version").fetchone()[0]
    if version == 1:
        temporary.rename(folder / temporary.name.removeprefix("."))
    else:  # outro processo migrou depois da nossa leitura, e a cópia boa é a dele
        temporary.unlink()


def drop_tables(connection: sqlite3.Connection) -> None:
    """Da última criada para a primeira, para que nenhuma referência aponte para uma tabela que já saiu."""
    names = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY rowid DESC").fetchall()
    for (name,) in names:
        connection.execute(f'DROP TABLE "{name}"')
