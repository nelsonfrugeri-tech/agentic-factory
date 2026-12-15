"""Adaptador do Orca, pela CLI. Abre sempre um comando próprio: a abertura padrão do Orca desliga as permissões."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from factory.contracts import (
    LaunchSpec,
    PermanentError,
    TerminalRef,
    TerminalState,
    TransientError,
    UnknownOutcomeError,
)

DEFAULT_EXECUTABLE: Final = Path("/Applications/Orca.app/Contents/Resources/bin/orca")
CALL_SECONDS: Final = 15.0
WORKTREE_SECONDS: Final = 60.0
CONFIRM_SECONDS: Final = 8  # parte dos 15 s de send; o resto serve para conferir pelo estado do agente
STREAM_VIEW: Final = Path(__file__).resolve().with_name("stream_view.py")

# Valores que só existem dentro do terminal. Os hooks do Orca precisam deles para informar o estado.
TERMINAL_VARS: Final = (
    "ORCA_PANE_KEY",
    "ORCA_TAB_ID",
    "ORCA_WORKTREE_ID",
    "ORCA_AGENT_HOOK_PORT",
    "ORCA_AGENT_HOOK_TOKEN",
    "ORCA_AGENT_HOOK_ENV",
    "ORCA_AGENT_HOOK_VERSION",
    "ORCA_AGENT_HOOK_TRANSPORT",
    "ORCA_AGENT_HOOK_ENDPOINT",
    "ORCA_AGENT_LAUNCH_TOKEN",
)
STATES: Final = {
    "working": TerminalState.WORKING,
    "done": TerminalState.IDLE,
    "waiting": TerminalState.IDLE,
    "blocked": TerminalState.IDLE,
}
_GONE: Final = frozenset({"terminal_handle_stale", "terminal_not_found", "terminal_gone", "tab_not_found"})
_SAFE_TITLE: Final = re.compile(r"[\w./@:+-]{1,200}")

Json = Mapping[str, object]


class _OrcaError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _OrcaTimeout(Exception):
    pass


class OrcaCli:
    def __init__(self, executable: Path | None = None) -> None:
        self._executable = executable or DEFAULT_EXECUTABLE

    def available(self) -> bool:
        try:
            status = self._call("status")
        except _OrcaError, _OrcaTimeout:
            return False
        runtime = _map(status.get("runtime"))
        return runtime.get("state") == "ready" and runtime.get("reachable") is True

    def ensure_worktree(self, repo: Path, branch: str, sha: str, name: str) -> Path:
        repo = repo.resolve()
        existing = self._find_worktree(repo, name)
        if existing is not None:
            return self._checked(existing, branch, sha)
        args = ["worktree", "create", "--repo", f"path:{repo}", "--name", name, "--branch", branch]
        args += ["--base-branch", sha, "--setup", "skip", "--no-parent"]
        try:
            created = self._call(*args, timeout=WORKTREE_SECONDS)
        except _OrcaTimeout as error:
            raise UnknownOutcomeError("o Orca não confirmou a criação do worktree") from error
        except _OrcaError as error:
            raise TransientError(f"o Orca não criou o worktree: {error.code}") from error
        return self._checked(_map(created.get("worktree")), branch, sha)

    def find_terminals(self, title_prefix: str) -> Sequence[TerminalRef]:
        try:
            listed = self._call("terminal", "list", "--limit", "1000")
            states = {_text(a, "paneKey"): _text(a, "state") for a in self._agents()}
        except (_OrcaError, _OrcaTimeout) as error:
            raise TransientError("o Orca não listou os terminais") from error
        if listed.get("truncated") is not False:
            raise TransientError("o Orca devolveu uma lista incompleta de terminais")
        found = []
        for item in _maps(listed.get("terminals")):
            title = _text(item, "title")
            if not title.startswith(title_prefix):
                continue
            state = STATES.get(states.get(f"{item.get('tabId')}:{item.get('leafId')}", ""), TerminalState.UNKNOWN)
            if item.get("connected") is not True:
                state = TerminalState.EXITED
            found.append(TerminalRef(_text(item, "handle"), title, state))
        return found

    def open_terminal(self, title: str, spec: LaunchSpec) -> TerminalRef:
        if not _SAFE_TITLE.fullmatch(title):
            raise PermanentError("título de terminal inválido")
        script = spec.config_dir / "launch.sh"
        script.write_text(launch_script(spec), "utf-8")
        script.chmod(0o600)
        if spec.output_path is not None:
            spec.output_path.unlink(missing_ok=True)  # resultado de uma abertura anterior não pode valer para esta
        command = f"exec /bin/sh {shlex.quote(str(script))}"
        try:
            selector = self._selector(spec.cwd)
            args = ["terminal", "create", "--worktree", selector, "--title", title, "--command", command]
            created = self._call(*args)
        except _OrcaTimeout as error:
            raise UnknownOutcomeError("o Orca não confirmou a abertura do terminal") from error
        except _OrcaError as error:
            raise TransientError(f"o Orca não abriu o terminal: {error.code}") from error
        return TerminalRef(_text(_map(created.get("terminal")), "handle"), title, TerminalState.WORKING)

    def send(self, terminal_id: str, text: str) -> None:
        deadline = time.monotonic() + CALL_SECONDS
        try:
            before = self._agent(terminal_id)
        except (_OrcaError, _OrcaTimeout) as error:
            raise TransientError("o terminal não está disponível; nada foi enviado") from error
        if before is None:
            raise TransientError("não há agente pronto neste terminal; nada foi enviado")
        try:
            args = ["--terminal", terminal_id, f"--text={text}", "--enter", "--wait-submit", str(CONFIRM_SECONDS)]
            receipt = self._call("terminal", "send", *args, timeout=deadline - time.monotonic())
        except _OrcaTimeout as error:
            raise UnknownOutcomeError("o Orca não confirmou o envio") from error
        except _OrcaError as error:
            if error.code in _GONE:
                raise TransientError("o terminal fechou; nada foi enviado") from error
            raise UnknownOutcomeError(f"o Orca não confirmou o envio: {error.code}") from error
        stages = _map(_map(receipt.get("send")).get("prompt")).get("stages")
        if isinstance(stages, list) and "turn_started" in stages:
            return
        # Nem toda versão do Orca observa o turno. O hook UserPromptSubmit muda o registro do agente, e isso basta.
        while time.monotonic() < deadline:
            try:
                after = self._agent(terminal_id)
            except _OrcaError, _OrcaTimeout:
                break
            if after is not None and after.get("updatedAt") != before.get("updatedAt"):
                return
            time.sleep(0.3)
        raise UnknownOutcomeError("a mensagem foi entregue, mas o turno não começou")

    def close(self, terminal_id: str) -> None:
        try:
            self._call("terminal", "close", "--terminal", terminal_id, "--tab")
        except _OrcaTimeout as error:
            raise TransientError("o Orca não confirmou o fechamento") from error
        except _OrcaError as error:
            if error.code not in _GONE:
                raise TransientError(f"o Orca não fechou o terminal: {error.code}") from error

    def show_page(self, title: str, path: Path) -> None:
        """O título exibido é o da própria página: a CLI não aceita outro."""
        page = path.resolve()
        try:
            self._call("tab", "create", "--url", page.as_uri(), "--worktree", self._selector(page.parent))
        except (_OrcaError, _OrcaTimeout) as error:
            raise TransientError("o Orca não abriu a página") from error

    # ------------------------------------------------------------------ interno

    def _call(self, *args: str, timeout: float | None = None) -> Json:
        # Um executor aberto de dentro do Orca não pode ser desviado para um servidor remoto.
        env = {k: v for k, v in os.environ.items() if k not in ("ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE")}
        try:
            done = subprocess.run(
                [str(self._executable), *args, "--json"],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=CALL_SECONDS if timeout is None else max(0.1, timeout),
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise _OrcaTimeout from error
        except OSError as error:
            raise _OrcaError("orca_not_found") from error
        try:
            reply = _map(json.loads(done.stdout))
        except ValueError as error:
            raise _OrcaError("unreadable_reply") from error
        if reply.get("ok") is not True:
            failure = _map(reply.get("error"))
            code = _text(failure, "code")
            # O Orca manda alguns motivos só no texto, com o código genérico: "tab_not_found" é um deles.
            raise _OrcaError((_text(failure, "message") if code == "runtime_error" else code) or "unknown")
        return _map(reply.get("result"))

    def _selector(self, folder: Path) -> str:
        """Worktree do Orca em que o terminal aparece. O Orca recusa pasta que ele não conhece.

        Quem não usa worktree aparece em uma só pasta registrada, a `runs/` da factory. Registrar de novo é inócuo.
        """
        if (folder / ".git").is_file():
            return f"path:{folder}"
        host = next((parent for parent in folder.parents if parent.name == "runs"), folder)
        self._call("repo", "add", "--path", str(host), "--kind", "folder")
        return f"path:{host}"

    def _find_worktree(self, repo: Path, name: str) -> Json | None:
        try:
            self._call("repo", "add", "--path", str(repo))  # inócuo quando já está registrado
            listed = self._call("worktree", "list", "--repo", f"path:{repo}", "--limit", "1000")
        except (_OrcaError, _OrcaTimeout) as error:
            raise TransientError("o Orca não listou os worktrees") from error
        if listed.get("truncated") is not False:
            raise TransientError("o Orca devolveu uma lista incompleta de worktrees")
        for item in _maps(listed.get("worktrees")):
            if item.get("isMainWorktree") is not True and item.get("displayName") == name:
                return item
        return None

    def _checked(self, worktree: Json, branch: str, sha: str) -> Path:
        path = Path(_text(worktree, "path"))
        if _git(path, "rev-parse", "HEAD") != sha:
            raise PermanentError("o worktree já existe em outro commit; nada foi reescrito")
        if _git(path, "symbolic-ref", "--short", "HEAD") != branch:
            raise PermanentError("o worktree está em outra branch; o nome pedido já estava em uso")
        return path

    def _agents(self) -> list[Json]:
        return _maps(self._call("agent", "list").get("agents"))

    def _agent(self, terminal_id: str) -> Json | None:
        shown = _map(self._call("terminal", "show", "--terminal", terminal_id).get("terminal"))
        pane = f"{shown.get('tabId')}:{shown.get('leafId')}"
        return next((agent for agent in self._agents() if agent.get("paneKey") == pane), None)


def launch_script(spec: LaunchSpec) -> str:
    """Comando do terminal. Vai em arquivo porque um terminal corta linha digitada com mais de 1.024 caracteres."""
    passed = " ".join(f'{name}="${{{name}-}}"' for name in TERMINAL_VARS)
    fixed = shlex.join(f"{key}={value}" for key, value in sorted(spec.env.items()))
    command = f"/usr/bin/env -i {passed} {fixed} {shlex.join(spec.argv)}"
    lines = [f"cd {shlex.quote(str(spec.cwd))} || exit 1"]
    if spec.output_path is None:
        lines.append(f"exec {command}")
    else:
        view = shlex.join([sys.executable, "-I", str(STREAM_VIEW), str(spec.output_path)])
        lines.append(f"{command} </dev/null | {view}")
    return "\n".join(lines) + "\n"


def _git(path: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(path), *args], capture_output=True, text=True, timeout=CALL_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TransientError("o git não respondeu") from error
    return done.stdout.strip() if done.returncode == 0 else ""


def _map(value: object) -> Json:
    return value if isinstance(value, dict) else {}


def _maps(value: object) -> list[Json]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: Json, key: str) -> str:
    found = value.get(key)
    return found if isinstance(found, str) else ""
