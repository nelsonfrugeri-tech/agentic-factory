"""Mac de mentira: HOME temporário e programas falsos. Nada aqui toca a configuração real."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from factory.setup import checks, installer, langfuse, tools

REPOSITORY = Path(__file__).parents[2]
FACTORY_PROGRAM = b"#!/bin/sh\necho gitleaks\n"

# Anota cada chamada, na ordem.
LOG = 'printf "%s %s\\n" "$(basename "$0")" "$*" >> "$CALLS"\n'
FAKES = {
    "claude": f'exec "{sys.executable}" "{Path(__file__).with_name("fake_claude.py")}" "$@"',
    "codex": 'echo "codex-cli 0.175.0"',
    "factory": "exit 0",
    "orca": "exit 0",
    "docker": "exit 1",
    "gh": "echo \"  - Token: gho_SEGREDO\"; echo \"  - Token scopes: 'gist', 'repo', 'workflow'\"",
    "uv": """
mkdir -p "$UV_TOOL_DIR/specify-cli/bin" "$UV_TOOL_BIN_DIR"
printf '#!/bin/sh\\nexit 0\\n' > "$UV_TOOL_DIR/specify-cli/bin/python"
cp "$FAKE_SPECIFY" "$UV_TOOL_BIN_DIR/specify"
chmod 755 "$UV_TOOL_DIR/specify-cli/bin/python" "$UV_TOOL_BIN_DIR/specify"
""",
}
SPECIFY = f"""#!{sys.executable}
import datetime, json, pathlib, shutil, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("specify 1.4.9"); sys.exit()
def put(path, text, mode=0o644):
    file = pathlib.Path(path); file.parent.mkdir(parents=True, exist_ok=True); file.write_text(text); file.chmod(mode)
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
if args[0] == "init":
    put(".specify/integration.json", json.dumps({{"installed_at": now}}))
    put(".specify/scripts/bash/common.sh", "#!/usr/bin/env bash\\n", 0o755)
    put(".claude/skills/speckit-plan/SKILL.md", "plan\\n")
else:
    source = pathlib.Path(args[-1])
    shutil.copytree(source, ".specify/presets/factory-cycle", dirs_exist_ok=True)
"""


@dataclass
class Mac:
    home: Path
    factory: Path
    bin: Path
    assets: Path
    calls_file: Path

    @property
    def settings(self) -> Path:
        return self.home / ".claude" / "settings.json"

    @property
    def plugin(self) -> Path:
        return self.factory / "claude-plugin"

    @property
    def codex(self) -> Path:
        return self.home / ".codex" / "config.toml"

    @property
    def calls(self) -> list[str]:
        return self.calls_file.read_text().splitlines() if self.calls_file.exists() else []

    def fake(self, name: str, body: str) -> None:
        program = self.bin / name
        program.write_text(f"#!/bin/sh\n{LOG}{body}\n")
        program.chmod(0o755)

    def install(self, *argv: str) -> int:
        return installer.install(self.factory, self.assets, argv or ("--yes",))

    def uninstall(self, *argv: str) -> int:
        return installer.uninstall(self.factory, self.assets, argv or ("--yes",))

    def snapshot(self) -> dict[str, tuple[str, object]]:
        """Tudo o que existe em HOME: tipo, conteúdo, destino do link e permissão.

        Os índices em ~/.claude/plugins são do Claude Code e ficam fora.
        """
        found: dict[str, tuple[str, object]] = {}
        for path in sorted(self.home.rglob("*")):
            name = str(path.relative_to(self.home))
            if name.startswith(".claude/plugins"):
                continue
            if path.is_symlink():
                found[name] = ("link", os.readlink(path))
            elif path.is_dir():
                found[name] = ("dir", path.stat().st_mode)
            else:
                found[name] = ("file", (path.read_bytes(), path.stat().st_mode))
        return found


def archive(program: bytes = FACTORY_PROGRAM) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("gitleaks")
        info.size = len(program)
        tar.addfile(info, io.BytesIO(program))
    return buffer.getvalue()


@pytest.fixture
def mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mac:
    home, programs, assets = tmp_path / "home", tmp_path / "bin", tmp_path / "assets"
    for folder in (
        home / ".codex",
        home / ".claude",
        programs,
        assets / "spec-kit-preset" / "factory-cycle",
        assets / "infra" / "langfuse",
    ):
        folder.mkdir(parents=True)
    (assets / "spec-kit-preset" / "factory-cycle" / "preset.yml").write_text("preset: {id: factory-cycle}\n")
    (assets / "infra" / "langfuse" / ".env.example").write_bytes(
        (REPOSITORY / "infra" / "langfuse" / ".env.example").read_bytes()
    )
    (assets / "infra" / "langfuse" / "compose.yaml").write_text("name: historico-de-teste\nservices: {}\n")
    (assets / "agent-kit").symlink_to(REPOSITORY / "agent-kit")
    fake_specify = tmp_path / "specify.py"
    fake_specify.write_text(SPECIFY)
    machine = Mac(home, home / ".agentic-factory", programs, assets, tmp_path / "calls.txt")
    for name, body in FAKES.items():
        machine.fake(name, body)

    for name in list(os.environ):
        if name.startswith(("CLAUDE", "CODEX", "GIT_", "GH_", "UV_", "FACTORY")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}:/usr/bin:/bin")
    monkeypatch.setenv("CALLS", str(machine.calls_file))
    monkeypatch.setenv("FAKE_SPECIFY", str(fake_specify))
    monkeypatch.setattr(checks.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(checks, "ORCA_APP", tmp_path / "Orca.app")  # o Orca desta máquina não conta
    monkeypatch.setattr(langfuse, "LANGFUSE_URL", "http://127.0.0.1:1")  # ninguém escuta: nunca o Langfuse real
    monkeypatch.setattr(tools.platform, "machine", lambda: "arm64")
    data = archive()
    monkeypatch.setattr(tools, "GITLEAKS_SHA256", {"arm64": ("gitleaks.tar.gz", hashlib.sha256(data).hexdigest())})
    monkeypatch.setattr(tools, "fetch", lambda url: data)
    return machine


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """Responde às perguntas do terminal e devolve as que foram feitas."""

    def prepare(*given: str) -> list[str]:
        waiting = list(given)
        asked: list[str] = []

        def reply(question: str) -> str:
            asked.append(question)
            if not waiting:
                raise EOFError
            return waiting.pop(0)

        monkeypatch.setattr("builtins.input", reply)
        return asked

    return prepare
