from collections.abc import Callable
from pathlib import Path

import pytest

from tests.orchestrator import fakes


@pytest.fixture
def make(tmp_path: Path) -> Callable[..., fakes.World]:
    def create(**options: object) -> fakes.World:
        return fakes.create(tmp_path / "mundo", **options)  # type: ignore[arg-type]

    return create
