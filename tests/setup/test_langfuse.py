"""Histórico opcional: senha nova não pode encontrar volume antigo sem aviso. Docker e Langfuse são falsos."""

from __future__ import annotations

import base64
import re
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from factory.setup import installer, langfuse

DELETE = "docker compose -p historico-de-teste down --volumes"
QUESTION = "docker volume ls --quiet --filter label=com.docker.compose.project=historico-de-teste"


def env_of(mac):
    return mac.factory / "secrets" / "langfuse.env"


def docker_calls(mac) -> list[str]:
    return [call for call in mac.calls if call.startswith("docker")]


# --------------------------------------------------------------------------- instalar


def test_old_volumes_stop_new_secrets_but_not_the_install(mac, capsys):
    mac.fake("docker", "echo historico-de-teste_postgres_data")
    assert mac.install() == 0
    out = capsys.readouterr().out
    assert not env_of(mac).exists()
    assert mac.settings.exists() and mac.plugin.exists()
    assert "outra senha" in out and DELETE in out and str(env_of(mac)) in out
    assert "Gerar senhas" not in out and "Para ligar o histórico" not in out
    assert docker_calls(mac) == [QUESTION]

    mac.fake("docker", "exit 0")  # a pessoa apagou o histórico
    assert mac.install() == 0
    assert env_of(mac).exists()


def test_old_secret_file_is_accepted_and_never_replaced(mac, capsys):
    mac.fake("docker", "echo historico-de-teste_postgres_data")
    env_of(mac).parent.mkdir(parents=True)
    env_of(mac).write_text("LANGFUSE_PUBLIC_KEY=antiga\n")
    assert mac.install() == 0
    assert env_of(mac).read_text() == "LANGFUSE_PUBLIC_KEY=antiga\n"
    assert "outra senha" not in capsys.readouterr().out
    assert docker_calls(mac) == []
    assert mac.uninstall() == 0
    assert env_of(mac).read_text() == "LANGFUSE_PUBLIC_KEY=antiga\n"
    assert DELETE not in capsys.readouterr().out


@pytest.mark.parametrize("body", [None, "echo erro; exit 1", "exit 0", "exec sleep 5"])
def test_without_docker_answer_secrets_are_created_as_before(mac, monkeypatch, body):
    if body is None:
        (mac.bin / "docker").unlink()
    else:
        mac.fake("docker", body)
    real = langfuse.run
    monkeypatch.setattr(langfuse, "run", lambda argv, timeout: real(argv, min(timeout, 0.5)))
    assert mac.install() == 0
    assert env_of(mac).exists()


def test_dry_run_explains_and_refusing_history_does_not_ask_docker(mac, answers: Callable[..., list[str]], capsys):
    mac.fake("docker", "echo historico-de-teste_postgres_data")
    start = mac.snapshot()
    assert mac.install("--dry-run", "--history") == 0
    assert DELETE in capsys.readouterr().out and mac.snapshot() == start
    asked = len(docker_calls(mac))
    answers("", "", "")
    assert installer.install(mac.factory, mac.assets, []) == 0
    assert len(docker_calls(mac)) == asked
    assert DELETE not in capsys.readouterr().out


# --------------------------------------------------------------------------- desfazer


def test_uninstall_shows_how_to_delete_the_history_and_never_runs_it(mac, capsys):
    mac.install()
    before = docker_calls(mac)
    assert mac.uninstall("--dry-run") == 0
    assert str(env_of(mac)) in capsys.readouterr().out
    assert mac.uninstall() == 0
    out = capsys.readouterr().out
    assert DELETE in out and "continuam no Docker" in out
    assert docker_calls(mac) == before


def test_uninstall_is_silent_when_the_secrets_stay(mac, capsys):
    mac.install()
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


def doctor(mac, capsys) -> tuple[int, str]:
    capsys.readouterr()
    code = installer.doctor(mac.factory, mac.assets, None)
    return code, capsys.readouterr().out


def test_doctor_stopped(mac, capsys):
    mac.install()
    code, out = doctor(mac, capsys)
    assert code == 0 and "preparado, mas parado" in out


def test_doctor_accepted_keys(mac, server, capsys):
    mac.install()
    code, out = doctor(mac, capsys)
    assert code == 0 and "aceita as senhas" in out
    values = dict(row.split("=", 1) for row in env_of(mac).read_text().splitlines())
    assert server.logins == [f"{values['LANGFUSE_PUBLIC_KEY']}:{values['LANGFUSE_SECRET_KEY']}"]
    assert server.paths == ["/api/public/health", "/api/public/projects"]


@pytest.mark.parametrize(
    ("status", "shown"), [(401, "não aceita"), (403, "não aceita"), (500, "não consegui"), (302, "não consegui")]
)
def test_doctor_tells_password_difference_without_showing_it(mac, server, capsys, status, shown):
    mac.install()
    server.status = status
    code, out = doctor(mac, capsys)
    assert code == 1 and shown in out and DELETE in out and str(env_of(mac)) in out
    assert "/outro" not in server.paths
    for row in env_of(mac).read_text().splitlines():
        key, value = row.split("=", 1)
        if re.search("KEY|PASSWORD|AUTH|SALT|SECRET", key):
            assert value not in out


def test_broken_compose_stops_before_any_change(mac):
    mac.install()
    (mac.assets / "infra" / "langfuse" / "compose.yaml").write_text("services: {}\n")
    start = mac.snapshot()
    assert mac.uninstall() == 1
    assert mac.snapshot() == start
