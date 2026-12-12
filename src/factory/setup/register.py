"""Decide e aplica a mudança no arquivo de um harness, com cópia antes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from factory.contracts import PermanentError
from factory.setup.files import check_personal, private_dir, read, replace_personal, sha256, write
from factory.setup.harnesses import SERVER, HarnessConfig, Server
from factory.setup.state import Registration, State, save_state


@dataclass(frozen=True, slots=True)
class Change:
    """before é o arquivo agora; clean é ele sem a factory; after é como fica. None: sem arquivo."""

    config: HarnessConfig
    path: Path
    before: bytes | None
    clean: bytes | None
    after: bytes
    added: str
    updates: bool


def plan_change(home: Path, config: HarnessConfig, server: Server, state: State | None) -> Change | None:
    """None: já está como deve. Não grava nada."""
    path = config.path()
    check_personal(path)
    before = read(path)
    text = _text(path, before)
    entry = config.entry(text)
    if entry is not None and server.matches(entry):
        return None
    clean = before
    if entry is not None:
        owned = _owned(config, path, state)
        if owned is None or entry.get("command") != owned.command:
            raise PermanentError(
                f"{config.label} já tem um servidor `{SERVER}` que não fui eu que pus, em {path}. "
                "Mude o nome dele e rode de novo."
            )
        clean = without_server(home, config, before or b"", owned)
    after, added = config.insert(_text(path, clean), server)
    return Change(config, path, before, clean, after.encode(), added, entry is not None)


def apply_change(home: Path, change: Change, server: Server, state: State) -> None:
    """Cópia e registro vêm antes da troca: uma parada no meio sempre pode ser refeita ou desfeita."""
    backup = None
    if change.clean is not None:
        private_dir(home / "backups")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        backup = f"backups/{stamp}-{change.config.name}"
        write(home / backup, change.clean)
    previous = state.harnesses.get(change.config.name)
    made_dir = not change.path.parent.exists() or (previous is not None and previous.made_dir)
    state.harnesses[change.config.name] = Registration(
        path=str(change.path),
        command=server.command,
        before_sha256=None if change.clean is None else sha256(change.clean),
        after_sha256=sha256(change.after),
        backup=backup,
        made_dir=made_dir,
    )
    save_state(home, state)
    if not change.path.parent.exists():
        change.path.parent.mkdir(mode=0o700)
    replace_personal(change.path, change.before, change.after)


def remove_server(home: Path, config: HarnessConfig, registration: Registration) -> tuple[str, bool]:
    """Tira a entrada. Devolve o que aconteceu e se o arquivo voltou ao original. O que a pessoa mudou depois fica."""
    path = Path(registration.path)
    before = read(path)
    entry = None if before is None else config.entry(_text(path, before))
    if before is None or entry is None:
        return f"{config.label}: a entrada já tinha saído de {path}.", False
    if entry.get("command") != registration.command:
        return f"{config.label}: a entrada `{SERVER}` foi editada por você em {path}. Deixei como está.", False
    after = without_server(home, config, before, registration)
    replace_personal(path, before, after)
    if registration.made_dir and not any(path.parent.iterdir()):
        path.parent.rmdir()
    if sha256(before) == registration.after_sha256:
        return f"{config.label}: {path} voltou a ser idêntico ao que era.", True
    return f"{config.label}: tirei só a entrada `{SERVER}` de {path}. As suas mudanças ficaram.", False


def without_server(home: Path, config: HarnessConfig, raw: bytes, registration: Registration) -> bytes | None:
    """Intocado desde a instalação: devolve a cópia, byte a byte. Senão, tira só o trecho da factory."""
    original = None if registration.backup is None else read(home / registration.backup)
    intact = original is not None and sha256(original) == registration.before_sha256
    if sha256(raw) == registration.after_sha256 and (intact or registration.before_sha256 is None):
        return original
    path = Path(registration.path)
    ours = registration.before_sha256 is None or (intact and "mcpServers" not in _text(path, original))
    rest = config.remove(_text(path, raw), drop_empty=ours)
    if registration.before_sha256 is None and rest.strip() in ("", "{}"):
        return None
    return rest.encode()


def _owned(config: HarnessConfig, path: Path, state: State | None) -> Registration | None:
    registration = state.harnesses.get(config.name) if state else None
    return registration if registration and registration.path == str(path) else None


def _text(path: Path, raw: bytes | None) -> str:
    try:
        return (raw or b"").decode()
    except UnicodeDecodeError as error:
        raise PermanentError(f"{path} não está em UTF-8. Não mexi nele.") from error
