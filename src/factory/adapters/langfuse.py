"""Histórico no Langfuse local: envia por OpenTelemetry e lê pela API v2. Nunca levanta e nunca atrasa o run."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from factory.contracts import Clock, Event, HistoryEntry, HistoryResult, Redactor, StepMeasurement

CALL_SECONDS: Final = 4.5  # o contrato dá 5 s
COOLDOWN_MS: Final = 60_000  # fora do ar: não gasta 5 s a cada ciclo do executor
MAX_REPLY: Final = 8_000_000
MAX_TEXT: Final = 20_000
_LOCAL_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1"})
_UNAVAILABLE: Final = HistoryResult(available=False, entries=(), truncated=False)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_: object) -> None:
        return None  # as chaves nunca seguem para outro endereço


class LangfuseHistory:
    def __init__(self, env_file: Path, redactor: Redactor, clock: Clock) -> None:
        self._env_file = env_file
        self._redactor = redactor
        self._clock = clock
        self._projects: dict[str, str] = {}  # run_id -> projeto, aprendido dos eventos
        self._retry_at_ms = 0
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def export(self, events: Sequence[Event], steps: Sequence[StepMeasurement]) -> bool:
        if not events and not steps:
            return True
        if self._clock.monotonic_ms() < self._retry_at_ms:
            return False
        sent = _bounded(lambda: self._export(events, steps), CALL_SECONDS) is True
        self._retry_at_ms = 0 if sent else self._clock.monotonic_ms() + COOLDOWN_MS
        return sent

    def search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        return _bounded(lambda: self._search(project_id, query, run_id, limit), CALL_SECONDS) or _UNAVAILABLE

    # ------------------------------------------------------------------ envio

    def _export(self, events: Sequence[Event], steps: Sequence[StepMeasurement]) -> bool:
        for event in events:
            if isinstance(project := event.data.get("project_id"), str):
                self._projects[event.run_id] = project
        ended = {event.step_id: event.at for event in sorted(events, key=lambda e: e.at) if event.step_id}
        spans = [self._event_span(event) for event in events]
        spans += [self._step_span(step, ended.get(step.step_id) or self._clock.now()) for step in steps]
        body = {
            "resourceSpans": [
                {
                    "resource": {"attributes": _attributes({"service.name": "agentic-factory"})},
                    "scopeSpans": [{"scope": {"name": "agentic-factory"}, "spans": spans}],
                }
            ]
        }
        reply = self._request("/api/public/otel/v1/traces", json.dumps(body).encode())
        rejected = _map(reply.get("partialSuccess")).get("rejectedSpans")
        return rejected in (None, 0, "0")

    def _event_span(self, event: Event) -> dict[str, object]:
        failed = any(word in event.name for word in ("fail", "error", "invalid", "refused"))
        attributes = {
            "langfuse.observation.type": "event",
            "langfuse.observation.level": "ERROR" if failed else "DEFAULT",
            "langfuse.observation.output": self._clean(event.data),
        }
        return self._span(event.run_id, event.step_id, f"event:{event.event_id}", event.name, event.at, 0, attributes)

    def _step_span(self, step: StepMeasurement, end: datetime) -> dict[str, object]:
        run_id = step.step_id.split("/", 1)[0]
        name = f"{step.role}:{step.specialist}" if step.specialist else str(step.role)
        tokens = {
            "input": step.tokens.input,
            "cache_creation_input_tokens": step.tokens.cache_creation,
            "cache_read_input_tokens": step.tokens.cache_read,
            "output": step.tokens.output,
        }
        measured = {
            "harness": step.harness,
            "model_requested": step.model_requested,
            "model_used": step.model_used,
            "effort": step.effort,
            "round_no": step.round_no,
            "turns": step.turns,
            "agent_ms": step.agent_ms,
        }
        attributes = {f"langfuse.observation.metadata.{key}": value for key, value in measured.items()}
        attributes["langfuse.observation.type"] = "generation"
        attributes["langfuse.observation.usage_details"] = json.dumps(
            {key: value for key, value in tokens.items() if value is not None}
        )
        if step.cost_microusd is not None:
            # O modelo só vai junto com o custo informado. Sozinho, ele faz o Langfuse estimar um preço.
            attributes["langfuse.observation.model.name"] = step.model_used
            attributes["langfuse.observation.cost_details"] = json.dumps({"total": step.cost_microusd / 1_000_000})
        key = f"step:{step.step_id}:{step.specialist or ''}"
        return self._span(run_id, step.step_id, key, name, end, step.agent_ms or 0, attributes)

    def _span(
        self,
        run_id: str,
        step_id: str | None,
        key: str,
        name: str,
        end: datetime,
        duration_ms: int,
        attributes: Mapping[str, object],
    ) -> dict[str, object]:
        """Mesma chave, mesmo identificador: repetir o envio não cria outra linha."""
        shared = {
            "langfuse.session.id": run_id,
            "langfuse.trace.name": run_id,
            "langfuse.trace.metadata.project_id": self._projects.get(run_id),
            "langfuse.trace.metadata.step_id": step_id,
        }
        return {
            "traceId": hashlib.sha256(run_id.encode()).hexdigest()[:32],
            "spanId": hashlib.sha256(key.encode()).hexdigest()[:16],
            "name": self._redactor.redact(name),
            "kind": 1,
            "startTimeUnixNano": _nanos(end - timedelta(milliseconds=duration_ms)),
            "endTimeUnixNano": _nanos(end),
            "attributes": _attributes({**shared, **attributes}),
        }

    def _clean(self, data: Mapping[str, object]) -> str:
        """Esconde segredo em cada valor e de novo no texto final, onde o nome do campo dá contexto ao padrão."""
        return self._redactor.redact(json.dumps(self._redact_values(data), ensure_ascii=False, default=str))[:MAX_TEXT]

    def _redact_values(self, value: object) -> object:
        if isinstance(value, str):
            return self._redactor.redact(value)
        if isinstance(value, Mapping):
            return {str(key): self._redact_values(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [self._redact_values(item) for item in value]
        return value

    # ------------------------------------------------------------------ leitura

    def _search(self, project_id: str, query: str, run_id: str | None, limit: int) -> HistoryResult:
        filters = [
            {"type": "string", "column": "type", "operator": "=", "value": "EVENT"},
            _metadata_filter("project_id", project_id),
        ]
        if query.strip():
            filters.append({"type": "string", "column": "output", "operator": "matches", "value": query.strip()})
        if run_id is not None:
            filters.append({"type": "string", "column": "sessionId", "operator": "=", "value": run_id})
        entries: list[HistoryEntry] = []
        cursor: object = None
        while True:
            params = {
                "fields": "core,basic,io,metadata",
                "limit": str(limit - len(entries)),
                "filter": json.dumps(filters),
            }
            if isinstance(cursor, str):
                params["cursor"] = cursor
            page = self._request(f"/api/public/v2/observations?{urlencode(params)}")
            data = page["data"]
            if not isinstance(data, list):
                raise TypeError("resposta fora do formato")
            entries += [self._entry(_map(item)) for item in data]
            cursor = _map(page.get("meta")).get("cursor")
            if not cursor or len(entries) >= limit:
                return HistoryResult(available=True, entries=tuple(entries[:limit]), truncated=bool(cursor))

    def _entry(self, item: Mapping[str, object]) -> HistoryEntry:
        step_id = _map(item.get("metadata")).get("step_id")
        output = item.get("output")
        return HistoryEntry(
            run_id=str(item.get("sessionId") or ""),
            step_id=step_id if isinstance(step_id, str) and step_id else None,
            at=datetime.fromisoformat(str(item["startTime"])).astimezone(UTC),
            text=self._redactor.redact(f"{item.get('name')}: {output if isinstance(output, str) else ''}"),
        )

    def _request(self, path: str, body: bytes | None = None) -> Mapping[str, object]:
        values = _read_env(self._env_file)
        base = values.get("LANGFUSE_BASE_URL") or "http://localhost:3000"
        if urlsplit(base).scheme not in ("http", "https") or urlsplit(base).hostname not in _LOCAL_HOSTS:
            raise ValueError("o histórico só fala com o Langfuse deste Mac")
        secret = values["LANGFUSE_SECRET_KEY"]
        self._redactor.learn(secret)
        login = base64.b64encode(f"{values['LANGFUSE_PUBLIC_KEY']}:{secret}".encode()).decode()
        headers = {"Authorization": f"Basic {login}", "Content-Type": "application/json"}
        headers["x-langfuse-ingestion-version"] = "4"  # sem isto, o dado demora até 10 minutos para aparecer
        request = Request(base.rstrip("/") + path, data=body, headers=headers)  # noqa: S310
        with self._opener.open(request, timeout=CALL_SECONDS) as reply:
            return _map(json.loads(reply.read(MAX_REPLY)))


def _metadata_filter(key: str, value: str) -> dict[str, str]:
    return {"type": "stringObject", "column": "metadata", "key": key, "operator": "=", "value": value}


def _bounded[T](work: Callable[[], T], seconds: float) -> T | None:
    """None em erro ou demora. O limite vale para a chamada inteira, e não para cada leitura da rede."""
    result: list[T] = []

    def run() -> None:
        try:
            result.append(work())
        except Exception:  # o histórico é opcional: nenhuma falha dele chega ao run
            return

    thread = threading.Thread(target=run, daemon=True, name="langfuse")
    thread.start()
    thread.join(seconds)
    return result[0] if result else None


def _read_env(path: Path) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text("utf-8").splitlines() if "=" in line and line[0] != "#")
    return {key.strip(): value.strip().strip("\"'") for key, value in pairs}


def _map(value: object) -> Mapping[str, object]:
    return value if isinstance(value, dict) else {}


def _nanos(at: datetime) -> str:
    """Inteiro exato: passar por float erraria alguns microssegundos, e o horário faz parte da identidade da linha."""
    delta = at - datetime(1970, 1, 1, tzinfo=UTC)
    return str((delta.days * 86_400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1_000)


def _attributes(values: Mapping[str, object]) -> list[dict[str, object]]:
    """Atributos no formato OTLP/JSON. None não é enviado: 'não informado' não vira zero nem texto vazio."""
    return [{"key": key, "value": _otlp(value)} for key, value in values.items() if value is not None]


def _otlp(value: object) -> dict[str, object]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    return {"stringValue": str(value)}
