"""Dependências em qualquer linguagem: uma linha de tabela por gerenciador.

O executor e os verificadores não conhecem linguagem. Eles perguntam a esta tabela o que o ambiente não deixa provar
(`limits`), como conferir o manifesto (`check`), o que o código baixa fora do sandbox (`fetch`) e o ambiente do agente
(`toolchain`).
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from factory.contracts import (
    Clock,
    DependencyGuard,
    DependencyReport,
    DependencyStatus,
    FetchResult,
    FetchStatus,
    Limit,
    LimitKind,
    ProjectCommands,
    Toolchain,
)
from factory.guards.go_modules import GoDownload, GoSource

NOT_VERIFIED: Final = "não será verificado"
GO_WORKSPACE: Final = "go.work"
SHOWN: Final = 3

type EnvFor = Callable[[Path | None, Path, bool], dict[str, str]]


@dataclass(frozen=True, slots=True)
class PackageManager:
    program: str  # "uv", "go"
    install: tuple[str, ...]  # prefixo aceito do comando confirmado; exato quando o código baixa
    manifest: tuple[str, ...]  # arquivos da raiz que definem as dependências
    fetched_by_code: bool  # True: o código baixa fora do sandbox
    rules: bool  # True: idade, licença e falhas conhecidas são conferidas
    env: EnvFor  # (dependências baixadas, cache da etapa, online) -> ambiente do agente


def _uv_env(deps: Path | None, cache: Path, online: bool) -> dict[str, str]:
    return {"UV_CACHE_DIR": f"{cache}/uv", "UV_PYTHON_PREFERENCE": "only-system"}


def _go_env(deps: Path | None, cache: Path, online: bool) -> dict[str, str]:
    env = {
        "GOCACHE": f"{cache}/go-build",
        "GOPATH": f"{cache}/go",
        "GOMODCACHE": str(deps),
        "GOPROXY": "off",
        "GOENV": "off",
        "GOTOOLCHAIN": "local",
        "GOTELEMETRY": "off",
    }
    if online or deps is None:  # cache de módulos próprio: sem -modcacherw, a limpeza não consegue apagá-lo
        env |= {"GOMODCACHE": f"{cache}/go-mod", "GOFLAGS": "-modcacherw"}
    if online:  # só o developer, depois do aceite do acesso `registry`
        env |= {"GOPROXY": "https://proxy.golang.org", "SSL_CERT_FILE": "/etc/ssl/cert.pem"}
    return env


MANAGERS: Final = (
    PackageManager("uv", ("uv", "sync"), ("pyproject.toml", "uv.lock"), False, True, _uv_env),
    PackageManager("go", ("go", "mod", "download"), ("go.mod", "go.sum"), True, False, _go_env),
)
UV_LOCK: Final = "uv.lock"


class PackageGuard:
    """Substitui o `DependencyGuard` e reaproveita o `LockfileGuard` na linha do uv."""

    def __init__(
        self,
        lockfiles: DependencyGuard,
        clock: Clock,
        *,
        go: str = "go",
        go_proxy: str = "https://proxy.golang.org",
        go_sumdb: str = "sum.golang.org",
        download_s: int = 300,
    ) -> None:
        self._lockfiles = lockfiles
        self._go = GoDownload(GoSource(go, go_proxy, go_sumdb), clock, download_s)

    def limits(self, commands: ProjectCommands, files: Sequence[str]) -> tuple[Limit, ...]:
        """`files`: todos os caminhos do commit, relativos à raiz. Sem `install`, não há o que preparar."""
        found: list[Limit] = []
        install = commands.install.argv if commands.install else None
        manager = _manager(install[0]) if install else None
        if install and manager is None:
            found.append(_limit(f"a factory ainda não prepara dependências com `{install[0]}`"))
        elif install and manager and not _accepts(manager, install):
            shown = " ".join(manager.install)
            found.append(_limit(f"com `{manager.program}`, a factory só prepara dependências com `{shown}`"))
        if GO_WORKSPACE in {PurePosixPath(path).name for path in files}:
            found.append(_limit(f"a factory ainda não prepara projeto com vários módulos (`{GO_WORKSPACE}`)"))
        known = {name for item in MANAGERS for name in item.manifest}
        nested = sorted(path for path in files if "/" in path and PurePosixPath(path).name in known)
        if nested:
            listed = ", ".join(f"`{path}`" for path in nested[:SHOWN])
            more = f" e mais {len(nested) - SHOWN}" if len(nested) > SHOWN else ""
            found.append(_limit(f"a factory só prepara dependências da raiz, e há em subpasta: {listed}{more}"))
        return tuple(found)

    def check(self, program: str, files: Mapping[str, bytes], base: Mapping[str, bytes]) -> DependencyReport:
        """Confere o manifesto do commit contra o da base. Sem regra para o gerenciador: NOT_COVERED."""
        manager = _manager(program)
        if manager is None or not manager.rules:
            ours = _own(manager, files)
            return DependencyReport(
                status=DependencyStatus.NOT_COVERED,
                problems={
                    program: (f"a factory ainda não confere idade, licença e falhas conhecidas com `{program}`",)
                },
                subject_sha256=manifest_sha256(ours),
            )
        with tempfile.TemporaryDirectory(prefix="factory-lock-") as name:
            lock, old = Path(name) / "head" / UV_LOCK, Path(name) / "base" / UV_LOCK
            for path, source in ((lock, files), (old, base)):
                if UV_LOCK in source:  # ausente no commit: o guard responde "arquivo não encontrado"
                    path.parent.mkdir()
                    path.write_bytes(source[UV_LOCK])
            return self._lockfiles.check(lock, old if UV_LOCK in base else None)

    def fetch(self, program: str, files: Mapping[str, bytes], store: Path) -> FetchResult:
        """Só o manifesto sai do commit. READY sem `deps`: não há o que baixar pelo código."""
        manager = _manager(program)
        ours = _own(manager, files)
        key = manifest_sha256(ours)
        if manager is None or not manager.fetched_by_code or manager.manifest[0] not in ours:
            return FetchResult(FetchStatus.READY, None, key, "")
        return self._go.fetch(ours, store / manager.program / key, key)

    def toolchain(self, programs: Sequence[str], deps: Path | None, cache: Path, online: bool) -> Toolchain:
        env: dict[str, str] = {}
        reads: list[Path] = []
        for manager in MANAGERS:
            if manager.program in programs:
                env |= manager.env(deps, cache, online)
                if manager.fetched_by_code and deps is not None and not online:
                    reads.append(deps)
        return Toolchain(programs=tuple(programs), env=env, deps=tuple(dict.fromkeys(reads)), cache=cache)


def manifest_sha256(files: Mapping[str, bytes]) -> str:
    """O hash de cada arquivo e o nome, em ordem de nome. Nome igual com conteúdo trocado muda o resultado."""
    lines = "".join(f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files))
    return hashlib.sha256(lines.encode()).hexdigest()


def _manager(program: str) -> PackageManager | None:
    return next((item for item in MANAGERS if item.program == program), None)


def _accepts(manager: PackageManager, argv: tuple[str, ...]) -> bool:
    if manager.fetched_by_code:  # o código roda o comando dele; argumento a mais seria ignorado
        return argv == manager.install
    return argv[: len(manager.install)] == manager.install


def _own(manager: PackageManager | None, files: Mapping[str, bytes]) -> dict[str, bytes]:
    names = manager.manifest if manager else ()
    return {name: files[name] for name in names if name in files}


def _limit(reason: str) -> Limit:
    return Limit(LimitKind.PACKAGES, f"{NOT_VERIFIED}: {reason}")
