"""Os testes que vêm junto dos scripts das skills rodam também na suíte do projeto.

Eles ficam ao lado dos scripts, porque a skill viaja com eles. Sem esta ponte, nenhum gate os rodava.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2] / "team-factory" / "skills"
MODULES = sorted(KIT.glob("*/scripts/test_*.py"))


def test_there_is_at_least_one_script_suite() -> None:
    assert MODULES, f"nenhum test_*.py em {KIT}/*/scripts"


@pytest.mark.parametrize("module", MODULES, ids=lambda path: path.parent.parent.name)
def test_skill_scripts_pass_their_own_tests(module: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "unittest", "-q", module.stem],
        cwd=module.parent,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
