from __future__ import annotations

import json
from pathlib import Path

import pytest

from factory.contracts import InvalidContractError, ScenarioKind
from factory.documents import load_scenarios


def _base() -> dict[str, object]:
    return {
        "id": "S-01",
        "criterion": "AC-01",
        "kind": "acceptance",
        "title": "t",
        "steps": "s",
        "expected": "e",
        "main": True,
        "command": ["app", "run"],
    }


def _write(tmp_path: Path, *scenarios: dict[str, object]) -> Path:
    path = tmp_path / "scenarios.json"
    path.write_text(json.dumps({"scenarios": list(scenarios)}), encoding="utf-8")
    return path


def test_loads_defaults(tmp_path: Path) -> None:
    (scenario,) = load_scenarios(_write(tmp_path, _base()))
    assert scenario.expect_exit == 0
    assert scenario.depends_on == ()
    assert scenario.kind is ScenarioKind.ACCEPTANCE
    assert scenario.command == ("app", "run")


def test_exit_code_zero_is_kept_apart_from_missing(tmp_path: Path) -> None:
    other = {**_base(), "id": "S-02", "main": False, "command": ["lista", "x"], "expect_exit": 2}
    first, second = load_scenarios(_write(tmp_path, _base(), other))
    assert (first.expect_exit, second.expect_exit) == (0, 2)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"id": "a b"}, "scenarios[0].id"),
        ({"criterion": "ac1"}, "criterion"),
        ({"kind": "other"}, "kind"),
        ({"kind": "command"}, "kind"),
        ({"main": "yes"}, "main"),
        ({"command": []}, "command"),
        ({"command": ["bash", "-c", "x"]}, "command"),
        ({"command": ["/bin/sh", "-c", "x"]}, "command"),
        ({"expect_exit": "0"}, "expect_exit"),
        ({"expect_exit": True}, "expect_exit"),
        ({"depends_on": ["S-09"]}, "depends_on"),
        ({"depends_on": ["S-01"]}, "depends_on"),
        ({"surprise": 1}, "surprise"),
        ({"expected": " "}, "expected"),
    ],
)
def test_invalid_scenario_names_file_field_and_fix(tmp_path: Path, change: dict[str, object], field: str) -> None:
    path = _write(tmp_path, {**_base(), **change})
    with pytest.raises(InvalidContractError) as error:
        load_scenarios(path)
    assert "scenarios.json" in str(error.value)
    assert field in str(error.value)
    assert "Como corrigir:" in str(error.value)


def test_duplicate_id_and_empty_list_and_bad_json(tmp_path: Path) -> None:
    with pytest.raises(InvalidContractError, match="duas vezes"):
        load_scenarios(_write(tmp_path, _base(), _base()))
    with pytest.raises(InvalidContractError, match="vazia"):
        load_scenarios(_write(tmp_path))
    broken = tmp_path / "x.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(InvalidContractError, match="JSON"):
        load_scenarios(broken)
