"""B-15 e B-16 com o `specify` 1.4.9 de verdade e o preset da factory de verdade.

Precisa de uma instalação do specify-cli 1.4.9 no mesmo formato da factory (`bin/specify` e `env/specify-cli`),
indicada em FACTORY_TEST_SPECIFY. Sem ela, o teste é pulado: a CI não instala ferramenta da rede.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from factory.contracts import CONSTITUTION_PATH, FACTORY_PRESET
from factory.git import GitWorkspace
from factory.setup import FactorySetup
from factory.setup.tools import SPECIFY_VERSION

REPOSITORY = Path(__file__).parents[2]
FOUND = os.environ.get("FACTORY_TEST_SPECIFY")
pytestmark = pytest.mark.skipif(not FOUND, reason="FACTORY_TEST_SPECIFY não indica um specify-cli 1.4.9")


def git(root: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    identity = ("-c", "user.name=Pessoa", "-c", "user.email=pessoa@example.org")
    done = subprocess.run(["git", *identity, "-C", str(root), *args], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_the_real_init_with_the_preset_brings_only_the_official_layout(tmp_path: Path) -> None:
    home = tmp_path / "factory"
    (home / "tools" / "specify").mkdir(parents=True)
    (home / "tools" / "specify" / SPECIFY_VERSION).symlink_to(Path(str(FOUND)))
    root = tmp_path / "projeto"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    mine = {
        "CLAUDE.md": "regras da pessoa\n",
        ".gitignore": "segredo.txt\n",
        CONSTITUTION_PATH: "# Constitution da pessoa\n",
        "main.go": "package main\n",
    }
    for name, text in mine.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")

    setup = FactorySetup(home, REPOSITORY, GitWorkspace(), None)  # type: ignore[arg-type]
    plan = setup.plan(root)
    outside = [path for path in plan.files if not path.startswith((".specify/", ".claude/skills/speckit-"))]
    assert outside == [], outside
    assert FACTORY_PRESET in plan.files and CONSTITUTION_PATH not in plan.files
    assert "# Constitution da pessoa" in plan.different[CONSTITUTION_PATH]
    preset = (REPOSITORY / "spec-factory" / "factory-cycle" / "templates" / "spec-template.md").read_bytes()
    assert plan.files[".specify/presets/factory-cycle/templates/spec-template.md"] == preset
    assert set(plan.different) == {CONSTITUTION_PATH}  # nenhum outro arquivo da pessoa coincide
    assert setup.plan(root) == plan  # a hora da geração não muda o plano

    setup.apply(plan)
    git(root, "merge", "-q", "--ff-only", plan.branch)
    for name, text in mine.items():
        assert (root / name).read_text() == text
