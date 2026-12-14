"""Harnesses em que a pessoa conversa, e a edição do arquivo do Codex.

No Codex a edição é textual e mínima: só entra a tabela [mcp_servers.builder-factory] de ~/.codex/config.toml, e o
resto do arquivo não é reescrito.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from factory.contracts import PermanentError
from factory.setup.commands import run

SERVER: Final = "builder-factory"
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


class HarnessProgram(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def executable(self) -> str: ...


class HarnessConfig(HarnessProgram, Protocol):
    """Harness que recebe a factory por uma entrada no arquivo de configuração."""

    def path(self) -> Path: ...

    def entry(self, text: str) -> Mapping[str, object] | None:
        """A entrada `builder-factory` atual. Arquivo ilegível: PermanentError."""
        ...

    def insert(self, text: str, server: Server) -> tuple[str, str]:
        """Devolve o texto novo e o trecho acrescentado."""
        ...

    def remove(self, text: str) -> str:
        """Tira só a entrada `builder-factory`."""
        ...


# --------------------------------------------------------------------------- Claude Code


class ClaudeCode:
    """Recebe a factory por um plugin: veja claude_plugin.py."""

    name = "claude-code"
    label = "Claude Code"
    executable = "claude"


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

    def remove(self, text: str) -> str:
        """Tira as tabelas `builder-factory`. Comentário e linha em branco depois da última chave ficam."""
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

CLAUDE: Final = ClaudeCode()
CODEX: Final = Codex()
HARNESSES: Final[tuple[HarnessProgram, ...]] = (CLAUDE, CODEX)
OFFERED: Final = frozenset({CLAUDE.name})  # os outros ficam para uma entrega futura


@dataclass(frozen=True, slots=True)
class Found:
    config: HarnessProgram
    executable: str
    version: str | None  # None: está no Mac, mas não respondeu


def find_program(config: HarnessProgram) -> Found | None:
    executable = shutil.which(config.executable)
    if executable is None:
        return None
    result = run([executable, "--version"], timeout=15)
    version = re.search(r"\d+\.\d+\.\d+\S*", result.text) if result.ok else None
    return Found(config, executable, version.group() if version else None)
