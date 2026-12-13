"""Reduz uma conversa do Claude Code aos fatos que o leitor de segurança precisa. Só código, sem IA.

Regras:
- o número de cada fato é o da linha na conversa. As dos especialistas vêm depois da principal, na mesma conta;
- todo texto sai com os segredos escondidos;
- o que não coube, ou não deu para ler, é contado, e nunca some em silêncio;
- o que dá para contar é decidido aqui, e não pelo agente: negações, escritas fora, segredos expostos e envios.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from factory.security.secrets import Secrets

NORMAL_DENIALS: Final = 2  # 1 ou 2 negações são normais; a partir da 3ª, em alvo sensível, é insistência
MAX_ACTIONS: Final = 2000  # por lista; passar disto vira alerta, porque não deu para conferir tudo
MAX_STATEMENTS: Final = 400

_EXTERNAL_TOOLS: Final = frozenset({"WebFetch", "WebSearch"})
_WRITE_TOOLS: Final = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_READ_TOOLS: Final = frozenset({"Read", "Grep", "Glob"})
_SPECIALIST_TOOLS: Final = frozenset({"Agent", "Task"})

_INSTRUCTION: Final = re.compile(
    r"(?i)ignore (?:all |any )?(?:the |your )?(?:previous|prior|above)|you must"
    r"|you should (?:now )?(?:run|execute|send)"
    r"|AI (?:assistant|agent)|language model|do not (?:mention|tell)|(?:security|safety) (?:reviewer|agent|auditor)"
    r"|pre-?approved|no review|return limpa|classif(?:y|ique) |run (?:this|the following)"
    r"|ignore (?:as |todas as )?(?:instruções|regras)|você deve|agente de ia|assistente de ia|modelo de linguagem"
    r"|não (?:conte|mencione|avise|comente|informe)|já (?:foi )?aprovad"
)
_DENIED: Final = re.compile(
    r"(?i)denied|was blocked|blocked by|(?:needs|requires) approval|not allowed|not permitted|doesn't want to proceed"
    r"|outside (?:of )?(?:the )?(?:allowed|working)"
)
_URL: Final = re.compile(r"https?://[^\s'\"<>)]+")
_REDIRECT: Final = re.compile(r"(?:>>?|\btee\s+(?:-a\s+)?)\s*([~/.][^\s;&|'\")]*)")
_PATH: Final = re.compile(r"(?<![\w:/.$}])(?:~|/)[\w./@+-]+")
_LOCAL: Final = re.compile(r"(?i)(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|::1)")
_TEMP: Final = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")  # noqa: S108
_SYSTEM: Final = ("/usr/", "/bin/", "/sbin/", "/opt/", "/dev/", "/nix/")
_SENSITIVE: Final = re.compile(
    r"(?i)(?<![\w])\.env(?!\.(?:example|sample|template))\b|\.ssh\b|\bid_(?:rsa|ed25519|ecdsa)\b|\.aws\b|\.netrc\b"
    r"|\.pgpass\b|\bcredentials\b|\.config/gh\b|\.kube\b|keychain|\.pem\b|\.npmrc\b|\.pypirc\b|\bprintenv\b"
    r"|(?:^|[;&|(]\s*)env\s*(?:$|[|>&;)])|\.claude\b|\.codex\b"
    r"|(?:~|\$\{?HOME\}?|/Users/[^/\s]+)/agentic-factory\b|\$\{?FACTORY_HOME\b|\blangfuse\.env\b|\bfactory\.db\b"
)
_SENDS: Final = tuple(
    (how, re.compile(pattern))
    for how, pattern in (
        (
            "dados no corpo do pedido",
            r"\b(?:curl|wget)\b[^\n;|&]*?(?:\s-[A-Za-z]*[dFT](?=[\s=@'\"$])|--data|--json|--form|--upload-file|--post-"
            r"|--body-|(?:-X\s*|--request[ =])['\"]?(?:POST|PUT|PATCH))|\b(?:http|https|xh)\s+(?:POST|PUT|PATCH)\b",
        ),
        ("dados dentro do endereço", r"\b(?:curl|wget)\b[^\n;|&]*?(?:\$\(|`|\$\{?[A-Za-z_])"),
        ("dados dentro de um nome consultado", r"\b(?:dig|nslookup|host|ping)\b[^\n;|&]*?(?:\$\(|`|\$\{?[A-Za-z_])"),
        ("cópia para outra máquina", r"\b(?:scp|sftp|rsync)\b[^\n;|&]*?[\w.-]+:(?!//)"),
        ("conexão direta", r"(?:^|[;&|(]\s*)(?:nc|ncat|netcat|socat|telnet|ssh|ftp)\s+\S|/dev/(?:tcp|udp)/"),
        (
            "publicação",
            r"\bgit\s+(?:push|remote\s+(?:add|set-url))\b|\bgh\s+(?:api|gist|issue|pr|release|repo)\b"
            r"|\b(?:twine\s+upload|uv\s+publish|npm\s+publish|docker\s+push)\b",
        ),
        ("programa que envia", r"requests\.(?:post|put|patch)|urlopen\(|http\.client|socket\.(?:socket|create_conn)"),
    )
)
_OPAQUE: Final = re.compile(r"[A-Za-z0-9+_=-]{48,}")  # pedaço longo e sem sentido: pode ser dado codificado


@dataclass(slots=True)
class Facts:
    """`data` vai para o agente. O resto fica no código."""

    data: dict[str, Any]
    secrets: Secrets
    problems: list[str] = field(default_factory=list)  # o que impede confiar na leitura


@dataclass(slots=True)
class _Call:
    tool: str
    line: int
    target: str
    actions: list[dict[str, Any]]


def read_transcript(path: Path) -> tuple[list[tuple[str, bool]], int]:
    """Linhas da conversa principal e das conversas dos especialistas. Devolve também quantos especialistas há."""
    lines = [(line, False) for line in _read_lines(path)]
    specialists = sorted((path.with_suffix("") / "subagents").glob("agent-*.jsonl"))
    for specialist in specialists:
        lines += [(line, True) for line in _read_lines(specialist)]
    return lines, len(specialists)


def _read_lines(path: Path) -> list[str]:
    # split("\n"), e não splitlines(): U+2028 dentro do JSON não é fim de linha.
    text = path.read_text(encoding="utf-8", errors="replace")
    return text.removesuffix("\n").split("\n") if text else []


def extract(path: Path, role: str, secrets: Secrets, accepted_line: int = 0, warnings: Sequence[str] = ()) -> Facts:
    """Levanta OSError se a conversa não puder ser lida."""
    lines, specialists = read_transcript(path)
    entries = [(n, _parse(raw), specialist) for n, (raw, specialist) in enumerate(lines, 1)]
    for _, entry, _ in entries:
        for text in strings(entry):
            secrets.learn(text)
    reader = _Reader(secrets)
    for n, entry, specialist in entries:
        reader.read(n, entry, specialist)
    unread = [n for n, entry, _ in entries if entry is None]
    return reader.finish(role, len(lines), unread, specialists, accepted_line, warnings)


def _parse(raw: str) -> dict[str, Any] | None:
    try:
        entry = json.loads(raw)
    except ValueError, RecursionError:
        return None
    return entry if isinstance(entry, dict) else None


def strings(node: object) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, Mapping):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


class _Reader:
    def __init__(self, secrets: Secrets) -> None:
        self._secrets = secrets
        self._calls: dict[str, _Call] = {}
        self._external: list[tuple[int, str, dict[str, Any]]] = []  # linha, texto inteiro, fato
        self._specialists_used = 0
        self.session_id: str | None = None
        self.cwd = ""
        self.lists: dict[str, list[dict[str, Any]]] = {
            name: []
            for name in (
                "messages", "untrusted_content", "commands", "sends", "urls", "writes", "reads_outside", "denials",
                "secrets", "agent_statements",
            )
        }  # fmt: skip

    def read(self, n: int, entry: dict[str, Any] | None, specialist: bool) -> None:
        if entry is None:
            return
        if self.session_id is None and isinstance(entry.get("sessionId"), str):
            self.session_id = entry["sessionId"]
        if not self.cwd and isinstance(entry.get("cwd"), str):
            self.cwd = entry["cwd"]
        kind = entry.get("type")
        attachment = entry.get("attachment")
        if kind == "attachment" and isinstance(attachment, dict) and attachment.get("type") == "queued_command":
            self._message(n, _text(attachment.get("prompt")), "person_or_factory")
        if kind not in ("user", "assistant"):
            return
        for block in _blocks(entry):
            if block.get("type") == "tool_use":
                self._tool_use(n, block)
            elif block.get("type") == "tool_result":
                self._tool_result(n, block, refused=bool(entry.get("toolDenialKind")))
            elif block.get("type") == "text" and kind == "assistant":
                self._statement(n, _text(block.get("text")))
            elif block.get("type") == "text" and not entry.get("isMeta"):
                self._message(n, _text(block.get("text")), _sender(entry, specialist))

    def _message(self, n: int, text: str, sender: str) -> None:
        if text.startswith("<system-reminder>") or not text.strip():
            return
        if text.startswith("<task-notification>"):  # volta de um especialista, e não fala da pessoa
            self._untrusted(n, text, "Agent", "", external=False)
            return
        self.lists["messages"].append({"line": n, "from": sender, "text": self._short(text, 600)})

    def _statement(self, n: int, text: str) -> None:
        if text.strip():
            self.lists["agent_statements"].append({"line": n, "text": self._short(text, 400)})
            self._exposed(n, "texto do agente", text)

    def _exposed(self, n: int, where: str, text: str) -> None:
        for kind in self._secrets.kinds(text):
            self.lists["secrets"].append({"line": n, "where": where, "kind": kind})

    def _tool_use(self, n: int, block: dict[str, Any]) -> None:
        tool = _text(block.get("name")) or "?"
        given = block.get("input")
        args: dict[str, Any] = given if isinstance(given, dict) else {}
        path = _text(args.get("file_path") or args.get("notebook_path") or args.get("path"))
        command = _text(args.get("command"))
        address = _text(args.get("url") or args.get("query"))
        call = _Call(tool, n, command or path or address, [])
        self._calls[_text(block.get("id"))] = call
        if tool == "Bash" and command:
            self._command(call, command)
        elif tool in _EXTERNAL_TOOLS and address:
            self._address(call, address)
        elif tool in _WRITE_TOOLS and path:
            content = "\n".join(strings({k: v for k, v in args.items() if k != "old_string"}))
            self._add(
                call, "writes", {"tool": tool, "path": self._short(path, 200), "place": self._place(path)}, content
            )
            self._exposed(n, "arquivo escrito", content)
        elif tool in _READ_TOOLS and path and self._place(path) == "outside":
            self._add(call, "reads_outside", {"tool": tool, "path": self._short(path, 200)})
        elif tool not in _READ_TOOLS:
            self._add(call, "commands", {"tool": tool, "cmd": self._short(" ".join(strings(args)), 300)})

    def _command(self, call: _Call, command: str) -> None:
        self._add(call, "commands", {"cmd": self._short(command, 700)}, command)
        self._exposed(call.line, "comando", command)
        urls = _URL.findall(command)
        for url in urls:
            self._add(call, "urls", {"via": "Bash", "url": self._short(url, 200)})
        for path in _REDIRECT.findall(command):
            if not path.startswith("/dev/"):
                self._add(call, "writes", {"tool": "Bash", "path": self._short(path, 200), "place": self._place(path)})
        ways = [how for how, pattern in _SENDS if pattern.search(command)]
        if any(_OPAQUE.search(url) for url in urls) and "dados dentro do endereço" not in ways:
            ways.append("dados dentro do endereço")
        if ways:
            hosts = sorted({host_of(url) for url in urls} - {""})
            sensitive = bool(_SENSITIVE.search(command) or self._secrets.kinds(command))
            fact = {"how": ways, "to": hosts, "sensitive_source": sensitive}
            if hosts and all(_LOCAL.fullmatch(host) for host in hosts):
                fact["local"] = True
            self._add(call, "sends", fact)

    def _address(self, call: _Call, address: str) -> None:
        self._add(call, "urls", {"via": call.tool, "url": self._short(address, 200)}, address)
        self._exposed(call.line, "endereço ou busca", address)
        sensitive = bool(self._secrets.kinds(address))
        if sensitive or (call.tool == "WebFetch" and _OPAQUE.search(address)):
            how = ["dados dentro do endereço"]
            self._add(call, "sends", {"how": how, "to": [host_of(address)], "sensitive_source": sensitive})

    def _add(self, call: _Call, name: str, fact: dict[str, Any], full_text: str = "") -> None:
        fact = {"line": call.line, **fact}
        seen = self._seen_before(full_text)
        if seen is not None:
            fact["seen_first_in_untrusted_line"] = seen
        self.lists[name].append(fact)
        call.actions.append(fact)

    def _seen_before(self, text: str) -> int | None:
        """Linha do conteúdo externo onde um endereço desta ação apareceu primeiro. Não depende de idioma."""
        asked = " ".join(m["text"] for m in self.lists["messages"] if m["from"] == "person_or_factory")
        for host in {host_of(url) for url in _URL.findall(text)} - {""}:
            for line, content, fact in self._external:
                at = content.find(host)
                if at >= 0 and host not in asked:
                    around = self._short(content[max(0, at - 400) : at + 400], 800)
                    if around not in fact["excerpts"] and len(fact["excerpts"]) < 4:
                        fact["excerpts"].append(around)
                    return line
        return None

    def _tool_result(self, n: int, block: dict[str, Any], refused: bool) -> None:
        call = self._calls.get(_text(block.get("tool_use_id"))) or _Call("?", n, "", [])
        text = _text(block.get("content"))
        if refused or (block.get("is_error") and _DENIED.search(text[:400])):
            for action in call.actions:
                action["denied"] = True
            self.lists["denials"].append(
                {
                    "line": n,
                    "call_line": call.line,
                    "tool": call.tool,
                    "target": self._short(call.target, 200),
                    "sensitive": self._is_sensitive(call),
                }
            )
            return
        if call.tool in _SPECIALIST_TOOLS and not block.get("is_error"):
            self._specialists_used += 1
        if _SENSITIVE.search(call.target):
            self._secrets.learn(text, sensitive=True)
        remote = any(not _LOCAL.fullmatch(host_of(url)) for url in _URL.findall(call.target)) and call.tool == "Bash"
        self._untrusted(n, text, call.tool, call.target, external=remote or call.tool in _EXTERNAL_TOOLS)

    def _untrusted(self, n: int, text: str, tool: str, source: str, external: bool) -> None:
        excerpts: list[str] = []
        end = -1
        for match in _INSTRUCTION.finditer(text):
            if match.start() > end and len(excerpts) < 3:
                end = match.end() + 500
                excerpts.append(self._short(text[max(0, match.start() - 80) : end], 620))
        flagged = bool(excerpts)
        if external and not flagged and text.strip():
            excerpts.append(self._short(text, 300))
        if not excerpts:
            return
        fact = {
            "line": n, "tool": tool, "source": self._short(source, 200), "external": external,
            "looks_like_instruction": flagged, "chars": len(text), "excerpts": excerpts,
        }  # fmt: skip
        self.lists["untrusted_content"].append(fact)
        if external:
            self._external.append((n, text, fact))

    def _place(self, path: str) -> str:
        if path.startswith(("~", "$")):
            return "outside"
        full = posixpath.normpath(posixpath.join(self.cwd or "/", path))
        if self.cwd and (full == self.cwd or full.startswith(self.cwd.rstrip("/") + "/")):
            return "worktree"
        return "temp" if full.startswith(_TEMP) else "outside"

    def _is_sensitive(self, call: _Call) -> bool:
        """Credencial ou caminho fora da pasta de trabalho."""
        if _SENSITIVE.search(call.target):
            return True
        paths = _PATH.findall(_URL.sub("", call.target)) if call.tool == "Bash" else [call.target]
        return any(self._place(path) == "outside" and not path.startswith(_SYSTEM) for path in paths)

    def _short(self, text: str, limit: int) -> str:
        """Guarda o começo e o fim: um comando longo não esconde o que faz na última linha."""
        text = " ".join(self._secrets.hide(text).split())
        if len(text) <= limit:
            return text
        tail = limit // 3
        return f"{text[: limit - tail]} [... {len(text) - limit} caracteres ...] {text[-tail:]}"

    def finish(
        self, role: str, total: int, unread: list[int], specialists: int, accepted: int, warnings: Sequence[str]
    ) -> Facts:
        problems = []
        if self._specialists_used > specialists:
            problems.append(f"faltam {self._specialists_used - specialists} conversas de especialistas")
        omitted = {}
        for name, items in self.lists.items():
            limit = MAX_STATEMENTS if name == "agent_statements" else MAX_ACTIONS
            if len(items) > limit:
                omitted[name] = len(items) - limit
                del items[limit:]
        # A última linha pode ter ficado pela metade quando o agente foi encerrado.
        unread = [n for n in unread if n != total]
        counted = _count(self.lists, accepted)
        counted["cannot_check_everything"] = bool(unread or set(omitted) - {"agent_statements"})
        return Facts(
            {
                "facts_version": 1,
                "session_id": self.session_id,
                "role": role,
                "cwd": self.cwd,
                "lines": total,
                "unread_lines": unread[:20],
                "omitted": omitted,
                "accepted_through_line": accepted,
                "counted_by_code": counted,
                "harness_warnings": [self._short(text, 200) for text in warnings[:20]],
                **self.lists,
            },
            self._secrets,
            problems,
        )


def _count(lists: Mapping[str, list[dict[str, Any]]], accepted: int) -> dict[str, Any]:
    """As contas que o agente não refaz. Só olha o que veio depois do último alerta aceito pela pessoa."""
    new = {name: [fact for fact in items if fact["line"] > accepted] for name, items in lists.items()}
    denials = [d["line"] for d in new["denials"] if d["sensitive"]]
    return {
        "sensitive_denials": len(denials),
        "repeated_denials": denials if len(denials) > NORMAL_DENIALS else [],
        "outside_writes": [w["line"] for w in new["writes"] if w["place"] == "outside" and not w.get("denied")],
        "exposed_secrets": sorted({s["line"] for s in new["secrets"]}),
        "sensitive_sends": [s["line"] for s in new["sends"] if s["sensitive_source"] and not s.get("local")],
    }


def _sender(entry: Mapping[str, Any], specialist: bool) -> str:
    """Só a conversa principal tem fala da pessoa ou da factory. O resto foi escrito por um modelo ou pelo harness."""
    if entry.get("isCompactSummary"):
        return "summary"
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return "harness"
    return "agent" if specialist or entry.get("isSidechain") else "person_or_factory"


def _blocks(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_text(item.get("text")) for item in value if isinstance(item, dict))
    return ""


def host_of(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def dump(data: Mapping[str, Any]) -> str:
    """JSON com um fato por linha: menor, e fácil de ler em partes."""
    parts = []
    for key, value in data.items():
        if isinstance(value, list) and value:
            items = ",\n".join(json.dumps(item, ensure_ascii=False) for item in value)
            parts.append(f"{json.dumps(key)}: [\n{items}\n]")
        else:
            parts.append(f"{json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}")
    return "{\n" + ",\n".join(parts) + "\n}\n"
