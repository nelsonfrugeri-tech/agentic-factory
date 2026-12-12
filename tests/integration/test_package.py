"""O pacote como a pessoa o recebe: wheel construído, instalado em ambiente novo e usado longe do repositório."""

from __future__ import annotations

import os
import subprocess
import zipfile
from collections.abc import Sequence
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
ASSETS = (
    "agent-kit/agents/developer.md",
    "defaults/access.yml",
    "defaults/gitleaks.toml",
    "infra/langfuse/compose.yaml",
    "infra/langfuse/.env.example",
    "project-kit/factory-ci.yml",
    "spec-kit-preset/factory-cycle/preset.yml",
    "agent-kit/skills/acceptance-testing/scripts/record_scenario.py",
    "agent-kit/skills/discovery/SKILL.md",
)


def uv(*args: str) -> str:
    done = subprocess.run(["uv", *args], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, f"uv {args[0]}: {done.stderr}"
    return done.stdout


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("dist")
    uv("build", "--wheel", "--quiet", "--out-dir", str(out))
    (built,) = out.glob("*.whl")
    return built


@pytest.fixture(scope="module")
def installed(wheel: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Pasta `bin` de um ambiente só com o pacote e as dependências, nas versões do uv.lock."""
    folder = tmp_path_factory.mktemp("env")
    locked = folder / "locked.txt"
    locked.write_text(uv("export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes"), encoding="utf-8")
    uv("venv", "--quiet", str(folder / "venv"))
    python = folder / "venv" / "bin" / "python"
    uv("pip", "install", "--quiet", "--python", str(python), "--constraint", str(locked), str(wheel))
    return python.parent


def run(bin_dir: Path, home: Path, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """PATH só com o básico do sistema: o Docker, o gh, o Orca e os harnesses da pessoa ficam fora do alcance."""
    home.mkdir(exist_ok=True)
    env = {"HOME": str(home), "PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin", "LC_ALL": "C.UTF-8"}
    env["XDG_STATE_HOME"] = str(home.parent / "state")  # no Linux o gh fica em /usr/bin e grava o estado dele
    return subprocess.run(argv, cwd=home, env=env, capture_output=True, text=True, timeout=120)


def test_wheel_brings_every_asset_and_no_secret(wheel: Path) -> None:
    names = set(zipfile.ZipFile(wheel).namelist())
    assert {f"factory/_assets/{name}" for name in ASSETS} <= names
    assert not [name for name in names if Path(name).name == ".env"]


def test_installed_factory_finds_its_assets_inside_the_package(installed: Path, tmp_path: Path) -> None:
    code = "import factory.assets as a; print(a.assets_dir())"
    done = run(installed, tmp_path / "home", [str(installed / "python"), "-I", "-c", code])
    found = Path(done.stdout.strip())
    assert found.name == "_assets"
    assert found.is_relative_to(installed.parent.resolve())
    assert all((found / name).is_file() for name in ASSETS)


def test_installed_help_and_doctor(installed: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    shown = run(installed, home, ["factory", "--help"])
    assert shown.returncode == 0, shown.stderr
    assert all(name in shown.stdout for name in ("install", "uninstall", "doctor"))

    doctor = run(installed, home, ["factory", "doctor"])
    assert doctor.returncode == 1  # Mac vazio: falta quase tudo, e o comando diz o quê
    assert "Orca" in doctor.stdout
    assert "Traceback" not in doctor.stdout + doctor.stderr
    assert list(home.rglob("*")) == []  # diagnosticar não grava nada
