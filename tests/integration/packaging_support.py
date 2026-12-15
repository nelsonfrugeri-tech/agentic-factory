"""O pacote construído, e o `uv` que o constrói."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).parents[2]


def uv(*args: str, env: Mapping[str, str] | None = None) -> str:
    done = subprocess.run(
        ["uv", *args], cwd=ROOT, env={**os.environ, **(env or {})}, capture_output=True, text=True, timeout=300
    )
    assert done.returncode == 0, f"uv {args[0]}: {done.stderr}"
    return done.stdout
