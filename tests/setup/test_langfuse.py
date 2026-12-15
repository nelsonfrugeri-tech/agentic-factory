"""Histórico opcional: senha nova não pode encontrar volume antigo sem aviso. Docker e Langfuse são falsos."""

from __future__ import annotations

import base64
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from factory.setup import langfuse
from factory.setup.checks import machine_checks
from factory.setup.program import installed_assets

DELETE = "docker compose -p historico-de-teste down --volumes"
QUESTION = "docker volume ls --quiet --filter label=com.docker.compose.project=historico-de-teste"


def env_of(mac):
    return mac.factory / "secrets" / "langfuse.env"


def docker_calls(mac) -> list[str]:
    return [call for call in mac.calls if call.startswith("docker")]


# --------------------------------------------------------------------------- preparar


def test_the_install_never_asks_docker_nor_prepares_the_history(mac, capsys):
    mac.fake("docker", "echo historico-de-teste_postgres_data")
    assert mac.install() == 0
    assert docker_calls(mac) == [] and not env_of(mac).exists()
    shown = capsys.readouterr().out
    assert "istórico" not in shown and "Docker" not in shown


@pytest.mark.parametrize(
    ("body", "old"),
    [("echo historico-de-teste_postgres_data", True), ("exit 0", False), ("echo erro; exit 1", False), (None, False)],
)
def test_old_volumes_are_seen_only_when_docker_answers(mac, body, old):
    mac.fake("docker", body) if body else (mac.bin / "docker").unlink()
    assert langfuse.has_old_history(mac.assets) is old
    assert docker_calls(mac) == ([QUESTION] if body else [])


def test_old_secret_file_is_accepted_and_never_replaced(mac, capsys):
    env_of(mac).parent.mkdir(parents=True)
    env_of(mac).write_text("LANGFUSE_PUBLIC_KEY=antiga\n")
    assert mac.install() == 0
    assert env_of(mac).read_text() == "LANGFUSE_PUBLIC_KEY=antiga\n"
    assert mac.uninstall() == 0
    assert env_of(mac).read_text() == "LANGFUSE_PUBLIC_KEY=antiga\n"
    assert DELETE not in capsys.readouterr().out


# --------------------------------------------------------------------------- desfazer


def test_uninstall_shows_how_to_delete_the_history_and_never_runs_it(mac, capsys):
    mac.install()
    mac.prepare_history()
    before = docker_calls(mac)
    assert mac.uninstall() == 0
    out = capsys.readouterr().out
    assert DELETE in out and "continuam no Docker" in out
    assert docker_calls(mac) == before


def test_uninstall_is_silent_when_the_secrets_stay(mac, capsys):
    mac.install()
    mac.prepare_history()
    (mac.factory / "runs" / "r-1").mkdir(parents=True)
    capsys.readouterr()
    assert mac.uninstall() == 0
    assert env_of(mac).exists()
    assert "senhas do histórico" not in capsys.readouterr().out


# --------------------------------------------------------------------------- diagnóstico


class Server:
    def __init__(self) -> None:
        self.status = 200
        self.logins: list[str] = []
        self.paths: list[str] = []


@pytest.fixture
def server(monkeypatch) -> Iterator[Server]:
    """Langfuse falso, em uma porta livre."""
    state = Server()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.paths.append(self.path)
            login = self.headers.get("Authorization")
            if login:
                state.logins.append(base64.b64decode(login.removeprefix("Basic ")).decode())
            self.send_response(200 if self.path == "/api/public/health" else state.status)
            self.send_header("Location", "/outro")
            self.end_headers()

        def log_message(self, *_: object) -> None: ...

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    monkeypatch.setattr(langfuse, "LANGFUSE_URL", f"http://127.0.0.1:{http.server_port}")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    yield state
    http.shutdown()
    http.server_close()


def doctor(mac) -> tuple[bool, str]:
    mac.install()
    mac.prepare_history()
    items = machine_checks(mac.factory, installed_assets(mac.factory))
    (item,) = [item for item in items if item.name.startswith("Langfuse")]
    assert all(other.ok for other in items if other is not item)
    return item.ok, f"{item.detail} {item.fix or ''}"


def test_doctor_stopped(mac):
    good, out = doctor(mac)
    assert good and "preparado, mas parado" in out


def test_doctor_accepted_keys(mac, server):
    good, out = doctor(mac)
    assert good and "aceita as senhas" in out
    values = dict(row.split("=", 1) for row in env_of(mac).read_text().splitlines())
    assert server.logins == [f"{values['LANGFUSE_PUBLIC_KEY']}:{values['LANGFUSE_SECRET_KEY']}"]
    assert server.paths == ["/api/public/health", "/api/public/projects"]


@pytest.mark.parametrize(
    ("status", "shown"), [(401, "não aceita"), (403, "não aceita"), (500, "não consegui"), (302, "não consegui")]
)
def test_doctor_tells_password_difference_without_showing_it(mac, server, status, shown):
    server.status = status
    good, out = doctor(mac)
    assert not good and shown in out and DELETE in out and str(env_of(mac)) in out
    assert "/outro" not in server.paths
    for row in env_of(mac).read_text().splitlines():
        key, value = row.split("=", 1)
        if re.search("KEY|PASSWORD|AUTH|SALT|SECRET", key):
            assert value not in out


def test_broken_compose_stops_before_any_change(mac):
    mac.install()
    mac.prepare_history()
    (mac.assets / "infra" / "langfuse" / "compose.yaml").write_text("services: {}\n")
    start = mac.snapshot()
    assert mac.uninstall() == 1
    assert mac.snapshot() == start


# --------------------------------------------------------------------------- enable_history


def test_local_history_without_the_install_state_refuses_in_plain_words(tmp_path):
    learned = []
    local = langfuse.LocalHistory(tmp_path / "factory", tmp_path / "assets", learned.append)
    assert not local.has_secrets()
    with pytest.raises(langfuse.PermanentError, match="Consertar"):
        local.write_secrets()
    assert learned == [] and not (tmp_path / "factory" / "secrets").exists()
    argv = local.start_argv()
    assert argv[:2] == ("docker", "compose") and str(tmp_path / "factory" / "secrets" / "langfuse.env") in argv
