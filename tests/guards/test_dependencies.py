"""Nenhum pacote é instalado aqui: o guard só lê o texto do lock. PyPI, OSV e GitHub são um servidor HTTP local."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from factory.assets import assets_dir
from factory.contracts import DependencyReport, DependencyStatus
from factory.guards import LockfileGuard

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.ms = 0

    def now(self) -> datetime:
        return NOW

    def monotonic_ms(self) -> int:
        return self.ms

    def sleep(self, seconds: float) -> None:
        self.ms += int(seconds * 1000)


def digest(name: str, version: str) -> str:
    return (name + version).encode().hex().ljust(64, "0")[:64]


@dataclass
class Release:
    """Um pacote saudável. Cada teste muda só o que quer provar."""

    name: str
    version: str = "1.0"
    age_days: int = 100
    project_age_days: int = 2000
    yanked: bool = False
    license: str | None = "MIT"
    classifiers: tuple[str, ...] = ()
    status: str = "active"
    sha256: str | None = None  # None: igual ao do lock
    osv: tuple[str, ...] = ()
    github: tuple[str, ...] = ()
    malware: tuple[str, ...] = ()

    @property
    def file(self) -> dict[str, Any]:
        return {
            "filename": f"{self.name}-{self.version}-py3-none-any.whl",
            "digests": {"sha256": self.sha256 or digest(self.name, self.version)},
            "yanked": self.yanked,
            "upload_time_iso_8601": (NOW - timedelta(days=self.age_days)).isoformat(),
        }


@dataclass
class Internet:
    url: str = ""
    releases: list[Release] = field(default_factory=list)
    broken: dict[str, int | bytes] = field(default_factory=dict)  # trecho do caminho -> status ou corpo
    failures_left: int | None = None  # None: falha sempre
    requests: list[str] = field(default_factory=list)

    def find(self, name: str, version: str | None = None) -> list[Release]:
        return [r for r in self.releases if r.name == name and version in (None, r.version)]

    def answer(self, path: str, body: Any) -> tuple[int, Any]:
        url = urlsplit(path)
        parts = [unquote(p) for p in url.path.split("/") if p]
        if parts[:1] == ["simple"]:
            found = self.find(parts[1])
            if not found:
                return 404, {}
            oldest = NOW - timedelta(days=found[0].project_age_days)
            return 200, {"project-status": {"status": found[0].status}, "files": [{"upload-time": oldest.isoformat()}]}
        if parts[:1] == ["pypi"]:
            found = self.find(parts[1], parts[2])
            if not found:
                return 404, {}
            r = found[0]
            info = {"license": r.license, "license_expression": None, "classifiers": list(r.classifiers)}
            return 200, {"info": {**info, "yanked": r.yanked}, "urls": [r.file]}
        if parts == ["v1", "querybatch"]:
            return 200, {"results": [self._osv(q) for q in body["queries"]]}
        if parts == ["advisories"]:
            return 200, self._advisories(parse_qs(url.query))
        return 404, {}

    def _osv(self, query: Any) -> dict[str, Any]:
        ids = [i for r in self.find(query["package"]["name"], query["version"]) for i in r.osv]
        return {"vulns": [{"id": i} for i in ids]} if ids else {}

    def _advisories(self, query: dict[str, list[str]]) -> list[Any]:
        kind, found = query["type"][0], []
        for item in query["affects"][0].split(","):
            name, _, version = item.partition("@")
            for release in self.find(name, version):
                ids = release.malware if kind == "malware" else release.github
                found += [{"ghsa_id": i, "vulnerabilities": [{"package": {"name": name}}]} for i in ids]
        return found


@contextmanager
def internet(*releases: Release) -> Iterator[Internet]:
    net = Internet(releases=list(releases))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._reply(None)

        def do_POST(self) -> None:
            self._reply(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        def _reply(self, body: Any) -> None:
            net.requests.append(self.path)
            fault = next((v for k, v in net.broken.items() if k in self.path), None)
            if fault is not None and net.failures_left is not None:
                net.failures_left -= 1
                if net.failures_left < 0:
                    fault = None
            if isinstance(fault, bytes):
                status, payload = 200, fault
            elif fault is not None:
                status, payload = fault, b"{}"
            else:
                status, data = net.answer(self.path, body)
                payload = json.dumps(data).encode()
            self.send_response(status)
            if status in (301, 302):
                self.send_header("Location", "/simple/outro/")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    net.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield net
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


# --------------------------------------------------------------------------- locks

POLICY = assets_dir() / "defaults" / "access.yml"
PYPI = 'registry = "https://pypi.org/simple"'
FILES = "https://files.pythonhosted.org/packages/aa"


def package(name: str, version: str = "1.0", needs: Sequence[str] = (), source: str = PYPI, files: str = FILES) -> str:
    needed = "".join(f'    {{ name = "{n}" }},\n' for n in needs)
    wheel = f'{{ url = "{files}/{name}-{version}-py3-none-any.whl", hash = "sha256:{digest(name, version)}" }}'
    return (
        f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ {source} }}\n'
        f"dependencies = [\n{needed}]\nwheels = [\n    {wheel},\n]\n\n"
    )


def lock(path: Path, direct: Sequence[str], *packages: str, dev: Sequence[str] = ()) -> Path:
    def names(items: Sequence[str]) -> str:
        return ", ".join(f'{{ name = "{n}" }}' for n in items)

    root = (
        'version = 1\nrequires-python = ">=3.14"\n\n[[package]]\nname = "app"\nversion = "0.1.0"\n'
        f'source = {{ editable = "." }}\ndependencies = [{names(direct)}]\n\n'
        f"[package.dev-dependencies]\ndev = [{names(dev)}]\n\n"
    )
    path.write_text(root + "".join(packages), encoding="utf-8")
    return path


@pytest.fixture
def net() -> Iterator[Internet]:
    with internet(Release("alfa"), Release("beta")) as served:
        yield served


def check(net: Internet, lockfile: Path, base: Path | None = None) -> DependencyReport:
    guard = LockfileGuard(POLICY, FakeClock(), pypi_url=net.url, osv_url=net.url, github_url=net.url)
    return guard.check(lockfile, base)


def only(net: Internet, tmp_path: Path, release: Release) -> DependencyReport:
    net.releases = [release]
    return check(net, lock(tmp_path / "uv.lock", [release.name], package(release.name, release.version)))


def test_healthy_lock_is_approved(net: Internet, tmp_path: Path) -> None:
    path = lock(tmp_path / "uv.lock", ["alfa"], package("alfa", needs=["beta"]), package("beta"))
    report = check(net, path)
    assert report.status is DependencyStatus.APPROVED
    assert report.problems == {}
    assert report.subject_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"osv": ("PYSEC-1",)}, "PYSEC-1"),
        ({"github": ("GHSA-1",)}, "GHSA-1"),
        ({"malware": ("GHSA-mal",)}, "GHSA-mal"),
        ({"yanked": True}, "retirada"),
        ({"age_days": 6}, "6 dias"),
        ({"project_age_days": 729}, "729 dias"),
        ({"license": None}, "licença"),
        ({"license": "UNKNOWN"}, "licença"),
        ({"status": "archived"}, "arquivado"),
        ({"status": "quarantined"}, "quarentena"),
        ({"status": "deprecated"}, "abandonado"),
        ({"classifiers": ("License :: X", "Development Status :: 7 - Inactive")}, "abandonado"),
        ({"sha256": "f" * 64}, "hash"),
    ],
)
def test_each_rule_blocks(net: Internet, tmp_path: Path, change: dict[str, object], reason: str) -> None:
    report = only(net, tmp_path, replace(Release("alfa"), **change))  # type: ignore[arg-type]
    assert report.status is DependencyStatus.VIOLATION
    assert reason in " ".join(report.problems["alfa 1.0"])


def test_limits_are_inclusive(net: Internet, tmp_path: Path) -> None:
    assert only(net, tmp_path, Release("alfa", age_days=7, project_age_days=730)).status is DependencyStatus.APPROVED


def test_license_from_classifier_is_enough(net: Internet, tmp_path: Path) -> None:
    release = Release("alfa", license=None, classifiers=("License :: OSI Approved :: MIT License",))
    assert only(net, tmp_path, release).status is DependencyStatus.APPROVED


def test_vulnerable_indirect_dependency_blocks(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa"), Release("beta", osv=("PYSEC-2",))]
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa", needs=["beta"]), package("beta")))
    assert report.status is DependencyStatus.VIOLATION
    assert list(report.problems) == ["beta 1.0"]


def test_github_blames_only_the_affected_package(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa", github=("GHSA-1",)), Release("beta", github=("GHSA-2",)), Release("gama")]
    packages = [package(name) for name in ("alfa", "beta", "gama")]
    report = check(net, lock(tmp_path / "uv.lock", ["alfa", "beta", "gama"], *packages))
    assert "GHSA-1" in report.problems["alfa 1.0"][0] and "GHSA-2" not in report.problems["alfa 1.0"][0]
    assert "gama 1.0" not in report.problems


@pytest.mark.parametrize(
    "source",
    [
        'registry = "https://pypi.example.org/simple"',
        'git = "https://github.com/OWNER/REPO?rev=main#abc"',
        'url = "https://example.org/alfa.whl"',
        'path = "vendor/alfa.whl"',
        'directory = "vendor/alfa"',
        'editable = "vendor/alfa"',
        'editable = "."',
    ],
)
def test_other_source_blocks_without_asking_the_network(net: Internet, tmp_path: Path, source: str) -> None:
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa", source=source)))
    assert report.status is DependencyStatus.VIOLATION
    assert net.requests == []


def test_file_outside_the_official_host_blocks(net: Internet, tmp_path: Path) -> None:
    files = "https://files.pythonhosted.org.example.org/aa"
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa", files=files)))
    assert report.status is DependencyStatus.VIOLATION


def test_source_only_package_blocks(net: Internet, tmp_path: Path) -> None:
    path = lock(tmp_path / "uv.lock", ["alfa"], package("alfa"))
    path.write_text(path.read_text(encoding="utf-8").replace("wheels = [", "other = ["), encoding="utf-8")
    assert check(net, path).status is DependencyStatus.VIOLATION


def test_strange_name_never_reaches_a_url(net: Internet, tmp_path: Path) -> None:
    report = check(net, lock(tmp_path / "uv.lock", ["../x"], package("../x")))
    assert report.status is DependencyStatus.VIOLATION
    assert net.requests == []


def test_unknown_package_blocks(net: Internet, tmp_path: Path) -> None:
    report = check(net, lock(tmp_path / "uv.lock", ["nada"], package("nada")))
    assert report.status is DependencyStatus.VIOLATION


# --------------------------------------------------------------------------- projeto novo


def test_young_indirect_of_an_approved_direct_is_a_warning(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa"), Release("beta", project_age_days=90)]
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa", needs=["beta"]), package("beta")))
    assert report.status is DependencyStatus.APPROVED
    assert report.problems["beta 1.0"][0].startswith("aviso: ")
    assert "alfa" in report.problems["beta 1.0"][0]


def test_young_indirect_of_a_refused_direct_blocks(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa", yanked=True), Release("beta", project_age_days=90)]
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa", needs=["beta"]), package("beta")))
    assert report.status is DependencyStatus.VIOLATION
    assert not report.problems["beta 1.0"][0].startswith("aviso: ")


def test_young_direct_development_dependency_blocks(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa", project_age_days=90)]
    report = check(net, lock(tmp_path / "uv.lock", [], package("alfa"), dev=["alfa"]))
    assert report.status is DependencyStatus.VIOLATION


def test_young_package_nobody_needs_blocks(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa"), Release("beta", project_age_days=90)]
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa"), package("beta")))
    assert report.status is DependencyStatus.VIOLATION


# --------------------------------------------------------------------------- comparação com a base


def test_unchanged_packages_are_not_charged(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa", osv=("PYSEC-1",)), Release("beta")]
    base = lock(tmp_path / "base.lock", ["alfa"], package("alfa"))
    same = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa")), base)
    assert same.status is DependencyStatus.APPROVED and net.requests == []
    added = check(net, lock(tmp_path / "uv.lock", ["alfa", "beta"], package("alfa"), package("beta")), base)
    assert added.status is DependencyStatus.APPROVED
    assert not any("alfa" in request for request in net.requests)


def test_swapped_file_of_the_same_version_is_charged(net: Internet, tmp_path: Path) -> None:
    base = lock(tmp_path / "base.lock", ["alfa"], package("alfa"))
    path = lock(tmp_path / "uv.lock", ["alfa"], package("alfa"))
    path.write_text(path.read_text(encoding="utf-8").replace(digest("alfa", "1.0"), "e" * 64), encoding="utf-8")
    assert check(net, path, base).status is DependencyStatus.VIOLATION


def test_young_indirect_that_becomes_direct_is_charged(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa"), Release("beta", project_age_days=90)]
    packages = [package("alfa", needs=["beta"]), package("beta")]
    base = lock(tmp_path / "base.lock", ["alfa"], *packages)
    report = check(net, lock(tmp_path / "uv.lock", ["alfa", "beta"], *packages), base)
    assert report.status is DependencyStatus.VIOLATION


def test_recent_version_is_accepted_only_when_it_fixes_a_flaw(net: Internet, tmp_path: Path) -> None:
    base = lock(tmp_path / "base.lock", ["alfa"], package("alfa"))
    new = lock(tmp_path / "uv.lock", ["alfa"], package("alfa", "1.1"))
    net.releases = [Release("alfa", osv=("PYSEC-1",)), Release("alfa", "1.1", age_days=1)]
    fixed = check(net, new, base)
    assert fixed.status is DependencyStatus.APPROVED
    assert "PYSEC-1" in fixed.problems["alfa 1.1"][0]
    net.releases = [Release("alfa"), Release("alfa", "1.1", age_days=1)]
    assert check(net, new, base).status is DependencyStatus.VIOLATION


def test_unreadable_base_charges_everything(net: Internet, tmp_path: Path) -> None:
    net.releases = [Release("alfa", osv=("PYSEC-1",))]
    base = tmp_path / "base.lock"
    base.write_text("isto não é toml [", encoding="utf-8")
    path = lock(tmp_path / "uv.lock", ["alfa"], package("alfa"))
    assert check(net, path, base).status is DependencyStatus.VIOLATION
    assert check(net, path, tmp_path / "ausente.lock").status is DependencyStatus.VIOLATION


# --------------------------------------------------------------------------- sem como verificar


@pytest.mark.parametrize("where", ["/simple/", "/pypi/", "/v1/querybatch", "/advisories"])
@pytest.mark.parametrize("fault", [500, 403, 302, b"<html>", b"[]", b"{}", b"null"])
def test_bad_answer_from_any_source_is_unverifiable(
    net: Internet, tmp_path: Path, where: str, fault: int | bytes
) -> None:
    if (where, fault) == ("/advisories", b"[]"):
        pytest.skip("lista vazia é a resposta normal do GitHub")
    net.broken = {where: fault}
    report = check(net, lock(tmp_path / "uv.lock", ["alfa"], package("alfa")))
    assert report.status is DependencyStatus.UNVERIFIABLE
    assert report.problems


def test_network_down_is_unverifiable(tmp_path: Path) -> None:
    with internet() as gone:
        pass
    report = check(gone, lock(tmp_path / "uv.lock", ["alfa"], package("alfa")))
    assert report.status is DependencyStatus.UNVERIFIABLE


def test_short_failure_is_retried(net: Internet, tmp_path: Path) -> None:
    net.broken, net.failures_left = {"/v1/querybatch": 503}, 2
    assert only(net, tmp_path, Release("alfa")).status is DependencyStatus.APPROVED


def test_incomplete_osv_answer_is_unverifiable(net: Internet, tmp_path: Path) -> None:
    net.broken = {"/v1/querybatch": b'{"results": []}'}
    assert only(net, tmp_path, Release("alfa")).status is DependencyStatus.UNVERIFIABLE


def test_expired_deadline_is_unverifiable(net: Internet, tmp_path: Path) -> None:
    class Late(FakeClock):
        def monotonic_ms(self) -> int:
            self.ms += 60_000
            return self.ms

    guard = LockfileGuard(POLICY, Late(), pypi_url=net.url, osv_url=net.url, github_url=net.url)
    report = guard.check(lock(tmp_path / "uv.lock", ["alfa"], package("alfa")), None)
    assert report.status is DependencyStatus.UNVERIFIABLE


@pytest.mark.parametrize("content", [None, "isto não é toml [", "version = 99\n", "version = 1\n"])
def test_unreadable_lock_is_never_approved(net: Internet, tmp_path: Path, content: str | None) -> None:
    path = tmp_path / "uv.lock"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    report = check(net, path)
    assert report.status is DependencyStatus.VIOLATION
    assert report.problems["uv.lock"]
    assert net.requests == []
