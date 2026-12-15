"""Baixa os módulos Go de um commit fora do sandbox, só com o go.mod e o go.sum, para os agentes apenas lerem.

Nada do projeto vai junto, o ambiente é montado do zero e o Go não troca de versão (`GOTOOLCHAIN=local`). A pasta só é
aceita com `.ok`, gravado por último, e entra no lugar por `rename`: queda no meio nunca deixa cache aceito, e dois
downloads ao mesmo tempo não se atrapalham.

Servidor fora do ar e recusa são separados pelo que o próprio Go registra de cada pedido HTTP (`go mod download -x`):
- sem resposta, 5xx, 408, 429 ou resposta cortada no meio: OFFLINE, depois de repetir;
- qualquer outra falha: REFUSED. Nunca se adivinha pela mensagem de erro.
"""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from factory.contracts import Clock, FetchResult, FetchStatus, PermanentError

ATTEMPTS: Final = 3
EDIT_TIMEOUT_S: Final = 30
LOG_CHARS: Final = 4000
OK: Final = ".ok"
_ANSWER: Final = re.compile(r"^# get (\S+): (.*)$", re.MULTILINE)
_NO_SERVICE: Final = frozenset({408, 429})


@dataclass(frozen=True, slots=True)
class GoSource:
    program: str  # nome no PATH ou caminho
    proxy: str  # GOPROXY: um só endereço, sem `direct`
    sumdb: str  # GOSUMDB


@dataclass(frozen=True, slots=True)
class _Run:
    code: int | None  # None: tempo esgotado
    output: str


class GoDownload:
    def __init__(self, source: GoSource, clock: Clock, download_s: int) -> None:
        self._source = source
        self._clock = clock
        self._download_s = download_s

    def fetch(self, manifest: Mapping[str, bytes], target: Path, key: str) -> FetchResult:
        if _ready(target):
            return FetchResult(FetchStatus.READY, target, key, "")
        program = shutil.which(self._source.program)
        if program is None:
            text = (
                f"O programa `go` não foi encontrado neste Mac ({self._source.program}). Instale o Go e tente de novo."
            )
            return FetchResult(FetchStatus.REFUSED, None, key, text)
        try:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=f".{key[:12]}-", dir=target.parent))
            try:
                status, log = self._download(program, manifest, staging)
                if status is FetchStatus.READY:
                    _accept(staging / "mod", target, staging)
                    return FetchResult(status, target, key, log)
                return FetchResult(status, None, key, log)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        except OSError as error:
            raise PermanentError(f"dependências do Go: {error.strerror or error}") from error

    def _download(self, program: str, manifest: Mapping[str, bytes], staging: Path) -> tuple[FetchStatus, str]:
        for name in ("project", "home", "mod", "tmp"):
            (staging / name).mkdir(mode=0o700)
        project = staging / "project"
        env = self._env(staging)
        _write(project, manifest)
        edited = _run([program, "mod", "edit", "-json"], project, env, staging / "edit.txt", EDIT_TIMEOUT_S)
        if edited.code != 0:
            return FetchStatus.REFUSED, "O go.mod não pôde ser lido.\n" + _tail(edited.output)
        if local := _local_replaces(edited.output):
            return FetchStatus.REFUSED, local
        deadline = self._clock.monotonic_ms() + self._download_s * 1000
        last = _Run(None, "")
        for attempt in range(ATTEMPTS):
            if attempt:
                self._clock.sleep(random.uniform(0.5, 2.0**attempt))  # noqa: S311 - só espalha as repetições
            remaining = (deadline - self._clock.monotonic_ms()) / 1000
            if remaining <= 0:
                break
            _write(project, manifest)  # cada tentativa parte do manifesto do commit
            last = _run([program, "mod", "download", "-x"], project, env, staging / "download.txt", remaining)
            if last.code is None:
                break
            if last.code == 0:
                return _compare(project, manifest, last.output)
            if not _no_answer(last.output):
                return FetchStatus.REFUSED, "O download das dependências foi recusado.\n" + _tail(last.output)
        if last.code is None:
            text = f"O servidor de módulos não terminou em {self._download_s} s."
            return FetchStatus.OFFLINE, f"{text}\n{_tail(last.output)}"
        return FetchStatus.OFFLINE, "O servidor de módulos não respondeu.\n" + _tail(last.output)

    def _env(self, staging: Path) -> dict[str, str]:
        """Do zero: sem credencial, sem configuração da pessoa e sem `go.work` de pasta acima."""
        return {
            "PATH": "/usr/bin:/bin",
            "HOME": str(staging / "home"),
            "TMPDIR": str(staging / "tmp"),
            "LC_ALL": "C",
            "GOPROXY": self._source.proxy,
            "GOSUMDB": self._source.sumdb,
            "GOVCS": "*:off",
            "GOTOOLCHAIN": "local",
            "GOENV": "off",
            "GOFLAGS": "-modcacherw",
            "GOWORK": "off",
            "GOMODCACHE": str(staging / "mod"),
            "GOPATH": str(staging / "home" / "go"),
        }


def _run(argv: Sequence[str], cwd: Path, env: Mapping[str, str], log: Path, timeout_s: float) -> _Run:
    """Saída em arquivo e grupo de processos próprio: um filho do Go não segura a espera nem fica para trás."""
    with log.open("wb") as out:
        try:
            process = subprocess.Popen(
                argv, cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True,
            )  # fmt: skip
        except OSError as error:
            raise PermanentError(f"não consegui executar o go: {error.strerror}") from error
        try:
            code: int | None = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    return _Run(code, log.read_bytes().decode("utf-8", "replace"))


def _no_answer(output: str) -> bool:
    """O Go registra cada pedido HTTP. Falha sem pedido registrado (go.mod errado, soma diferente) é recusa."""
    answers = _ANSWER.findall(output)
    for _, result in answers:
        status = result.split(" ", 1)[0]
        if result.startswith('Get "') or (status.isdigit() and (int(status) >= 500 or int(status) in _NO_SERVICE)):
            return True
    answered = {url for url, result in answers if result.startswith("200 ")}
    return any(f'read "{url}":' in output or f"reading {url}:" in output for url in answered)


def _compare(project: Path, manifest: Mapping[str, bytes], output: str) -> tuple[FetchStatus, str]:
    for name in ("go.mod", "go.sum"):
        after = project / name
        if (after.read_bytes() if after.is_file() else None) != manifest.get(name):
            text = (
                f"O download mudaria o {name}: o go.mod e o go.sum do commit não combinam. Rode `go mod tidy` e "
                "faça o commit dos dois juntos."
            )
            return FetchStatus.REFUSED, f"{text}\n{_tail(output)}"
    return FetchStatus.READY, _tail(output)


def _local_replaces(edited: str) -> str:
    try:
        replaces = json.loads(edited).get("Replace") or []
        local = [(item["Old"]["Path"], item["New"]["Path"]) for item in replaces if not item["New"].get("Version")]
    except ValueError, KeyError, TypeError, AttributeError:
        return "O go.mod não pôde ser lido (resposta inesperada de `go mod edit -json`)."
    if not local:
        return ""
    lines = [f"- `replace {old} => {new}`" for old, new in local]
    return (
        "O go.mod troca um módulo por uma pasta do computador. A factory só copia o go.mod e o go.sum, então essa "
        "pasta não existe no download, e ler uma pasta fora do projeto não é permitido. Use um módulo publicado, ou "
        "tire o `replace`:\n" + "\n".join(lines)
    )


def _accept(mod: Path, target: Path, staging: Path) -> None:
    """`.ok` por último e troca atômica. Pasta sem `.ok` no destino é sobra de queda: sai do caminho."""
    (mod / OK).write_bytes(b"")
    try:
        os.rename(mod, target)
    except OSError:
        if _ready(target):  # outro download do mesmo manifesto chegou antes
            return
        with suppress(FileNotFoundError):
            os.rename(target, staging / "incompleto")
        os.rename(mod, target)


def _ready(target: Path) -> bool:
    return (target / OK).is_file()


def _write(project: Path, manifest: Mapping[str, bytes]) -> None:
    for name in ("go.mod", "go.sum"):
        (project / name).unlink(missing_ok=True)
        if name in manifest:
            (project / name).write_bytes(manifest[name])


def _tail(output: str) -> str:
    """Sem o registro dos pedidos HTTP, que só serve para separar OFFLINE de REFUSED."""
    lines = [line for line in output.splitlines() if not line.startswith("# get ")]
    return "\n".join(lines)[-LOG_CHARS:]
