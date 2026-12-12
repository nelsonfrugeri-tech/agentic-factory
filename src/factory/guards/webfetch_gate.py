"""Hook PreToolUse de WebFetch: libera qualquer site público, nega endereço local e registra cada pedido.

Uso: python -I webfetch_gate.py ARQUIVO_DE_LOG
O log fica fora do alcance de escrita do agente. Qualquer erro nega, com saída 2.
Só biblioteca padrão, e compatível com o Python 3.9 do macOS: este arquivo roda sozinho, fora do pacote.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

MAX_URL = 500
DEADLINE_S = 8
# Faixas IPv6 que carregam um endereço IPv4 dentro.
HIDDEN_IPV4 = tuple(
    ipaddress.ip_network(n) for n in ("::/96", "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")
)


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return is_public(str(ip.ipv4_mapped))
        if any(ip in network for network in HIDDEN_IPV4):
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def refusal(url: object, resolve: Any = socket.getaddrinfo) -> str | None:
    """Motivo da recusa, ou None quando pode."""
    if not isinstance(url, str):
        return "endereço inválido"
    if len(url) > MAX_URL:
        return f"endereço com mais de {MAX_URL} caracteres"
    if any(char <= " " or char == "\\" or ord(char) > 126 for char in url):
        return "caractere inválido no endereço"  # cada leitor de URL entende isto de um jeito
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return "só http e https são permitidos"
    if "@" in parts.netloc:
        return "usuário ou senha no endereço"
    if parts.port not in (None, 80, 443):
        return "porta não permitida"
    host = (parts.hostname or "").rstrip(".")
    if ":" not in host:
        if "." not in host:
            return "endereço local"
        if not re.fullmatch(r"[A-Za-z0-9._-]+", host):
            return "nome de site inválido"
        if re.fullmatch(r"\d+|0[xX][0-9a-fA-F]*", host.rsplit(".", 1)[1]):
            ipaddress.IPv4Address(host)  # 0177.0.0.1 muda de sentido entre leitores: só a forma padrão passa
    found = {item[4][0] for item in resolve(host, parts.port or 443, type=socket.SOCK_STREAM)}
    if not found or not all(is_public(address) for address in found):
        return "endereço local ou de rede privada"
    return None


def record(path: str, entry: dict[str, object]) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(descriptor, (json.dumps(entry, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(descriptor)


def decide(stdin: str, log_path: str) -> str | None:
    call = json.loads(stdin)
    url = call["tool_input"]["url"]
    try:
        reason = refusal(url)
    except Exception as error:
        reason = f"não foi possível verificar o endereço ({type(error).__name__})"
    has_credential = "@" in str(url).split("?")[0].split("#")[0]
    shown = "(omitido: pode ter senha)" if reason and has_credential else str(url)[:MAX_URL]
    record(log_path, {"ts": time.time(), "session": call.get("session_id"), "url": shown, "denied": reason})
    return reason


def give_up() -> None:
    os.write(2, "WebFetch negado pela factory: a verificação demorou demais\n".encode())
    os._exit(2)


def main() -> int:
    timer = threading.Timer(DEADLINE_S, give_up)
    timer.daemon = True
    timer.start()
    try:
        reason = decide(sys.stdin.read(), sys.argv[1])
    except Exception as error:
        reason = f"falha do verificador ({type(error).__name__})"
    if reason is None:
        return 0
    sys.stderr.buffer.write(f"WebFetch negado pela factory: {reason}\n".encode())
    return 2


if __name__ == "__main__":
    sys.exit(main())
