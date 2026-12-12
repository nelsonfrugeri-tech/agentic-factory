"""Registro do servidor `factory` no arquivo documentado de cada harness.

A edição é textual e mínima: só entra o trecho da factory, e o resto do arquivo não é reescrito.
Claude Code: ~/.claude.json, chave mcpServers. Codex: ~/.codex/config.toml, tabela [mcp_servers.factory].
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from factory.contracts import PermanentError
from factory.setup.commands import run

SERVER = "factory"
CODEX_NOTE = "# Servidor da agentic-factory. Para remover: factory uninstall"


@dataclass(frozen=True, slots=True)
class Server:
    command: str
    args: tuple[str, ...] = ("mcp",)
    env: Mapping[str, str] = field(default_factory=dict)

    def matches(self, entry: Mapping[str, object]) -> bool:
        """Campos que a pessoa acrescentou não contam como diferença."""
        env = entry.get("env")
        return (
            entry.get("command") == self.command
            and entry.get("args") == list(self.args)
            and (env.get("FACTORY_HOME") if isinstance(env, dict) else None) == self.env.get("FACTORY_HOME")
        )


class HarnessConfig(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def executable(self) -> str: ...

    def path(self) -> Path: ...

    def entry(self, text: str) -> Mapping[str, object] | None:
        """A entrada `factory` atual. Arquivo ilegível: PermanentError."""
        ...

    def insert(self, text: str, server: Server) -> tuple[str, str]:
        """Devolve o texto novo e o trecho acrescentado."""
        ...

    def remove(self, text: str, drop_empty: bool) -> str:
        """Tira só a entrada `factory`. drop_empty: a tabela de servidores também era nossa."""
        ...


# --------------------------------------------------------------------------- Claude Code


@dataclass(frozen=True, slots=True)
class _Member:
    key: str
    start: int
    value: int
    end: int


def _members(text: str, start: int) -> tuple[list[_Member], int]:
    """Posição de cada chave do objeto JSON que começa em start, e a da chave de fechamento."""
    decoder = json.JSONDecoder()
    found: list[_Member] = []
    at = _skip(text, start + 1)
    while text[at] != "}":
        key, colon = decoder.raw_decode(text, at)
        value = _skip(text, _skip(text, colon) + 1)
        _, end = decoder.raw_decode(text, value)
        found.append(_Member(key, at, value, end))
        at = _skip(text, end)
        if text[at] == ",":
            at = _skip(text, at + 1)
    return found, at


def _skip(text: str, at: int) -> int:
    while text[at] in " \t\r\n":
        at += 1
    return at


def _add_member(text: str, start: int, member: str) -> tuple[str, str]:
    members, close = _members(text, start)
    if not members:
        return text[: start + 1] + member + text[close:], member
    separator = text[start + 1 : members[0].start]  # mesma quebra e mesmo recuo do primeiro item
    added = f",{separator}{member}"
    at = members[-1].end
    return text[:at] + added + text[at:], added


def _cut_member(text: str, start: int, key: str) -> str:
    members, close = _members(text, start)
    index = next(i for i, member in enumerate(members) if member.key == key)
    if len(members) == 1:
        return text[: start + 1] + text[close:]
    if index:
        return text[: members[index - 1].end] + text[members[index].end :]
    return text[: members[0].start] + text[members[1].start :]


class ClaudeCode:
    name = "claude-code"
    label = "Claude Code"
    executable = "claude"

    def path(self) -> Path:
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"

    def entry(self, text: str) -> Mapping[str, object] | None:
        entry = self._servers(self._load(text)).get(SERVER)
        return entry if isinstance(entry, dict) or entry is None else {}

    def insert(self, text: str, server: Server) -> tuple[str, str]:
        value = {"type": "stdio", "command": server.command, "args": list(server.args), "env": dict(server.env)}
        member = f'"{SERVER}": {json.dumps(value, ensure_ascii=False)}'
        data = self._load(text)
        source = text if text.strip() else "{}\n"
        start = _skip(source, 0)
        if "mcpServers" in data:
            new, added = _add_member(source, self._table(source), member)
        else:
            new, added = _add_member(source, start, f'"mcpServers": {{{member}}}')
        self._same(new, {**data, "mcpServers": {**self._servers(data), SERVER: value}})
        return new, added

    def remove(self, text: str, drop_empty: bool) -> str:
        data = self._load(text)
        servers = {key: value for key, value in self._servers(data).items() if key != SERVER}
        new = _cut_member(text, self._table(text), SERVER)
        expected = {**data, "mcpServers": servers}
        if drop_empty and not servers:
            new = _cut_member(new, _skip(new, 0), "mcpServers")
            del expected["mcpServers"]
        self._same(new, expected)
        return new

    def _load(self, text: str) -> dict[str, object]:
        if not text.strip():
            return {}
        try:
            data = json.loads(text, object_pairs_hook=_unique)
        except ValueError as error:
            raise PermanentError(f"{self.path()} não é um JSON que eu consiga ler. Não mexi nele.") from error
        if not isinstance(data, dict):
            raise PermanentError(f"{self.path()} não tem o formato esperado. Não mexi nele.")
        return data

    def _servers(self, data: Mapping[str, object]) -> dict[str, object]:
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            raise PermanentError(f"mcpServers em {self.path()} não tem o formato esperado. Não mexi nele.")
        return servers

    def _table(self, text: str) -> int:
        members, _ = _members(text, _skip(text, 0))
        return next(member.value for member in members if member.key == "mcpServers")

    def _same(self, text: str, expected: Mapping[str, object]) -> None:
        if self._load(text) != expected:
            raise PermanentError(f"Não consegui mudar {self.path()} sem afetar o resto. Não mexi nele.")


def _unique(pairs: Sequence[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("chave repetida")
    return data


# --------------------------------------------------------------------------- Codex


class Codex:
    name = "codex"
    label = "Codex"
    executable = "codex"

    def path(self) -> Path:
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"

    def entry(self, text: str) -> Mapping[str, object] | None:
        entry = self._servers(self._load(text)).get(SERVER)
        return entry if isinstance(entry, dict) or entry is None else {}

    def insert(self, text: str, server: Server) -> tuple[str, str]:
        line = "\r\n" if "\r\n" in text else "\n"
        rows = [
            CODEX_NOTE,
            f"[mcp_servers.{SERVER}]",
            f"command = {_toml(server.command)}",
            f"args = [{', '.join(map(_toml, server.args))}]",
        ]
        if server.env:
            rows.append(f"env = {{ {', '.join(f'{key} = {_toml(value)}' for key, value in server.env.items())} }}")
        gap = "" if not text else line if text.endswith("\n") else line * 2
        added = gap + line.join(rows) + line
        value: dict[str, object] = {"command": server.command, "args": list(server.args)}
        if server.env:
            value["env"] = dict(server.env)
        data = self._load(text)
        self._same(text + added, {**data, "mcp_servers": {**self._servers(data), SERVER: value}})
        return text + added, added

    def remove(self, text: str, drop_empty: bool) -> str:
        """Tira as tabelas `factory`. Comentário e linha em branco depois da última chave ficam."""
        data = self._load(text)
        kept: list[str] = []
        pending: list[str] = []  # linhas sem chave dentro da nossa tabela
        ours = False
        for row in text.splitlines(keepends=True):
            if re.match(r"\s*\[", row) and re.match(r"\s*\[+[^\]]*\]+\s*(#.*)?$", row):
                was_ours = ours
                ours = re.match(rf"\s*\[\[?\s*mcp_servers\s*\.\s*[\"']?{SERVER}[\"']?\s*[.\]]", row) is not None
                kept += [line for line in pending if line.strip() or not (was_ours and ours)]
                pending = []
                if ours:
                    continue
            if not ours:
                kept.append(row)
            elif row.strip() and not row.lstrip().startswith("#"):
                pending = []
            else:
                pending.append(row)
        note = re.escape(CODEX_NOTE)
        new = re.sub(rf"(?<=\n)\r?\n{note}\r?\n|{note}\r?\n", "", "".join(kept + pending))
        servers = {key: value for key, value in self._servers(data).items() if key != SERVER}
        expected = {**data, "mcp_servers": servers}
        if not servers:  # TOML não guarda a tabela pai quando ela só existia pela nossa entrada
            del expected["mcp_servers"]
            actual = self._load(new)
            if actual.get("mcp_servers") == {}:
                expected["mcp_servers"] = {}
        self._same(new, expected)
        return new

    def _load(self, text: str) -> dict[str, object]:
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError as error:
            raise PermanentError(f"Não consegui mudar {self.path()} com segurança. Não mexi nele.") from error

    def _servers(self, data: Mapping[str, object]) -> dict[str, object]:
        servers = data.get("mcp_servers", {})
        if not isinstance(servers, dict):
            raise PermanentError(f"mcp_servers em {self.path()} não tem o formato esperado. Não mexi nele.")
        return servers

    def _same(self, text: str, expected: Mapping[str, object]) -> None:
        if self._load(text) != expected:
            raise PermanentError(f"Não consegui mudar {self.path()} sem afetar o resto. Não mexi nele.")


def _toml(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # texto básico do TOML aceita os mesmos escapes


# --------------------------------------------------------------------------- descoberta

HARNESSES: tuple[HarnessConfig, ...] = (ClaudeCode(), Codex())


@dataclass(frozen=True, slots=True)
class Found:
    config: HarnessConfig
    executable: str
    version: str | None  # None: está no Mac, mas não respondeu


def find_harnesses() -> tuple[Found, ...]:
    found = []
    for config in HARNESSES:
        executable = shutil.which(config.executable)
        if executable is None:
            continue
        result = run([executable, "--version"], timeout=15)
        version = re.search(r"\d+\.\d+\.\d+\S*", result.text) if result.ok else None
        found.append(Found(config, executable, version.group() if version else None))
    return tuple(found)
