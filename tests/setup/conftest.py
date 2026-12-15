"""Mac de mentira: HOME temporário e programas falsos. Nada aqui toca a configuração real.

Não há `gh`: instalar, diagnosticar e preparar o projeto funcionam sem ele (B-22).
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import shutil
import sys
import tarfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from factory.setup import checks, langfuse, menu, screen, texts, tools
from factory.setup.state import load_state

REPOSITORY = Path(__file__).parents[2]
FACTORY_PROGRAM = b"#!/bin/sh\necho gitleaks\n"

# Anota cada chamada, na ordem.
LOG = 'printf "%s %s\\n" "$(basename "$0")" "$*" >> "$CALLS"\n'
FAKES = {
    "claude": f'exec "{sys.executable}" "{Path(__file__).with_name("fake_claude.py")}" "$@"',
    "codex": 'echo "codex-cli 0.175.0"',
    "orca": "exit 0",
    "docker": "exit 1",
}
# O uv que o install.sh baixa. Ele põe o link do comando onde mandarem; sem ordem, no PATH da pessoa, como o de verdade.
UV = r"""
case "$*" in
  *specify-cli==*)
    mkdir -p "$UV_TOOL_DIR/specify-cli/bin" "$UV_TOOL_BIN_DIR"
    printf '#!/bin/sh\nexit 0\n' > "$UV_TOOL_DIR/specify-cli/bin/python"
    cp "$FAKE_SPECIFY" "$UV_TOOL_BIN_DIR/specify"
    chmod 755 "$UV_TOOL_DIR/specify-cli/bin/python" "$UV_TOOL_BIN_DIR/specify"
    exit ;;
  *graphifyy==*)
    mkdir -p "$UV_TOOL_BIN_DIR"
    printf '#!/bin/sh\necho "graphify 0.9.127"\n' > "$UV_TOOL_BIN_DIR/graphify"
    chmod 755 "$UV_TOOL_BIN_DIR/graphify"
    exit ;;
esac
for source; do :; done  # a origem é o último argumento: aqui, uma pasta site-packages
tool="$UV_TOOL_DIR/agentic-factory"
[ ! -f "$tool/links" ] || rm -f "$(cat "$tool/links")/factory"  # o uv tira o link que ele pôs na vez anterior
rm -rf "$tool"
mkdir -p "$tool/bin" "$tool/lib/python3.14" "$UV_PYTHON_INSTALL_DIR/cpython-3.14"
cp -R "$source" "$tool/lib/python3.14/site-packages"
printf '#!/bin/sh\n' > "$tool/bin/factory"
chmod 755 "$tool/bin/factory"
links="${UV_TOOL_BIN_DIR:-$HOME/.local/bin}"
mkdir -p "$links"
ln -sf "$tool/bin/factory" "$links/factory"
echo "$links" > "$tool/links"
"""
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
    put(".specify/memory/constitution.md", "# [PROJECT_NAME] Constitution\\n")
    put(".claude/skills/speckit-plan/SKILL.md", "plan\\n")
    # O que o B-15 não deixa entrar no projeto: a factory tem de filtrar.
    put("CLAUDE.md", "regras do spec-kit\\n")
    put(".claude/settings.local.json", "{{}}")
    put(".claude/commands/speckit.plan.md", "comando\\n")
    put(".claude/skills/outra/SKILL.md", "outra\\n")
    put("specs/README.md", "pasta\\n")
    put(".gitignore", ".env\\n")
    if "--preset" in args:
        source = pathlib.Path(args[args.index("--preset") + 1])
        shutil.copytree(source, ".specify/presets/factory-cycle", dirs_exist_ok=True)
else:
    sys.exit("comando inesperado: " + " ".join(args))
"""


@dataclass
class Mac:
    home: Path
    factory: Path
    bin: Path
    assets: Path
    calls_file: Path

    @property
    def link(self) -> Path:
        """Onde a v0.1.0-rc.1 punha o comando."""
        return self.home / ".local" / "bin" / "factory"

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

    def open(self, *answers: str, choice: str = texts.UPDATE, harnesses: Sequence[int] | None = None) -> int:
        """A tela, com as respostas prontas. Depois da última, a pessoa só aperta Enter."""
        waiting = list(answers)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(screen, "ask", lambda question: waiting.pop(0) if waiting else "")
            patch.setattr(screen, "choose_one", lambda options: [option.label for option in options].index(choice))
            patch.setattr(screen, "choose_many", lambda options, marked: marked if harnesses is None else harnesses)
            return screen.open_screen(self.assets, lambda home: None)

    def install(self) -> int:
        """Instala, ou atualiza o que já existe."""
        return self.open()

    def repair(self) -> int:
        return self.open(choice=texts.REPAIR)

    def uninstall(self, *, delete: bool = False) -> int:
        return self.open("s", "apagar" if delete else "", choice=texts.REMOVE)

    def prepare_history(self) -> None:
        """Como o deixa quem já tinha o histórico: a instalação não o oferece."""
        state = load_state(self.factory)
        assert state is not None
        langfuse.write_secrets(self.factory, self.assets, state)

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


def seal(site: Path) -> None:
    """Grava o RECORD, como o build faz: o que mudar depois deixa de ser oficial."""
    info = site / "agentic_factory-0.1.0.dist-info"
    info.mkdir(exist_ok=True)
    (info / "METADATA").write_text("Name: agentic-factory\n")
    rows = []
    for path in sorted(item for item in site.rglob("*") if item.is_file() and item.name != "RECORD"):
        digest = base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).rstrip(b"=").decode()
        rows.append(f"{path.relative_to(site).as_posix()},sha256={digest},{path.stat().st_size}\n")
    (info / "RECORD").write_text("".join(rows))


@pytest.fixture(scope="session")
def official(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """O pacote como o uvx o abre: site-packages, com o RECORD."""
    site = tmp_path_factory.mktemp("official") / "site-packages"
    assets = site / "factory" / "_assets"
    (assets / "spec-factory" / "factory-cycle").mkdir(parents=True)
    (assets / "infra" / "langfuse").mkdir(parents=True)
    (assets / "spec-factory" / "factory-cycle" / "preset.yml").write_text("preset: {id: factory-cycle}\n")
    example = REPOSITORY / "infra" / "langfuse" / ".env.example"
    (assets / "infra" / "langfuse" / ".env.example").write_bytes(example.read_bytes())
    (assets / "infra" / "langfuse" / "compose.yaml").write_text("name: historico-de-teste\nservices: {}\n")
    shutil.copytree(REPOSITORY / "team-factory", assets / "team-factory", ignore=shutil.ignore_patterns("__pycache__"))
    seal(site)
    return site


@pytest.fixture
def mac(tmp_path: Path, official: Path, monkeypatch: pytest.MonkeyPatch) -> Mac:
    home, programs, site = tmp_path / "home", tmp_path / "bin", tmp_path / "uvx" / "site-packages"
    for folder in (home / ".codex", home / ".claude", home / ".local" / "bin", programs):
        folder.mkdir(parents=True)
    shutil.copytree(official, site)
    assets = site / "factory" / "_assets"
    fake_specify = tmp_path / "specify.py"
    fake_specify.write_text(SPECIFY)
    machine = Mac(home, home / "agentic-factory", programs, assets, tmp_path / "calls.txt")
    for name, body in FAKES.items():
        machine.fake(name, body)
    downloaded = tmp_path / "baixado"
    downloaded.mkdir()
    for name in ("uv", "uvx"):
        (downloaded / name).write_text(f"#!/bin/sh\n{LOG}{UV}")
        (downloaded / name).chmod(0o755)

    for name in list(os.environ):
        if name.startswith(("CLAUDE", "CODEX", "GIT_", "GH_", "UV_", "FACTORY")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{programs}:{home}/.local/bin:/usr/bin:/bin")
    monkeypatch.setenv("FACTORY_SOURCE", str(site))
    monkeypatch.setenv("FACTORY_UV", str(downloaded / "uv"))
    monkeypatch.setenv("FACTORY_SYSTEM", "macOS, Apple Silicon")
    monkeypatch.setenv("CALLS", str(machine.calls_file))
    monkeypatch.setenv("FAKE_SPECIFY", str(fake_specify))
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

        monkeypatch.setattr(menu, "ask", reply)
        monkeypatch.setattr(screen, "ask", reply)
        return asked

    return prepare
