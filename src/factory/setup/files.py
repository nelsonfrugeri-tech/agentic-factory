"""Escrita que nunca deixa arquivo pela metade."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from factory.contracts import INSTALL_COMMAND, PermanentError, TransientError

PRIVATE_DIR = 0o700
PRIVATE_FILE = 0o600
REINSTALL = f"Rode no terminal e escolha Consertar: {INSTALL_COMMAND}"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(path: Path) -> bytes | None:
    """None quando o arquivo não existe."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def private_dir(path: Path) -> None:
    path.mkdir(mode=PRIVATE_DIR, parents=True, exist_ok=True)
    path.chmod(PRIVATE_DIR)


def write(path: Path, data: bytes, mode: int = PRIVATE_FILE) -> None:
    """Grava ao lado e troca de uma vez: quem lê vê o arquivo antigo ou o novo inteiro.

    O nome provisório é fixo: se o processo morrer no meio, a próxima gravação limpa a sobra.
    """
    temporary = path.with_name(f".{path.name}.factory-tmp")
    temporary.unlink(missing_ok=True)
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def replace_personal(path: Path, before: bytes | None, after: bytes | None) -> None:
    """Troca um arquivo da pessoa. Segue link simbólico, mantém a permissão e recusa se ele mudou no meio.

    None quer dizer "sem arquivo".
    """
    check_personal(path)
    target = Path(os.path.realpath(path))
    if read(target) != before:
        raise TransientError(f"{path} mudou durante a operação. Nada foi gravado. Rode de novo.")
    if after is None:
        target.unlink(missing_ok=True)
        return
    write(target, after, target.stat().st_mode & 0o777 if before is not None else PRIVATE_FILE)


def check_personal(path: Path) -> None:
    """Recusa os casos em que trocar o arquivo quebraria o arranjo da pessoa."""
    if path.is_symlink() and not path.exists():
        raise PermanentError(f"{path} é um link para um arquivo que não existe. Corrija o link e rode de novo.")
    if not path.exists():
        return
    if not path.is_file():
        raise PermanentError(f"{path} não é um arquivo comum.")
    if not os.access(path, os.W_OK):
        raise PermanentError(f"{path} está só para leitura. Outra ferramenta pode cuidar dele.")
    if path.stat().st_nlink > 1:
        raise PermanentError(f"{path} tem mais de um nome no disco (hard link), e a troca separaria as cópias.")
