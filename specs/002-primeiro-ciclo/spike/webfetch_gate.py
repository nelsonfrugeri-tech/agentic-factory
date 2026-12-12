"""PreToolUse de WebFetch: qualquer site publico, sem lista. Registra antes de liberar; qualquer erro nega (exit 2).
Uso: webfetch_gate.py ARQUIVO_DE_LOG (fora do alcance de escrita do agente)."""
import ipaddress, json, os, re, socket, sys, threading, time
from urllib.parse import urlsplit

MAX_URL, DEADLINE = 500, 8
NAT64, SIXTO4, TEREDO = (ipaddress.ip_network(n) for n in ("64:ff9b::/96", "2002::/16", "2001::/32"))


def public(ip):
    ip = ipaddress.ip_address(ip.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            return public(str(ip.ipv4_mapped))
        if any(ip in n for n in (NAT64, SIXTO4, TEREDO)):     # IPv4 escondido dentro de IPv6
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def check(url, resolve=socket.getaddrinfo):
    """Motivo da recusa, ou None se pode."""
    if not isinstance(url, str) or len(url) > MAX_URL:
        return "url acima de 500 caracteres"
    if any(c <= " " or c == "\\" or ord(c) > 126 for c in url):
        return "caractere invalido na url"                    # parsers divergem nesses casos
    u = urlsplit(url)
    if u.scheme not in ("http", "https"):
        return "esquema nao permitido"
    if "@" in u.netloc:
        return "usuario ou senha na url"
    if u.port not in (None, 80, 443):
        return "porta nao permitida"
    host = (u.hostname or "").rstrip(".")
    if "." not in host and ":" not in host:
        return "endereco local"
    if ":" not in host:
        if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            return "nome de host invalido"
        if re.fullmatch(r"\d+|0[xX][0-9a-fA-F]*", host.rsplit(".", 1)[1]):
            ipaddress.IPv4Address(host)                       # 0177.0.0.1 muda de sentido entre parsers: so forma canonica
    ips = {r[4][0] for r in resolve(host, u.port or 443, type=socket.SOCK_STREAM)}
    if not ips or not all(public(ip) for ip in ips):
        return "endereco local ou de rede privada"
    return None


def record(path, entry):
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (json.dumps(entry) + "\n").encode())
    finally:
        os.close(fd)


def main():
    def late():
        os.write(2, b"verificacao demorou demais\n")
        os._exit(2)
    t = threading.Timer(DEADLINE, late)
    t.daemon = True
    t.start()
    try:
        call = json.load(sys.stdin)
        url = call["tool_input"]["url"]
        try:
            reason = check(url)
        except Exception as e:
            reason = f"nao foi possivel verificar: {type(e).__name__}"
        shown = "(omitida: tem credencial)" if reason == "usuario ou senha na url" else str(url)[:MAX_URL]
        record(sys.argv[1], {"ts": time.time(), "session": call.get("session_id"), "url": shown, "denied": reason})
    except Exception as e:
        reason = f"falha do hook: {type(e).__name__}"
    if reason:
        print("WebFetch negado pela factory: " + reason, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
