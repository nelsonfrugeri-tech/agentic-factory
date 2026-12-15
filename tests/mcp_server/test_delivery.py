"""A entrega como a pessoa a lê: a branch, como juntar, por que o `git switch` é recusado e o que ninguém verificou."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from factory.contracts import Run, RunState, ShaPair
from factory.mcp_server.delivery import delivery_of

NOW = datetime(2026, 12, 14, tzinfo=UTC)
HEAD, BASE = "a" * 40, "b" * 40
RUN = Run(
    "r-1", "p-1", Path("/projeto"), "003-listar-itens", "listar os itens", "main", RunState.DELIVERED, None, None, None,
    "factory/r-1", ShaPair(HEAD, BASE), 1, 1, 0, 0, 0, NOW, NOW,
)  # fmt: skip


def write(home: Path, text: str) -> None:
    folder = home / "runs" / "r-1"
    folder.mkdir(parents=True)
    (folder / "delivery.json").write_text(text, encoding="utf-8")


def test_the_message_says_where_it_is_how_to_join_and_what_was_not_verified(tmp_path: Path) -> None:
    worktree = tmp_path / "r-1-build"
    worktree.mkdir()
    write(tmp_path, json.dumps({"worktree": str(worktree), "not_verified": ["tester-factory: abrir uma porta"]}))
    found = delivery_of(tmp_path, RUN)
    assert found is not None
    assert (found["branch"], found["commit"], found["worktree"]) == ("factory/r-1", HEAD, str(worktree))
    message = found["message"]
    assert "pronta na branch `factory/r-1`" in message and HEAD[:12] in message
    assert "na `main`, rode `git merge factory/r-1`" in message
    assert "recusa `git switch factory/r-1`" in message and str(worktree) in message and "Orca" in message
    assert "`specs/003-listar-itens`" in message
    assert message.endswith("Não foi verificado:\n- tester-factory: abrir uma porta")
    assert re.findall(r"`(factory[^`/]*)`", message) == []  # nenhum comando da factory


def test_without_the_worktree_it_says_how_to_free_the_branch(tmp_path: Path) -> None:
    write(tmp_path, json.dumps({"worktree": str(tmp_path / "fechado"), "not_verified": []}))
    found = delivery_of(tmp_path, RUN)
    assert found is not None and "git merge factory/r-1" in found["message"]
    assert "`git worktree prune`" in found["message"] and "Orca" not in found["message"]
    assert "verificado" not in found["message"]


@pytest.mark.parametrize("state", set(RunState) - {RunState.DELIVERED})
def test_only_a_delivered_run_has_a_delivery(tmp_path: Path, state: RunState) -> None:
    write(tmp_path, json.dumps({"worktree": "/x", "not_verified": []}))
    assert delivery_of(tmp_path, replace(RUN, state=state)) is None


@pytest.mark.parametrize("text", [None, "{", "{}", '{"worktree": "/x", "not_verified": null}'])
def test_a_lost_report_is_never_shown_as_nothing_missing(tmp_path: Path, text: str | None) -> None:
    if text is not None:
        write(tmp_path, text)
    found = delivery_of(tmp_path, RUN)
    assert found is not None and "git merge factory/r-1" in found["message"]
    assert "não pôde ser lido" in found["message"]


def test_many_gaps_are_counted(tmp_path: Path) -> None:
    write(tmp_path, json.dumps({"worktree": "/x", "not_verified": [f"item {n}" for n in range(20)]}))
    found = delivery_of(tmp_path, RUN)
    assert found is not None and len(found["not_verified"]) == 20
    assert found["message"].endswith("- item 14\n- e mais 5")
