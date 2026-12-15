from __future__ import annotations

import json
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from factory.guards import webfetch_gate

SCRIPT = Path(webfetch_gate.__file__)
SYSTEM_PYTHON = Path("/usr/bin/python3")


def resolves_to(*addresses: str) -> Callable[..., Any]:
    return lambda *_, **__: [(0, 0, 0, "", (address, 443)) for address in addresses]


@pytest.mark.parametrize(
    "url", ["https://docs.example.org/a?b=c", "http://example.org", "https://example.org:443/@escopo/pacote"]
)
def test_public_site_is_allowed(url: str) -> None:
    assert webfetch_gate.refusal(url, resolves_to("93.184.215.14", "2606:2800:21f:cb07::1")) is None


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",  # noqa: S104
        "224.0.0.1",
        "::1",
        "fe80::1%en0",
        "fd00::1",
        "::ffff:127.0.0.1",
        "::127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
def test_name_that_resolves_to_a_private_address_is_denied(address: str) -> None:
    assert webfetch_gate.refusal("https://example.org", resolves_to("93.184.215.14", address))


@pytest.mark.parametrize(
    "url",
    [
        None,
        "file:///etc/passwd",
        "ftp://example.org",
        "https://localhost",
        "https://mac",
        "https://example.org:8080",
        "https://maria:senha@example.org",
        "https://example.org\\@127.0.0.1",
        "https://example.org/a b",
        "https://exámple.org",
        "https://example.org/" + "a" * 500,
        "https://",
    ],
)
def test_bad_address_is_denied_without_resolving(url: object) -> None:
    def never(*_: object, **__: object) -> Any:
        raise AssertionError("não devia consultar o DNS")

    assert webfetch_gate.refusal(url, never)


def run(log: Path, stdin: str, python: str = sys.executable) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [python, "-I", str(SCRIPT), str(log)], input=stdin, capture_output=True, text=True, timeout=20, check=False
    )


def call(url: str) -> str:
    return json.dumps({"session_id": "s-1", "tool_input": {"url": url}})


@pytest.mark.parametrize("python", [sys.executable, str(SYSTEM_PYTHON)])
def test_process_records_before_answering(tmp_path: Path, python: str) -> None:
    if not Path(python).exists():
        pytest.skip("sem o Python do sistema")
    log = tmp_path / "sites.log"
    allowed = run(log, call("https://93.184.215.14/x"), python)
    assert (allowed.returncode, allowed.stderr) == (0, "")
    denied = run(log, call("http://127.0.0.1:80/"), python)
    assert denied.returncode == 2 and "rede privada" in denied.stderr
    first, second = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert (first["url"], first["denied"], first["session"]) == ("https://93.184.215.14/x", None, "s-1")
    assert second["denied"]
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_credential_is_not_written_to_the_log(tmp_path: Path) -> None:
    log = tmp_path / "sites.log"
    password = "correto-" + "cavalo"
    assert run(log, call(f"https://maria:{password}@example.org/")).returncode == 2
    assert run(log, call(f"https://maria:{password}@example.org/" + "a" * 600)).returncode == 2
    assert password not in log.read_text(encoding="utf-8")


@pytest.mark.parametrize("stdin", ["", "{}", "[]", '{"tool_input": {}}'])
def test_unreadable_request_is_denied(tmp_path: Path, stdin: str) -> None:
    assert run(tmp_path / "sites.log", stdin).returncode == 2


def test_no_log_means_no_access(tmp_path: Path) -> None:
    target = tmp_path / "outro"
    target.write_text("", encoding="utf-8")
    link = tmp_path / "sites.log"
    link.symlink_to(target)
    assert run(link, call("https://93.184.215.14/")).returncode == 2
    assert run(tmp_path / "nada" / "sites.log", call("https://93.184.215.14/")).returncode == 2
    assert target.read_text(encoding="utf-8") == ""
