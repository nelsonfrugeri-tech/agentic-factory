"""Tabela de gerenciadores de pacotes. O Go é de verdade; o servidor de módulos é uma pasta ou um HTTP local.

Para usar outro Go: FACTORY_TEST_GO=<caminho>. O teste com a internet de verdade só roda com FACTORY_TEST_NETWORK=1.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from factory.contracts import (
    DependencyReport,
    DependencyStatus,
    FetchStatus,
    Limit,
    LimitKind,
    ProjectCommand,
    ProjectCommands,
)
from factory.guards.packages import PackageGuard

GO = os.environ.get("FACTORY_TEST_GO") or shutil.which("go") or shutil.which("go", path="/opt/homebrew/bin")
real_go = pytest.mark.skipif(GO is None, reason="go não instalado; defina FACTORY_TEST_GO")
network = pytest.mark.skipif(
    os.environ.get("FACTORY_TEST_NETWORK") != "1", reason="usa a internet: FACTORY_TEST_NETWORK=1"
)
MODULE = "example.com/alfa"
VERSION = "v1.0.0"


class FakeClock:
    def __init__(self) -> None:
        self.ms = 0
        self.slept: list[float] = []

    def now(self) -> datetime:
        return datetime(2026, 12, 14, tzinfo=UTC)

    def monotonic_ms(self) -> int:
        return self.ms

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.ms += int(seconds * 1000)


class FakeLockfiles:
    """O LockfileGuard já tem os testes dele. Aqui só importa o que chega e o que volta."""

    def __init__(self) -> None:
        self.seen: list[tuple[bytes, bytes | None]] = []

    def check(self, lockfile: Path, base_lockfile: Path | None) -> DependencyReport:
        self.seen.append((lockfile.read_bytes(), base_lockfile.read_bytes() if base_lockfile else None))
        return DependencyReport(DependencyStatus.APPROVED, {}, "a" * 64)


def guard(proxy: str = "off", **options: Any) -> PackageGuard:
    options.setdefault("go", GO or "go")
    return PackageGuard(FakeLockfiles(), FakeClock(), go_proxy=proxy, go_sumdb="off", **options)


def key(files: Mapping[str, bytes]) -> str:
    """O SHA-256 do manifesto: o hash de cada arquivo e o nome, em ordem de nome."""
    lines = "".join(f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files))
    return hashlib.sha256(lines.encode()).hexdigest()


# --------------------------------------------------------------------------- servidor de módulos


def h1(files: Mapping[str, bytes]) -> str:
    """O hash do go.sum, calculado à parte (golang.org/x/mod/sumdb/dirhash, Hash1)."""
    summary = "".join(f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files))
    return "h1:" + base64.b64encode(hashlib.sha256(summary.encode()).digest()).decode()


@dataclass
class Module:
    path: str = MODULE
    version: str = VERSION
    code: bytes = b'package alfa\n\nconst Name = "alfa"\n'

    @property
    def go_mod(self) -> bytes:
        return f"module {self.path}\n\ngo 1.21\n".encode()

    @property
    def zip_files(self) -> dict[str, bytes]:
        prefix = f"{self.path}@{self.version}/"
        return {prefix + "go.mod": self.go_mod, prefix + "alfa.go": self.code}

    @property
    def sum_lines(self) -> str:
        return (
            f"{self.path} {self.version} {h1(self.zip_files)}\n"
            f"{self.path} {self.version}/go.mod {h1({'go.mod': self.go_mod})}\n"
        )

    def publish(self, root: Path) -> None:
        folder = root / self.path / "@v"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "list").write_text(self.version + "\n")
        (folder / f"{self.version}.info").write_text(
            json.dumps({"Version": self.version, "Time": "2024-01-01T00:00:00Z"})
        )
        (folder / f"{self.version}.mod").write_bytes(self.go_mod)
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            for name, data in self.zip_files.items():
                archive.writestr(name, data)
        (folder / f"{self.version}.zip").write_bytes(content.getvalue())


def manifest(*modules: Module, go: str = "1.22", extra: str = "", go_sum: bool = True) -> dict[str, bytes]:
    requires = "".join(f"require {m.path} {m.version}\n" for m in modules)
    files = {"go.mod": f"module example.test/app\n\ngo {go}\n{extra}\n{requires}".encode()}
    if go_sum:
        files["go.sum"] = "".join(m.sum_lines for m in modules).encode()
    return files


@pytest.fixture
def proxy(tmp_path: Path) -> Path:
    root = tmp_path / "proxy"
    Module().publish(root)
    return root


@dataclass
class Server:
    root: Path
    url: str = ""
    requests: list[str] = field(default_factory=list)
    status: int | None = None  # resposta fixa para tudo
    cut: bool = False  # anuncia o tamanho certo e fecha no meio
    hang: threading.Event | None = None  # segura o .zip até o evento
    together: threading.Barrier | None = None  # só entrega o .zip quando todos o pediram


@contextmanager
def http_proxy(root: Path) -> Iterator[Server]:
    server = Server(root)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            server.requests.append(self.path)
            if server.hang is not None and self.path.endswith(".zip"):
                server.hang.wait(30)
                return
            if server.together is not None and self.path.endswith(".zip"):
                server.together.wait(10)
            target = server.root / self.path.lstrip("/")
            status = server.status or (200 if target.is_file() else 404)
            body = target.read_bytes() if status == 200 else b"not found\n"
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: len(body) // 2] if server.cut and self.path.endswith(".zip") else body)

        def log_message(self, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    server.url = f"http://127.0.0.1:{httpd.server_port}"
    try:
        yield server
    finally:
        if server.hang is not None:
            server.hang.set()
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def accepted(store: Path) -> list[Path]:
    return sorted(path.parent for path in store.glob("go/*/.ok"))


# --------------------------------------------------------------------------- limits


def commands(install: tuple[str, ...] | None, *tests: tuple[str, ...]) -> ProjectCommands:
    return ProjectCommands(
        install=ProjectCommand(install) if install else None,
        test=tuple(ProjectCommand(argv) for argv in tests),
        checks=(),
        programs=(),
    )


@pytest.mark.parametrize(
    ("install", "files"),
    [
        (("go", "mod", "download"), ["go.mod", "go.sum", "main.go", "testdata/x.txt"]),
        (("uv", "sync", "--locked"), ["pyproject.toml", "uv.lock", "app/main.py"]),
        (None, ["main.go", "go.mod"]),
        (None, ["package.json", "index.js"]),
    ],
)
def test_supported_or_dependency_free_project_has_no_limit(install: tuple[str, ...] | None, files: list[str]) -> None:
    assert guard().limits(commands(install, ("go", "test", "./...")), files) == ()


def test_language_outside_the_table_is_a_limit_in_plain_words() -> None:
    found = guard().limits(commands(("npm", "ci"), ("npm", "test")), ["package.json", "package-lock.json"])
    assert found == (
        Limit(LimitKind.PACKAGES, "não será verificado: a factory ainda não prepara dependências com `npm`"),
    )


@pytest.mark.parametrize("install", [("go", "get", "./..."), ("go", "mod", "download", "-x"), ("uv", "pip", "install")])
def test_other_command_of_a_known_program_is_a_limit(install: tuple[str, ...]) -> None:
    (found,) = guard().limits(commands(install), ["go.mod", "pyproject.toml"])
    assert found.kind is LimitKind.PACKAGES
    assert "não será verificado" in found.detail and f"`{install[0]}`" in found.detail


@pytest.mark.parametrize(
    ("files", "shown"),
    [
        (["go.mod", "tools/go.mod", "tools/go.sum"], "tools/go.mod"),
        (["go.mod", "web/api/pyproject.toml"], "web/api/pyproject.toml"),
        (["go.mod", "go.work", "a/go.mod"], "go.work"),
    ],
)
def test_manifest_in_a_subfolder_and_go_work_are_limits(files: list[str], shown: str) -> None:
    found = guard().limits(commands(("go", "mod", "download")), files)
    assert found and all(limit.kind is LimitKind.PACKAGES for limit in found)
    assert any(shown in limit.detail for limit in found)


# --------------------------------------------------------------------------- check


def test_uv_lock_goes_to_the_lockfile_rules() -> None:
    packages = guard()
    report = packages.check("uv", {"uv.lock": b"novo", "pyproject.toml": b"p"}, {"uv.lock": b"velho"})
    assert report.status is DependencyStatus.APPROVED
    assert packages._lockfiles.seen == [(b"novo", b"velho")]  # type: ignore[attr-defined]
    packages.check("uv", {"uv.lock": b"novo"}, {})
    assert packages._lockfiles.seen[-1] == (b"novo", None)  # type: ignore[attr-defined]


def test_go_is_not_covered_by_rules_and_never_approved() -> None:
    files = manifest(Module())
    report = guard().check("go", files, {})
    assert report.status is DependencyStatus.NOT_COVERED
    assert report.problems and report.subject_sha256 == key(files)


def test_unknown_program_is_not_covered() -> None:
    assert guard().check("npm", {"package-lock.json": b"{}"}, {}).status is DependencyStatus.NOT_COVERED


# --------------------------------------------------------------------------- fetch: quem não baixa pelo código


@pytest.mark.parametrize("program", ["uv", "npm"])
def test_nothing_to_fetch_by_code_is_ready_without_deps(program: str, tmp_path: Path) -> None:
    found = guard().fetch(program, {"uv.lock": b"x"}, tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.READY, None)
    assert not (tmp_path / "store").exists()


def test_go_project_without_go_mod_yet_is_ready_without_deps(tmp_path: Path) -> None:
    found = guard().fetch("go", {}, tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.READY, None)


# --------------------------------------------------------------------------- fetch: Go de verdade


@real_go
def test_download_from_a_folder_proxy_is_accepted(proxy: Path, tmp_path: Path) -> None:
    files = manifest(Module())
    found = guard(proxy.as_uri()).fetch("go", files, tmp_path / "store")
    assert found.status is FetchStatus.READY, found.log
    assert found.deps is not None and accepted(tmp_path / "store") == [found.deps]
    assert (found.deps / f"{MODULE}@{VERSION}" / "alfa.go").is_file()
    assert found.manifest_sha256 == found.deps.name == key(files)
    assert list((tmp_path / "store" / "go").iterdir()) == [found.deps]  # nada sobra do download


@real_go
def test_second_fetch_reuses_the_accepted_cache(proxy: Path, tmp_path: Path) -> None:
    files = manifest(Module())
    first = guard(proxy.as_uri()).fetch("go", files, tmp_path / "store")
    shutil.rmtree(proxy)
    second = guard(proxy.as_uri()).fetch("go", files, tmp_path / "store")
    assert (second.status, second.deps) == (FetchStatus.READY, first.deps)


@real_go
def test_project_without_dependencies_downloads_nothing(tmp_path: Path) -> None:
    found = guard("http://127.0.0.1:1").fetch("go", manifest(go_sum=False), tmp_path / "store")
    assert found.status is FetchStatus.READY, found.log


@real_go
def test_tampered_sum_is_refused_and_nothing_is_accepted(proxy: Path, tmp_path: Path) -> None:
    files = manifest(Module())
    files["go.sum"] = manifest(Module(code=b"package alfa\n"))["go.sum"]
    found = guard(proxy.as_uri()).fetch("go", files, tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.REFUSED, None)
    assert "checksum mismatch" in found.log
    assert accepted(tmp_path / "store") == []


@real_go
def test_download_that_changes_go_sum_is_refused(proxy: Path, tmp_path: Path) -> None:
    found = guard(proxy.as_uri()).fetch("go", manifest(Module(), go_sum=False), tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.REFUSED, None)
    assert "go.sum" in found.log and "go mod tidy" in found.log
    assert accepted(tmp_path / "store") == []


@real_go
@pytest.mark.parametrize("target", ["../alfa", "./alfa", "/tmp/alfa"])
def test_replace_with_a_local_path_is_refused_with_an_explanation(tmp_path: Path, target: str) -> None:
    files = manifest(Module(), extra=f"replace {MODULE} => {target}\n")
    with http_proxy(tmp_path) as server:
        found = guard(server.url).fetch("go", files, tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.REFUSED, None)
    assert "replace" in found.log and target in found.log and "pasta" in found.log
    assert server.requests == []


@real_go
def test_replace_by_another_published_module_is_allowed(proxy: Path, tmp_path: Path) -> None:
    other = Module("example.com/beta")
    other.publish(proxy)
    files = manifest(Module(), extra=f"replace {MODULE} => {other.path} {other.version}\n")
    files["go.sum"] = other.sum_lines.encode()
    found = guard(proxy.as_uri()).fetch("go", files, tmp_path / "store")
    assert found.status is FetchStatus.READY, found.log


@real_go
def test_newer_toolchain_line_never_downloads_another_go(proxy: Path, tmp_path: Path) -> None:
    with http_proxy(proxy) as server:
        newer_line = guard(server.url).fetch("go", manifest(Module(), extra="toolchain go1.99.0\n"), tmp_path / "a")
        newer_go = guard(server.url).fetch("go", manifest(Module(), go="1.99.0"), tmp_path / "b")
    assert newer_line.status is FetchStatus.READY, newer_line.log
    assert newer_go.status is FetchStatus.REFUSED
    assert "1.99.0" in newer_go.log
    assert not any("toolchain" in request for request in server.requests)


@real_go
def test_only_the_manifest_reaches_go_and_the_environment_starts_empty(proxy: Path, tmp_path: Path) -> None:
    """Um `go` de mentira registra a pasta e o ambiente, e depois chama o Go de verdade."""
    seen = tmp_path / "seen"
    fake = tmp_path / "bin" / "go"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\n{{ echo "== $*"; ls -A; env | sort; }} >> "{seen}"\nexec "{GO}" "$@"\n')
    fake.chmod(0o755)
    files = {
        **manifest(Module()),
        "main.go": b"package main\n",
        "secret.txt": b"segredo",
        "../fora.txt": b"x",
        "sub/go.mod": b"module x\n",
    }
    os.environ["FACTORY_TEST_LEAK"] = "vazou"
    try:
        found = guard(proxy.as_uri(), go=str(fake)).fetch("go", files, tmp_path / "store")
    finally:
        del os.environ["FACTORY_TEST_LEAK"]
    assert found.status is FetchStatus.READY, found.log
    text = seen.read_text()
    listings = [block.split("\n") for block in text.split("== ")[1:]]
    assert all(set(lines[1:3]) == {"go.mod", "go.sum"} and "=" in lines[3] for lines in listings), text
    names = {line.split("=", 1)[0] for line in text.splitlines() if "=" in line and not line.startswith("==")}
    assert "FACTORY_TEST_LEAK" not in names and "SSH_AUTH_SOCK" not in names
    assert {"GOPROXY", "GOVCS", "GOTOOLCHAIN", "GOENV", "GOFLAGS", "HOME"} <= names
    assert "GOTOOLCHAIN=local" in text and "GOVCS=*:off" in text and "GOENV=off" in text
    assert not list((tmp_path / "store").rglob("main.go")) and not list(tmp_path.rglob("secret.txt"))
    assert not (tmp_path / "store" / "fora.txt").exists() and not (tmp_path / "fora.txt").exists()


@real_go
def test_two_downloads_at_the_same_time_share_one_cache(proxy: Path, tmp_path: Path) -> None:
    """O servidor só entrega o .zip quando os dois downloads o pediram: eles ficam de fato ao mesmo tempo."""
    files = manifest(Module())
    with http_proxy(proxy) as server, ThreadPoolExecutor(2) as pool:
        server.together = threading.Barrier(2)
        results = list(pool.map(lambda _: guard(server.url).fetch("go", files, tmp_path / "store"), range(2)))
        assert sum(request.endswith(".zip") for request in server.requests) == 2
    assert {result.status for result in results} == {FetchStatus.READY}, [r.log for r in results]
    assert {result.deps for result in results} == set(accepted(tmp_path / "store"))
    assert len(list((tmp_path / "store" / "go").iterdir())) == 1


@real_go
def test_folder_without_ok_is_not_accepted_and_is_downloaded_again(proxy: Path, tmp_path: Path) -> None:
    files = manifest(Module())
    broken = tmp_path / "store" / "go" / key(files)
    broken.mkdir(parents=True)
    (broken / "meio-baixado").write_text("x")
    found = guard(proxy.as_uri()).fetch("go", files, tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.READY, broken)
    assert not (broken / "meio-baixado").exists() and (broken / ".ok").is_file()


@real_go
def test_crash_in_the_middle_of_the_download_leaves_no_accepted_cache(proxy: Path, tmp_path: Path) -> None:
    """O processo da factory morre com kill -9 enquanto o Go baixa. Depois, outro processo baixa de novo."""
    files = manifest(Module())
    store = tmp_path / "store"
    with http_proxy(proxy) as server:
        server.hang = threading.Event()
        script = (
            "import sys, json\n"
            "from pathlib import Path\n"
            "from factory.adapters import SystemClock\n"
            "from factory.guards.packages import PackageGuard\n"
            "args = json.loads(sys.argv[1])\n"
            "g = PackageGuard(None, SystemClock(), go=args['go'], go_proxy=args['proxy'], go_sumdb='off')\n"
            "files = {k: v.encode() for k, v in args['files'].items()}\n"
            "g.fetch('go', files, Path(args['store']))\n"
        )
        payload = {
            "go": GO,
            "proxy": server.url,
            "store": str(store),
            "files": {k: v.decode() for k, v in files.items()},
        }
        child = subprocess.Popen([sys.executable, "-c", script, json.dumps(payload)])
        try:
            for _ in range(200):
                if any(request.endswith(".zip") for request in server.requests):
                    break
                threading.Event().wait(0.05)
            assert any(request.endswith(".zip") for request in server.requests), "o download nem começou"
        finally:
            child.send_signal(signal.SIGKILL)
            child.wait()
        assert accepted(store) == []
    found = guard(proxy.as_uri()).fetch("go", files, store)
    assert found.status is FetchStatus.READY, found.log
    assert accepted(store) == [found.deps]


@real_go
def test_server_that_hangs_past_the_time_limit_is_offline(proxy: Path, tmp_path: Path) -> None:
    with http_proxy(proxy) as server:
        server.hang = threading.Event()
        found = guard(server.url, download_s=2).fetch("go", manifest(Module()), tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.OFFLINE, None)
    assert accepted(tmp_path / "store") == []


@real_go
@pytest.mark.parametrize("fault", ["fechado", 503, 429, "cortado"])
def test_server_that_does_not_answer_is_offline_after_retries(proxy: Path, tmp_path: Path, fault: object) -> None:
    clock = FakeClock()
    with http_proxy(proxy) as server:
        url = "http://127.0.0.1:1" if fault == "fechado" else server.url
        server.status = fault if isinstance(fault, int) else None
        server.cut = fault == "cortado"
        packages = PackageGuard(FakeLockfiles(), clock, go=GO or "go", go_proxy=url, go_sumdb="off")
        found = packages.fetch("go", manifest(Module()), tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.OFFLINE, None), found.log
    assert len(clock.slept) == 2  # três tentativas, com espera entre elas
    assert accepted(tmp_path / "store") == []


@real_go
@pytest.mark.parametrize("status", [404, 410, 403])
def test_server_that_answers_no_is_a_refusal(proxy: Path, tmp_path: Path, status: int) -> None:
    clock = FakeClock()
    with http_proxy(proxy) as server:
        server.status = status
        packages = PackageGuard(FakeLockfiles(), clock, go=GO or "go", go_proxy=server.url, go_sumdb="off")
        found = packages.fetch("go", manifest(Module()), tmp_path / "store")
    assert (found.status, found.deps) == (FetchStatus.REFUSED, None), found.log
    assert clock.slept == []


def test_missing_go_program_is_a_refusal_that_says_so(tmp_path: Path) -> None:
    found = guard(go=str(tmp_path / "sem-go")).fetch("go", manifest(Module()), tmp_path / "store")
    assert found.status is FetchStatus.REFUSED
    assert "`go`" in found.log


@real_go
@network
def test_real_proxy_and_checksum_database(tmp_path: Path) -> None:
    """O exemplo da etapa 0 (proof1c-prefetch.log), com o proxy e a base de somas oficiais."""
    files = {
        "go.mod": b"module example.test/dep\n\ngo 1.22\n\nrequire github.com/google/uuid v1.6.0\n",
        "go.sum": (
            b"github.com/google/uuid v1.6.0 h1:NIvaJDMOsjHA8n1jAhLSgzrAzy1Hgr+hNrb57e+94F0=\n"
            b"github.com/google/uuid v1.6.0/go.mod h1:TIyPZe4MgqvfeYDBFedMoGGpEw/LqOeaOT+nhxU+yHo=\n"
        ),
    }
    packages = PackageGuard(FakeLockfiles(), FakeClock(), go=GO or "go")
    found = packages.fetch("go", files, tmp_path / "store")
    assert found.status is FetchStatus.READY, found.log
    assert found.deps is not None and (found.deps / "github.com/google/uuid@v1.6.0" / "uuid.go").is_file()
    files["go.sum"] = files["go.sum"].replace(b"NIvaJ", b"NIvaK")
    assert packages.fetch("go", files, tmp_path / "other").status is FetchStatus.REFUSED


# --------------------------------------------------------------------------- toolchain


def test_go_toolchain_reads_the_downloaded_cache_and_never_the_network(tmp_path: Path) -> None:
    deps, cache = tmp_path / "deps", tmp_path / "cache"
    found = guard().toolchain(("go", "make"), deps, cache, online=False)
    assert found.programs == ("go", "make") and found.deps == (deps,) and found.cache == cache
    assert found.env == {
        "GOCACHE": f"{cache}/go-build",
        "GOPATH": f"{cache}/go",
        "GOMODCACHE": str(deps),
        "GOPROXY": "off",
        "GOENV": "off",
        "GOTOOLCHAIN": "local",
        "GOTELEMETRY": "off",
    }


def test_go_toolchain_online_uses_the_official_proxy_and_its_own_cache(tmp_path: Path) -> None:
    found = guard().toolchain(("go",), tmp_path / "deps", tmp_path / "cache", online=True)
    assert found.deps == ()
    assert found.env["GOPROXY"] == "https://proxy.golang.org"
    assert found.env["GOMODCACHE"] == f"{tmp_path / 'cache'}/go-mod"
    assert found.env["SSL_CERT_FILE"] == "/etc/ssl/cert.pem"
    assert found.env["GOFLAGS"] == "-modcacherw"  # senão a limpeza do cache falha


def test_go_toolchain_without_downloaded_deps_keeps_a_cache_of_its_own(tmp_path: Path) -> None:
    found = guard().toolchain(("go",), None, tmp_path / "cache", online=False)
    assert found.deps == () and found.env["GOPROXY"] == "off"
    assert found.env["GOMODCACHE"] == f"{tmp_path / 'cache'}/go-mod"


def test_uv_toolchain_and_programs_outside_the_table(tmp_path: Path) -> None:
    found = guard().toolchain(("uv", "make"), None, tmp_path / "cache", online=False)
    assert found.env == {"UV_CACHE_DIR": f"{tmp_path / 'cache'}/uv", "UV_PYTHON_PREFERENCE": "only-system"}
    assert guard().toolchain(("make",), None, tmp_path / "cache", online=False).env == {}
