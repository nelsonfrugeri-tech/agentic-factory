"""A mudança como dado: diff e arquivos lidos dos commits e conferidos antes de ir ao disco."""

from __future__ import annotations

import shutil
import tempfile
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from factory.contracts import PermanentError, ShaPair

MAX_FILES: Final = 300
MAX_FILE_BYTES: Final = 2_000_000
MAX_TOTAL_BYTES: Final = 20_000_000

type Read = Callable[..., bytes]  # um comando do git: recebe os argumentos e devolve a saída


@contextmanager
def replacing(out_dir: Path) -> Iterator[Path]:
    """Uma pasta de rascunho, que só toma o lugar de `out_dir` se tudo deu certo."""
    out_dir.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".snapshot-") as name:
        draft = Path(name) / "draft"
        draft.mkdir()
        yield draft
        if out_dir.exists():
            shutil.rmtree(out_dir)
        draft.rename(out_dir)


def write_change(read: Read, shas: ShaPair, folder: Path) -> tuple[str, ...]:
    """`pr.diff` e `files/<caminho>`. Link e submódulo viram pasta vazia: nunca são seguidos."""
    start = read("merge-base", shas.base, shas.head).decode("ascii").strip()
    # `diff-tree` ignora as opções de exibição do repositório, que `diff` segue.
    diff = ("diff-tree", "-r", "--no-ext-diff", "--no-textconv", "--no-renames")
    entries = _raw_entries(read(*diff, "--raw", "-z", "--no-abbrev", start, shas.head))
    _check_paths([path for path, _, _ in entries])
    patch = read(*diff, "--patch", start, shas.head)
    total = len(patch)
    if total > MAX_TOTAL_BYTES:
        raise PermanentError("o diff da mudança é grande demais")
    (folder / "files").mkdir()
    (folder / "pr.diff").write_bytes(patch)
    for path, mode, blob in entries:
        total += _write_entry(read, folder / "files" / path, mode, blob)
        if total > MAX_TOTAL_BYTES:
            raise PermanentError("a mudança é grande demais")
    return tuple(path for path, _, _ in entries)


def _raw_entries(raw: bytes) -> list[tuple[str, str, str]]:
    """(caminho, modo novo, blob novo) de `--raw -z`."""
    fields = raw.split(b"\0")
    entries = []
    for meta, name in zip(fields[0::2], fields[1::2], strict=False):
        _, mode, _, blob, _ = meta.decode("ascii").split(" ")
        try:
            entries.append((name.decode("utf-8"), mode, blob))
        except UnicodeDecodeError as error:
            raise PermanentError("a mudança tem um nome de arquivo que não é UTF-8") from error
    return entries


def _check_paths(paths: Sequence[str]) -> None:
    if len(paths) > MAX_FILES:
        raise PermanentError(f"a mudança altera {len(paths)} arquivos; o máximo é {MAX_FILES}")
    seen: dict[str, str] = {}
    for path in paths:
        parts = path.split("/")
        unsafe = "\\" in path or any(unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") for char in path)
        if unsafe or path.startswith("/") or {"", ".", ".."} & set(parts) or len(path) > 400:
            raise PermanentError(f"a mudança tem um caminho não aceito: {path[:60]!a}")
        # O disco do Mac não diferencia maiúsculas: um arquivo apagaria o outro sem aviso.
        # O mesmo vale para uma pasta e um arquivo com o mesmo nome.
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            folded = unicodedata.normalize("NFC", prefix).casefold()
            kind = prefix if depth < len(parts) else f"{prefix}\0"
            if seen.setdefault(folded, kind) != kind:
                raise PermanentError(f"dois caminhos da mudança se confundem no Mac: {path[:60]!a}")


def _write_entry(read: Read, target: Path, mode: str, blob: str) -> int:
    if mode == "000000":  # apagado
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode not in ("100644", "100755"):
        target.mkdir()
        return 0
    size = int(read("cat-file", "-s", blob))
    if size > MAX_FILE_BYTES:
        raise PermanentError(f"um arquivo da mudança tem {size} bytes; o máximo é {MAX_FILE_BYTES}")
    target.write_bytes(read("cat-file", "blob", blob))
    return size
