"""O runner do ciclo real sem rede e sem modelo: o que ele deixa a conversa fazer e onde ele põe o Go."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import real_cycle

from tests.skills.conversation_evals import real_plugin


def test_without_the_variable_nothing_runs(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(real_cycle.ENABLE, raising=False)
    assert real_cycle.main(["--root", "/nao/existe", "prepare"]) == 0
    assert "Pulado" in capsys.readouterr().out


def test_the_conversation_writes_only_inside_the_project_and_never_commits(tmp_path: Path) -> None:
    box = real_plugin.Box(tmp_path / "caixa")
    rules = real_cycle.allowed(box, tmp_path / "caixa" / "projects" / "wc")
    edits = [rule for rule in rules if rule.startswith(("Edit", "Write"))]
    assert edits == [f"Edit(/{tmp_path}/caixa/projects/wc/**)", f"Write(/{tmp_path}/caixa/projects/wc/**)"]
    shell = " ".join(rule for rule in rules if rule.startswith("Bash"))
    for verb in ("commit", "merge", "push", "reset", "checkout", "add"):
        assert f"git {verb}" not in shell
    assert "Bash(go mod" not in shell and "Bash(uv sync" not in shell


def test_go_and_the_temporary_folder_stay_in_the_box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    box = real_plugin.Box(tmp_path)
    env = real_cycle.environment(box)
    for name in ("GOPATH", "GOMODCACHE", "GOCACHE", "TMPDIR", "UV_CACHE_DIR"):
        assert Path(env[name]).is_relative_to(tmp_path), name
    assert (env["GOTOOLCHAIN"], env["GOENV"], env["FACTORY_HOME"]) == ("local", "off", str(box.factory))


def test_the_report_counts_each_resumed_conversation_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    box = real_plugin.Box(tmp_path)
    box.results.mkdir(parents=True)
    (box.results / "guard.json").write_text(json.dumps(real_plugin.guarded_files(Path.home())))
    for name, costs in {"wc": (0.1, 0.3), "ids": (0.2,)}.items():
        for turn, cost in enumerate(costs, start=1):
            event = {"type": "result", "usage": {}, "total_cost_usd": cost}
            (box.results / f"{name}-turn{turn:02}.jsonl").write_text(json.dumps(event))
    real_cycle.report(box)
    out = capsys.readouterr().out
    assert "conversa wc: US$ 0.30" in out and "conversa ids: US$ 0.20" in out and "conversas: US$ 0.50" in out


def test_the_last_reply_is_what_the_tool_returned_after_the_form(tmp_path: Path) -> None:
    box = real_plugin.Box(tmp_path)
    box.results.mkdir(parents=True)
    rows = [{"tool": "start_git", "reply": {"ok": False}}, {"tool": "start_feature", "reply": {"ok": True, "x": "é"}}]
    (box.results / "wc-person.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    assert real_cycle.last_reply(box, "wc").endswith('start_feature depois do formulário: {"ok": true, "x": "é"}')
