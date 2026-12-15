"""A crítica da spec (B-13): o que vale como resposta do advisor-factory, e o que fica gravado."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from factory.documents import critique as critiques

KEY = critiques.files_key({"spec.md": "a" * 64, "plan.md": "b" * 64})
GOOD: dict[str, Any] = {
    "schema_version": 1,
    "summary": "Um achado.",
    "findings": [{"severity": "blocking", "file": "spec.md", "problem": "AC sem cenário", "suggestion": "crie S-03"}],
}


def test_the_key_does_not_depend_on_the_order_of_the_files() -> None:
    assert critiques.files_key({"plan.md": "b" * 64, "spec.md": "a" * 64}) == KEY
    assert critiques.files_key({"spec.md": "a" * 64, "plan.md": "c" * 64}) != KEY


def test_a_good_answer_is_kept_and_round_trips(tmp_path: Path) -> None:
    result = critiques.from_output(KEY, GOOD)
    assert result.status is critiques.Status.DONE and result.findings[0].severity == "blocking"
    path = tmp_path / critiques.RESULT
    path.write_bytes(critiques.dump_result(result))
    assert critiques.load_result(path) == result


@pytest.mark.parametrize(
    "output",
    [
        None,
        "texto solto",
        GOOD | {"schema_version": 2},
        GOOD | {"summary": " "},
        GOOD | {"findings": "nenhum"},
        GOOD | {"findings": [GOOD["findings"][0] | {"severity": "fatal"}]},
        GOOD | {"findings": [GOOD["findings"][0] | {"problem": ""}]},
    ],
)
def test_an_answer_out_of_shape_is_a_failed_critique_not_a_clean_one(output: object) -> None:
    result = critiques.from_output(KEY, output)
    assert (result.status, result.findings) == (critiques.Status.FAILED, ()) and result.error


def test_at_most_twenty_findings_are_kept() -> None:
    many = GOOD | {"findings": GOOD["findings"] * 30}
    assert len(critiques.from_output(KEY, many).findings) == critiques.MAX_FINDINGS


def test_a_broken_result_or_request_is_ignored(tmp_path: Path) -> None:
    (tmp_path / critiques.RESULT).write_text("{", encoding="utf-8")
    assert critiques.load_result(tmp_path / critiques.RESULT) is None
    assert critiques.load_result(tmp_path / "nada.json") is None
    folder = critiques.folder_of(tmp_path, KEY)
    folder.mkdir(parents=True)
    (folder / critiques.ASKED).write_text(json.dumps({"files_sha256": "f" * 64}), encoding="utf-8")
    assert critiques.asked_key(folder) is None  # a chave não é a da pasta
    (folder / critiques.ASKED).write_text(json.dumps({"files_sha256": KEY}), encoding="utf-8")
    assert critiques.asked_key(folder) == KEY


@pytest.mark.parametrize(("asked", "number"), [(None, 1), ({}, 1), ({"request": 3}, 3), ({"request": True}, 1)])
def test_each_request_has_its_number(tmp_path: Path, asked: dict[str, object] | None, number: int) -> None:
    if asked is not None:
        (tmp_path / critiques.ASKED).write_text(json.dumps({"files_sha256": KEY} | asked), encoding="utf-8")
    assert critiques.request_no(tmp_path) == number
