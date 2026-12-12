"""Lê JSON de serviços públicos, com tempo por chamada, repetição e prazo total.

Não há disjuntor: a primeira fonte que se esgota encerra a verificação inteira como "não verificável".
"""

from __future__ import annotations

import http.client
import json
import random
import socket
import urllib.error
import urllib.request
from typing import IO, Any, Final

from factory.contracts import Clock

TIMEOUT_S: Final = 10.0
ATTEMPTS: Final = 3
MAX_BYTES: Final = 50_000_000


class Unverifiable(Exception):
    """Não houve resposta confiável. Nunca conta como aprovação."""


class NotFound(Exception):
    """A fonte respondeu que o item não existe."""


class JsonFetcher:
    def __init__(self, clock: Clock, budget_s: int) -> None:
        self._clock = clock
        self._deadline_ms = clock.monotonic_ms() + budget_s * 1000
        self._opener = urllib.request.build_opener(_NoRedirect, _IPv4FirstHandler)

    def get(self, url: str, accept: str = "application/json") -> Any:
        return self._load(url, None, accept)

    def post(self, url: str, body: object) -> Any:
        """Só para consulta: repetir não muda nada no servidor."""
        return self._load(url, json.dumps(body).encode(), "application/json")

    def _load(self, url: str, body: bytes | None, accept: str) -> Any:
        headers = {"Accept": accept, "Content-Type": "application/json", "User-Agent": "agentic-factory-lock-check"}
        request = urllib.request.Request(url, data=body, headers=headers)  # noqa: S310 - endereço fixo, montado aqui
        place = url.split("?")[0]
        reason = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                self._clock.sleep(random.uniform(0.1, 0.5 * 2**attempt))  # noqa: S311 - só espalha as repetições
            try:
                with self._opener.open(request, timeout=min(TIMEOUT_S, self._remaining_s())) as response:
                    return json.loads(self._read(response))
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    raise NotFound(place) from error
                if error.code < 500 and error.code != 429:
                    raise Unverifiable(f"{place} respondeu {error.code}") from error
                reason = f"respondeu {error.code}"
            except (OSError, http.client.HTTPException, ValueError) as error:
                reason = f"não respondeu direito ({type(error).__name__})"
        raise Unverifiable(f"{place} {reason}")

    def _read(self, response: IO[bytes]) -> bytes:
        content = b""
        while chunk := response.read(1 << 20):
            content += chunk
            self._remaining_s()
            if len(content) > MAX_BYTES:
                raise Unverifiable("resposta grande demais")
        return content

    def _remaining_s(self) -> float:
        remaining = (self._deadline_ms - self._clock.monotonic_ms()) / 1000
        if remaining <= 0:
            raise Unverifiable("o prazo total da verificação acabou")
        return remaining


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object) -> None:
        return None


class _IPv4FirstConnection(http.client.HTTPSConnection):
    """Tenta IPv4 antes: com IPv6 sem rota, cada chamada perderia o tempo máximo em cada endereço."""

    def connect(self) -> None:
        self._create_connection = _connect_ipv4_first
        super().connect()


class _IPv4FirstHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_IPv4FirstConnection, req)


def _connect_ipv4_first(
    address: tuple[str, int], timeout: float, source_address: tuple[str, int] | None = None
) -> socket.socket:
    found = socket.getaddrinfo(address[0], address[1], type=socket.SOCK_STREAM)
    error: OSError = OSError("endereço não encontrado")
    for *_, target in sorted(found, key=lambda item: item[0] != socket.AF_INET):
        try:
            return socket.create_connection((str(target[0]), int(target[1])), timeout, source_address)
        except OSError as failure:
            error = failure
    raise error
