"""Descobre se algum hook do Claude Code responderia um form no lugar da pessoa.

O Claude Code aceita hooks `Elicitation` e `ElicitationResult`, que podem responder sem mostrar o form. O Orca
instala um que só observa. Por isso cada hook é executado com um pedido de mentira: só saída vazia ou `{}` conta como
observador.
O Codex não tem esses dois eventos na documentação lida em 2026-12-12.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

SERVER_NAME: Final = "builder-factory"
# O servidor vem de um plugin, e o Claude Code o chama de plugin:<plugin>:<servidor>. A documentação não diz qual dos
# dois nomes um hook de Elicitation recebe, então os dois contam, no matcher e no pedido de mentira.
PLUGIN_SERVER_NAME: Final = "plugin:agentic-factory:builder-factory"
SERVER_NAMES: Final = (PLUGIN_SERVER_NAME, SERVER_NAME)
TIMEOUT_S: Final = 5.0
EVENTS: Final = ("Elicitation", "ElicitationResult")
_PLAIN_MATCHER: Final = re.compile(r"[\w\-\s,|]*", re.ASCII)


@dataclass(frozen=True, slots=True)
class FormRequest:
    """O mesmo texto e os mesmos campos do form real, para um hook que só age em certos forms também aparecer."""

    message: str
    schema: Mapping[str, Any]
    safe_answer: Mapping[str, Any]  # resposta que não aprova nada


@dataclass(frozen=True, slots=True)
class _Hook:
    source: Path
    event: str
    handler: Mapping[str, Any]
    plugin_root: Path | None = None


class _UnreadableSettingsError(Exception):
    """Sem ler a configuração, não dá para garantir que nenhum hook responde."""


@dataclass(frozen=True, slots=True)
class HookSettings:
    """Onde o Claude Code procura hooks que valem para esta conversa."""

    user_dir: Path
    project_dir: Path
    managed_dir: Path = field(default=Path("/Library/Application Support/ClaudeCode"))

    @classmethod
    def current(cls) -> HookSettings:
        user = os.environ.get("CLAUDE_CONFIG_DIR")
        project = os.environ.get("CLAUDE_PROJECT_DIR")
        return cls(Path(user) if user else Path.home() / ".claude", Path(project) if project else Path.cwd())

    def deciding_hook(self, request: FormRequest) -> str | None:
        """O arquivo do primeiro hook que pode decidir. None: todos só observam."""
        try:
            hooks = list(self._hooks())
        except _UnreadableSettingsError as error:
            return str(error)
        probes = [(hook, probe) for hook in hooks for probe in _probes(hook.event, request, self.project_dir)]
        if not probes:
            return None
        with ThreadPoolExecutor(len(probes)) as pool:
            quiet = list(pool.map(lambda item: self._only_observes(*item), probes))
        return next((str(hook.source) for (hook, _), fine in zip(probes, quiet, strict=True) if not fine), None)

    def _hooks(self) -> Iterator[_Hook]:
        files = [
            self.user_dir / "settings.json",
            self.project_dir / ".claude" / "settings.json",
            self.project_dir / ".claude" / "settings.local.json",
            self.managed_dir / "managed-settings.json",
            *sorted((self.managed_dir / "managed-settings.d").glob("*.json")),
        ]
        enabled: set[str] = set()
        for path in files:
            settings = _read(path)
            enabled |= {name for name, on in _mapping(settings.get("enabledPlugins"), path).items() if on}
            yield from _declared(path, settings.get("hooks"), None)
        yield from self._plugin_hooks(enabled)

    def _plugin_hooks(self, enabled: set[str]) -> Iterator[_Hook]:
        index = self.user_dir / "plugins" / "installed_plugins.json"
        for name, installs in _mapping(_read(index).get("plugins"), index).items():
            if name not in enabled:
                continue
            for install in _sequence(installs, index):
                root = Path(str(_mapping(install, index).get("installPath", "")))
                manifest = root / ".claude-plugin" / "plugin.json"
                declared = _read(manifest).get("hooks", [])
                for item in declared if isinstance(declared, list) else [declared]:
                    if isinstance(item, str):
                        yield from _declared(root / item, _read(root / item).get("hooks"), root)
                    else:
                        yield from _declared(manifest, _mapping(item, manifest).get("hooks", item), root)
                standard = root / "hooks" / "hooks.json"
                yield from _declared(standard, _read(standard).get("hooks"), root)

    def _only_observes(self, hook: _Hook, probe: Mapping[str, Any]) -> bool:
        command = hook.handler.get("command")
        if hook.handler.get("type") != "command" or not isinstance(command, str):
            return False  # hook http, mcp_tool, prompt ou agent: não há como testar aqui
        folders = {"CLAUDE_PROJECT_DIR": str(self.project_dir)}
        if hook.plugin_root is not None:
            folders["CLAUDE_PLUGIN_ROOT"] = str(hook.plugin_root)
            folders["CLAUDE_PLUGIN_DATA"] = str(self.user_dir / "plugins" / "data")
        args = hook.handler.get("args")
        words = [command, *map(str, args)] if isinstance(args, list) else ["/bin/sh", "-c", command]
        for name, value in folders.items():
            words = [word.replace(f"${{{name}}}", value) for word in words]
        try:
            process = subprocess.Popen(
                words,
                cwd=self.project_dir,
                env={**os.environ, **folders},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError, ValueError:
            return False
        try:
            output, _ = process.communicate(json.dumps(probe).encode(), timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            return False
        return process.returncode == 0 and output.strip() in (b"", b"{}")


def _declared(source: Path, hooks: object, plugin_root: Path | None) -> Iterator[_Hook]:
    by_event = _mapping(hooks, source)
    for event in EVENTS:
        for group in _sequence(by_event.get(event), source):
            rules = _mapping(group, source)
            if _matches(rules.get("matcher")):
                for handler in _sequence(rules.get("hooks"), source):
                    yield _Hook(source, event, _mapping(handler, source), plugin_root)


def _matches(matcher: object) -> bool:
    """Na dúvida, conta como hook que vale para a factory."""
    if not isinstance(matcher, str) or matcher in ("", "*"):
        return True
    if _PLAIN_MATCHER.fullmatch(matcher):
        return not set(SERVER_NAMES).isdisjoint(name.strip() for name in re.split(r"[|,]", matcher))
    try:
        return any(re.search(matcher, name) for name in SERVER_NAMES)
    except re.error:
        return True


def _probes(event: str, request: FormRequest, project_dir: Path) -> Iterator[Mapping[str, Any]]:
    for server in SERVER_NAMES:
        common = {
            "session_id": "factory-form-check",
            "transcript_path": os.devnull,
            "cwd": str(project_dir),
            "hook_event_name": event,
            "mcp_server_name": server,
            "mode": "form",
        }
        if event == "Elicitation":
            yield {**common, "message": request.message, "requested_schema": request.schema}
            continue
        yield {**common, "action": "accept", "content": request.safe_answer}
        yield {**common, "action": "decline"}  # um hook pode trocar a recusa por aceite
        yield {**common, "action": "cancel"}


def _read(path: Path) -> Mapping[str, Any]:
    try:
        return _mapping(json.loads(path.read_text(encoding="utf-8")), path)
    except FileNotFoundError, NotADirectoryError:
        return {}
    except (OSError, ValueError) as error:
        raise _UnreadableSettingsError(str(path)) from error


def _mapping(value: object, path: Path) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise _UnreadableSettingsError(str(path))
    return value


def _sequence(value: object, path: Path) -> Sequence[Any]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise _UnreadableSettingsError(str(path))
    return value
