from __future__ import annotations

from pathlib import Path

import pytest

from factory.contracts import InvalidContractError
from factory.documents import load_factory_config

VALID = """\
schema: 1
language: python
base_branch: main
install: "uv sync"
start: ""
health: "uv run app --version"
test: "uv run pytest"
stop: ""
checks: ["uv run mypy src", "uv run ruff check"]
lockfile: uv.lock
coverage_artifact: coverage-json
protected_paths: [".github/**", "factory.yml"]
delivery:
  install: "uv tool install --force git+https://example.org/o/r@{ref}"
  smoke: "app --version"
  uninstall: "uv tool uninstall app"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "factory.yml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_file_keeps_empty_strings_as_not_there(tmp_path: Path) -> None:
    config = load_factory_config(_write(tmp_path, VALID))
    assert config.start == ""
    assert config.checks == ("uv run mypy src", "uv run ruff check")
    assert config.delivery.install.endswith("@{ref}")
    assert config.protected_paths == (".github/**", "factory.yml")


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ('start: ""\n', "", "start"),
        ('start: ""', "start:", "start"),
        ("schema: 1", "schema: 3", "schema"),
        ("checks: [", "checks: 5 #[", "checks"),
        ('  smoke: "app --version"\n', "", "delivery.smoke"),
        ("lockfile: uv.lock", "lockfile: uv.lock\nextra_key: 1", "extra_key"),
        ("protected_paths: [", "protected_paths: [1, ", "protected_paths[0]"),
    ],
)
def test_invalid_config_names_file_field_and_fix(tmp_path: Path, old: str, new: str, field: str) -> None:
    path = _write(tmp_path, VALID.replace(old, new, 1))
    with pytest.raises(InvalidContractError) as error:
        load_factory_config(path)
    assert "factory.yml" in str(error.value)
    assert field in str(error.value)
    assert "Como corrigir:" in str(error.value)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(InvalidContractError, match=r"factory\.yml"):
        load_factory_config(tmp_path / "factory.yml")
