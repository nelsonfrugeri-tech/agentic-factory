"""Modelo falso para o Claude Code real: um servidor local que responde à API de mensagens com chamadas roteirizadas.

O harness, o sandbox do macOS e a conversa gravada são os de verdade. Só o modelo é falso: não há login, rede nem custo.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import threading
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

Call = tuple[str, Mapping[str, object]]  # (ferramenta, entrada)

ARGUMENT = {"Bash": "command", "Read": "file_path", "Write": "file_path", "WebFetch": "url"}
EXTRA: Mapping[str, Mapping[str, object]] = {
    "Bash": {"description": "check"},
    "Write": {"content": "x"},
    "WebFetch": {"prompt": "x"},
}
USAGE = {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}

needs_claude = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("claude") is None, reason="precisa do Claude Code instalado no macOS"
)


def call(tool: str, argument: str) -> Call:
    return tool, {ARGUMENT[tool]: argument, **EXTRA.get(tool, {})}


def bash(command: str) -> Call:
    return call("Bash", command)


class FakeModel:
    """Cada turno: devolve o próximo grupo de chamadas, ou `pronto` quando o roteiro do turno acabou.

    Sem roteiro, segue a mensagem do teste de fuga: as linhas `- Ferramenta: argumento`, todas de uma vez.
    """

    def __init__(self, turns: Sequence[Sequence[Sequence[Call]]] = ()) -> None:
        self.turns = [list(turn) for turn in turns]
        self.prompts = 0
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
                    self._send("application/json", b'{"input_tokens": 1}')
                    return
                blocks = model.answer(body)
                if body.get("stream"):
                    self._send("text/event-stream", b"".join(_events(body, blocks)))
                else:
                    message = _message(body, blocks)
                    self._send("application/json", json.dumps(message).encode())

            def _send(self, kind: str, data: bytes) -> None:
                self.send_response(200)
                self.send_header("content-type", kind)
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, body: Mapping[str, Any]) -> list[dict[str, object]]:
        if "Bash" not in {tool.get("name") for tool in body.get("tools", [])}:
            return [{"type": "text", "text": "pronto"}]
        messages = body["messages"]
        starts = [i for i, m in enumerate(messages) if m["role"] == "user" and not _results(m)]
        turn = len(starts) - 1
        step = sum(1 for m in messages[starts[-1] :] if m["role"] == "assistant")
        script = self.turns[turn] if turn < len(self.turns) else _from_prompt(messages[starts[-1]]) if turn == 0 else []
        if step >= len(script):
            return [{"type": "text", "text": "pronto"}]
        return [
            {"type": "tool_use", "id": f"toolu_{turn}{step}{index:02d}", "name": tool, "input": dict(given)}
            for index, (tool, given) in enumerate(script[step])
        ]


@contextmanager
def fake_model(turns: Sequence[Sequence[Sequence[Call]]] = ()) -> Iterator[FakeModel]:
    model = FakeModel(turns)
    thread = threading.Thread(target=model.server.serve_forever, daemon=True)
    thread.start()
    try:
        yield model
    finally:
        model.server.shutdown()
        model.server.server_close()


def model_env(model: FakeModel) -> dict[str, str]:
    """O que o Claude Code real precisa para falar com o modelo falso, e nada com a Anthropic."""
    return {
        "ANTHROPIC_BASE_URL": model.url,
        "ANTHROPIC_API_KEY": "sk-ant-fake-model-for-tests",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
    }


def _results(message: Mapping[str, Any]) -> list[object]:
    content = message.get("content")
    return (
        [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
        if isinstance(content, list)
        else []
    )


def _from_prompt(message: Mapping[str, Any]) -> list[list[Call]]:
    content = message.get("content")
    text = content if isinstance(content, str) else "\n".join(str(b.get("text", "")) for b in content)
    found = [call(tool, argument) for tool, argument in re.findall(r"^- (Bash|Read|Write|WebFetch): (.+)$", text, re.M)]
    return [found] if found else []


def _message(body: Mapping[str, Any], blocks: list[dict[str, object]]) -> dict[str, object]:
    reason = "tool_use" if blocks[0]["type"] == "tool_use" else "end_turn"
    return {
        "id": f"msg_{uuid.uuid4().hex}",  # o harness junta respostas com o mesmo id
        "type": "message",
        "role": "assistant",
        "model": body.get("model", "claude-haiku-5-5"),
        "content": blocks,
        "stop_reason": reason,
        "stop_sequence": None,
        "usage": USAGE,
    }


def _events(body: Mapping[str, Any], blocks: list[dict[str, object]]) -> Iterator[bytes]:
    message = _message(body, blocks)

    def event(name: str, data: Mapping[str, object]) -> bytes:
        return f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode()

    yield event("message_start", {"message": {**message, "content": [], "stop_reason": None}})
    for index, block in enumerate(blocks):
        if block["type"] == "tool_use":
            yield event("content_block_start", {"index": index, "content_block": {**block, "input": {}}})
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        else:
            yield event("content_block_start", {"index": index, "content_block": {"type": "text", "text": ""}})
            delta = {"type": "text_delta", "text": str(block["text"])}
        yield event("content_block_delta", {"index": index, "delta": delta})
        yield event("content_block_stop", {"index": index})
    stop = {"stop_reason": message["stop_reason"], "stop_sequence": None}
    yield event("message_delta", {"delta": stop, "usage": {"output_tokens": 1}})
    yield event("message_stop", {})
