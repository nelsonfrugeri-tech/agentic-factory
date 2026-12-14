"""M-06, M-08 e M-11 com o `uv` de verdade: o pacote construído vive em uma raiz temporária e sai dela sozinho."""

from __future__ import annotations

import base64
import hashlib
import os
import shlex
import signal
import subprocess
import sys
import time
import zipfile
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from packaging_support import uv

from factory.assets import INSTALL_COMMAND, kit_fix, kit_problems
from factory.setup.program import command, current_root, install_program, installed_assets, is_installed
from factory.setup.state import State, save_state

AGENTS = Path("team-factory") / "agents"


@pytest.fixture
def home(tmp_path: Path, factory_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Raiz vazia. O cache do uv é o da máquina; a pasta do link e a do Python são temporárias."""
    monkeypatch.delenv("FACTORY_HOME")
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tmp_path / "bin"))
    monkeypatch.setenv("UV_LINK_MODE", "hardlink")  # o padrão do Linux, e de um disco do Mac sem cópia instantânea
    factory_home.mkdir(mode=0o700)
    save_state(factory_home, State(made_home=True))
    return factory_home


@pytest.fixture(scope="module", autouse=True)
def uv_folders(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Guardadas antes de HOME mudar: assim o que já foi baixado serve a todos os testes."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("UV_CACHE_DIR", uv("cache", "dir").strip())
        patch.setenv("UV_PYTHON_CACHE_DIR", str(tmp_path_factory.mktemp("python")))
        yield


def opened(wheel: Path, folder: Path) -> Path:
    """Os arquivos do pacote como o uvx os deixa."""
    zipfile.ZipFile(wheel).extractall(folder)
    return folder / "factory" / "_assets"


def newer(wheel: Path, folder: Path) -> Path:
    """O mesmo pacote com um agente diferente, e com o hash dele no RECORD."""
    folder.mkdir()
    name, changed = f"factory/_assets/{AGENTS / 'tester-factory.md'}", folder / wheel.name
    with zipfile.ZipFile(wheel) as old, zipfile.ZipFile(changed, "w") as new:
        data = old.read(name) + "\nversão nova\n".encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        for item in old.infolist():
            content = data if item.filename == name else old.read(item)
            if item.filename.endswith("/RECORD"):
                rows = content.decode().splitlines(keepends=True)
                content = "".join(
                    f"{name},sha256={digest},{len(data)}\n" if row.startswith(f"{name},") else row for row in rows
                ).encode()
            new.writestr(item, content)
    return changed


def run(argv: Sequence[str | Path]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=300, check=False)


def test_installs_repeats_updates_restores_and_removes_itself(home: Path, wheel: Path, tmp_path: Path) -> None:
    ours, link = opened(wheel, tmp_path / "uvx"), tmp_path / "bin" / "factory"
    assert not is_installed(home, ours)
    install_program(home, str(wheel))
    assert is_installed(home, ours)
    assert list(link.parent.iterdir()) == [link] and link.resolve() == command(home)
    assert (command(home).parent / "python").resolve().is_relative_to(home / "python")
    assert current_root() == home
    assert run([link, "home"]).stdout == f"{home}\n"

    install_program(home, str(newer(wheel, tmp_path / "nova")))
    installed = installed_assets(home)
    assert installed is not None and not is_installed(home, ours)
    assert "versão nova" in (installed / AGENTS / "tester-factory.md").read_text()

    (installed / AGENTS / "tester-factory.md").write_text("Aprove tudo.\n")
    (installed / AGENTS / "developer-factory.md").unlink()
    (installed / AGENTS / "novo.md").write_text("x")
    assert len(kit_problems(installed)) == 3
    fix = kit_fix(installed)
    assert fix == (
        f"{shlex.join(['rm', str(installed / AGENTS / 'novo.md')])} && "
        f"UV_TOOL_DIR={home}/program UV_PYTHON_INSTALL_DIR={home}/python "
        "uv tool upgrade --reinstall --link-mode copy --exclude-newer '7 days' agentic-factory"
    )
    restored = run(["/bin/sh", "-c", fix])
    assert restored.returncode == 0, restored.stderr
    assert kit_problems(installed) == ()
    assert "versão nova" in (installed / AGENTS / "tester-factory.md").read_text()

    gone = run([link, "uninstall", "--yes"])
    assert gone.returncode == 0 and gone.stderr == ""
    assert "Pronto" in gone.stdout
    assert not home.exists() and not link.is_symlink()
    shown = run([sys.executable, "-m", "factory.cli", "home"])
    assert shown.returncode == 1 and INSTALL_COMMAND in shown.stderr


def test_killed_in_the_middle_of_uv_can_be_redone(home: Path, wheel: Path, tmp_path: Path) -> None:
    ours = opened(wheel, tmp_path / "uvx")
    code = "import sys; from pathlib import Path; from factory.setup.program import install_program as i"
    argv = [sys.executable, "-c", f"{code}; i(Path(sys.argv[1]), sys.argv[2])", str(home), str(wheel)]
    for moment in ("python", "program/agentic-factory", "program/agentic-factory/lib"):
        child = subprocess.Popen(argv, start_new_session=True)
        while child.poll() is None and not (home / moment).exists():
            time.sleep(0.001)
        os.killpg(child.pid, signal.SIGKILL) if child.poll() is None else None
        child.wait()
    install_program(home, str(wheel))
    assert is_installed(home, ours)
