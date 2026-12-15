"""O gravador roda no `python3` da Apple, o único que todo Mac com as ferramentas de linha de comando tem.

Num Mac sem Homebrew, `/usr/bin/python3` é 3.9. Os testes do próprio gravador rodam nele, de verdade.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from factory.assets import assets_dir
from factory.documents.outcome import RECORDER_PYTHON

SCRIPTS = assets_dir() / "team-factory" / "skills" / "acceptance-testing" / "scripts"


@pytest.mark.skipif(sys.platform != "darwin" or not Path(RECORDER_PYTHON).is_file(), reason="só no macOS")
def test_the_recorder_and_its_checks_pass_with_the_python_of_the_system(tmp_path: Path) -> None:
    version = subprocess.run([RECORDER_PYTHON, "-I", "-c", "import sys; print(sys.version_info[:2])"],
                             capture_output=True, text=True, check=True)  # fmt: skip
    done = subprocess.run(
        [RECORDER_PYTHON, "-I", str(SCRIPTS / "test_scripts.py")], cwd=tmp_path, capture_output=True, text=True
    )
    assert done.returncode == 0, f"{version.stdout}\n{done.stderr[-3000:]}"
    assert "OK" in done.stderr.splitlines()[-1]
