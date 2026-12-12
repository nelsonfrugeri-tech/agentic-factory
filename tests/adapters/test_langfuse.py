"""LangfuseHistory com um servidor HTTP falso nesta máquina. Nenhuma falha pode chegar ao run."""

from __future__ import annotations

import base64
import json
import threading
import time
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from adapter_lab import FakeClock, MaskingRedactor

from factory.adapters import LangfuseHistory
from factory.contracts import AgentRole, Event, HistoryResult, StepMeasurement, TokenUsage

RUN = "r-20261212-teste1"
OFFLINE = HistoryResult(available=False, entries=(), truncated=False)


class Server(HTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[tuple[str, dict[str, str], bytes]] = []
        self.replies: list[object] = [{}]
        self.status = 200
        self.delay = 0.0

    def handle_error(self, *_: object) -> None:
        """O cliente que desiste da espera fecha a conexão; isso é esperado."""


class Handler(BaseHTTPRequestHandler):
    server: Server

    def do_GET(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        time.sleep(self.server.delay)
        reply = self.server.replies[0] if len(self.server.replies) == 1 else self.server.replies.pop(0)
        self.send_response(self.server.status)
        self.send_header("Location", "/outro")
        self.end_headers()
        self.wfile.write(reply if isinstance(reply, bytes) else json.dumps(reply).encode())

    do_POST = do_GET

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def env_file(tmp_path: Path, url: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(f"# local\nLANGFUSE_BASE_URL={url}\nLANGFUSE_PUBLIC_KEY=pk-teste\nLANGFUSE_SECRET_KEY='sk-teste'\n")
    return path


@pytest.fixture
def history(server: Server, tmp_path: Path) -> LangfuseHistory:
    path = env_file(tmp_path, f"http://127.0.0.1:{server.server_port}")
    return LangfuseHistory(path, MaskingRedactor(), FakeClock())


def event(number: int, name: str = "ci_failed", **data: object) -> Event:
    at = datetime(2026, 12, 12, 14, 0, number, 123456, tzinfo=UTC)
    return Event(f"{RUN}-{number}", RUN, f"{RUN}/build/1/1/main", name, {"project_id": "dono/projeto", **data}, at)


def step(cost: int | None, output: int | None = 7) -> StepMeasurement:
    tokens = TokenUsage(0, None, 3, output)
    choice = ("claude-code", "haiku", "claude-haiku-5-5", "low")
    return StepMeasurement(
        "factory.measurement/1", f"{RUN}/build/1/1/main", AgentRole.DEVELOPER, None, 1, *choice, 2_000, 3, tokens, cost
    )


def spans(server: Server, request: int = 0) -> list[dict[str, object]]:
    body = json.loads(server.requests[request][2])
    found: list[dict[str, object]] = body["resourceSpans"][0]["scopeSpans"][0]["spans"]
    return found


def attributes(span: Mapping[str, object]) -> dict[str, str]:
    items = span["attributes"]
    assert isinstance(items, list)
    return {item["key"]: str(next(iter(item["value"].values()))) for item in items}


# ------------------------------------------------------------------ envio


def test_export_is_authenticated_redacted_and_repeatable(server: Server, history: LangfuseHistory) -> None:
    events = [event(1, log="falhou com SEGREDO", parts=[{"token": "SEGREDO"}])]
    assert history.export(events, [step(6063)])
    assert history.export(events, [step(6063)])
    path, headers, body = server.requests[0]
    assert path == "/api/public/otel/v1/traces"
    assert base64.b64decode(headers["authorization"].removeprefix("Basic ")) == b"pk-teste:sk-teste"
    assert b"SEGREDO" not in body
    assert spans(server, 0) == spans(server, 1)  # mesmos identificadores e horários: repetir não duplica
    first, measured = spans(server)
    assert first["traceId"] == measured["traceId"]
    assert first["spanId"] != measured["spanId"]
    assert first["endTimeUnixNano"] == "1797084001123456000"
    assert int(str(measured["endTimeUnixNano"])) - int(str(measured["startTimeUnixNano"])) == 2_000_000_000
    assert attributes(first)["langfuse.session.id"] == RUN
    assert attributes(first)["langfuse.observation.level"] == "ERROR"


def test_unknown_cost_is_absent_and_never_estimated(server: Server, history: LangfuseHistory) -> None:
    history.export([event(1)], [step(None)])
    history.export([event(1)], [step(0)])
    unknown, zero = attributes(spans(server, 0)[1]), attributes(spans(server, 1)[1])
    assert json.loads(unknown["langfuse.observation.usage_details"]) == {
        "input": 0,
        "cache_read_input_tokens": 3,
        "output": 7,
    }
    assert not {"langfuse.observation.cost_details", "langfuse.observation.model.name"} & set(unknown)
    assert unknown["langfuse.observation.metadata.model_used"] == "claude-haiku-5-5"
    assert json.loads(zero["langfuse.observation.cost_details"]) == {"total": 0.0}


@pytest.mark.parametrize("status", [302, 401, 500])
def test_failed_export_returns_false_and_waits_before_retrying(server: Server, tmp_path: Path, status: int) -> None:
    clock = FakeClock()
    path = env_file(tmp_path, f"http://127.0.0.1:{server.server_port}")
    history = LangfuseHistory(path, MaskingRedactor(), clock)
    server.status = status
    assert not history.export([event(1)], [])
    server.status = 200
    assert not history.export([event(1)], [])
    assert len(server.requests) == 1  # não segue redirecionamento e não insiste na hora
    clock.sleep(61)
    assert history.export([event(1)], [])


def test_partial_export_is_not_success(server: Server, history: LangfuseHistory) -> None:
    server.replies = [{"partialSuccess": {"rejectedSpans": "1"}}]
    assert not history.export([event(1)], [])


def test_slow_server_does_not_hold_the_run(
    server: Server, history: LangfuseHistory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("factory.adapters.langfuse.CALL_SECONDS", 0.2)
    server.delay = 1.0
    started = time.monotonic()
    assert not history.export([event(1)], [])
    assert history.search("dono/projeto", "", None, 5) == OFFLINE
    assert time.monotonic() - started < 0.9


@pytest.mark.parametrize("url", ["http://127.0.0.1:9", "https://langfuse.example.org", "file:///etc/hosts", "%%%"])
def test_offline_or_remote_address_is_only_unavailable(tmp_path: Path, url: str) -> None:
    history = LangfuseHistory(env_file(tmp_path, url), MaskingRedactor(), FakeClock())
    assert not history.export([event(1)], [])
    assert history.search("dono/projeto", "", None, 5) == OFFLINE


def test_missing_env_file_is_only_unavailable(tmp_path: Path) -> None:
    history = LangfuseHistory(tmp_path / "não-existe", MaskingRedactor(), FakeClock())
    assert not history.export([event(1)], [])
    assert history.search("dono/projeto", "", None, 5) == OFFLINE
    assert history.export([], [])


# ------------------------------------------------------------------ leitura


def observation(text: str, at: datetime) -> dict[str, object]:
    stamp = at.isoformat().replace("+00:00", "Z")
    step_id = {"step_id": f"{RUN}/build/1/1/main"}
    return {"name": "ci_failed", "sessionId": RUN, "startTime": stamp, "output": text, "metadata": step_id}


def test_search_filters_by_project_and_redacts_again(server: Server, history: LangfuseHistory) -> None:
    at = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
    server.replies = [{"data": [observation("antigo SEGREDO", at)], "meta": {}}]
    result = history.search("dono/projeto", "Antigo", RUN, 5)
    (entry,) = result.entries
    assert (result.available, result.truncated) == (True, False)
    assert (entry.text, entry.at, entry.step_id) == ("ci_failed: antigo ***", at, f"{RUN}/build/1/1/main")
    query = parse_qs(urlsplit(server.requests[0][0]).query)
    filters = {(item["column"], item.get("key")): item["value"] for item in json.loads(query["filter"][0])}
    assert filters == {
        ("type", None): "EVENT",
        ("metadata", "project_id"): "dono/projeto",
        ("output", None): "Antigo",
        ("sessionId", None): RUN,
    }


def test_search_follows_pages_up_to_the_limit(server: Server, history: LangfuseHistory) -> None:
    at = datetime(2026, 12, 12, 11, 0, tzinfo=timezone(timedelta(hours=-3)))
    page = {"data": [observation("a", at), observation("b", at)], "meta": {"cursor": "mais"}}
    server.replies = [page]
    result = history.search("dono/projeto", "", None, 3)
    assert [entry.text[-1] for entry in result.entries] == ["a", "b", "a"]
    assert result.entries[0].at == datetime(2026, 12, 12, 14, 0, tzinfo=UTC)
    assert result.truncated
    assert "cursor=mais" in server.requests[1][0]


@pytest.mark.parametrize("reply", [b"<html>", {}, {"data": None}, {"data": [{}], "meta": {}}])
def test_unreadable_reply_is_unavailable_and_never_empty(
    server: Server, history: LangfuseHistory, reply: object
) -> None:
    server.replies = [reply]
    assert history.search("dono/projeto", "", None, 5) == OFFLINE
