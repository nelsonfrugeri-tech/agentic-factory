from __future__ import annotations

import json
import shutil

import pytest

from factory.assets import INSTALL_COMMAND
from factory.setup import installer
from factory.setup.checks import github_check
from factory.setup.program import command
from factory.setup.tools import gitleaks_path


def test_doctor_before_and_after(mac, capsys):
    assert installer.doctor(mac.factory, mac.assets, None) == 1
    assert "factory install" in capsys.readouterr().out
    mac.install()
    capsys.readouterr()
    assert installer.doctor(mac.factory, mac.assets, None) == 0
    out = capsys.readouterr().out
    assert "falta" not in out
    assert "gho_SEGREDO" not in out


def test_doctor_finds_altered_tool_and_open_secret(mac, capsys):
    mac.install()
    gitleaks_path(mac.factory).write_text("trocado")
    (mac.factory / "secrets" / "langfuse.env").chmod(0o644)
    capsys.readouterr()
    assert installer.doctor(mac.factory, mac.assets, None) == 1
    out = capsys.readouterr().out
    assert "falta Gitleaks" in out and "chmod 600" in out
    for row in (mac.factory / "secrets" / "langfuse.env").read_text().splitlines():
        key, value = row.split("=", 1)
        if "SECRET" in key or "PASSWORD" in key:
            assert value not in out


def edit_plugin(mac):
    (mac.plugin / "agentic-factory" / "agents" / "architect-factory.md").write_text("trocado")


def extra_file(mac):
    (mac.plugin / "agentic-factory" / "agents" / "outro.md").write_text("x")


def turn_off(mac):
    data = json.loads(mac.settings.read_text())
    data["enabledPlugins"] = {"agentic-factory@agentic-factory": False}
    mac.settings.write_text(json.dumps(data))


def same_name(mac):
    records = mac.home / ".claude" / "plugins" / "fake.json"
    data = json.loads(records.read_text())
    data["plugins"]["agentic-factory@loja"] = True
    records.write_text(json.dumps(data))
    settings = json.loads(mac.settings.read_text())
    settings["enabledPlugins"]["agentic-factory@loja"] = True
    mac.settings.write_text(json.dumps(settings))


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (lambda mac: shutil.rmtree(mac.plugin), "ausente ou incompleto"),
        (lambda mac: command(mac.factory).unlink(), INSTALL_COMMAND),
        (edit_plugin, "diferente do que o instalador grava"),
        (extra_file, "diferente do que o instalador grava"),
        (turn_off, "desligado no Claude Code"),
        (lambda mac: mac.settings.unlink(), "desligado no Claude Code"),
        (same_name, "claude plugin disable agentic-factory@loja"),
        (
            lambda mac: (mac.home / ".claude.json").write_text('{"mcpServers": {"builder-factory": {}}}'),
            "claude mcp remove --scope user builder-factory",
        ),
    ],
)
def test_doctor_finds_a_broken_conversation_plugin(mac, capsys, spoil, said):
    mac.install()
    spoil(mac)
    capsys.readouterr()
    assert installer.doctor(mac.factory, mac.assets, None) == 1
    assert said in capsys.readouterr().out


def test_doctor_says_when_the_claude_code_is_old(mac, capsys, monkeypatch):
    mac.install()
    monkeypatch.setenv("CLAUDE_VERSION", "2.1.318")
    assert installer.doctor(mac.factory, mac.assets, None) == 1
    assert "claude update" in capsys.readouterr().out


def test_doctor_ignores_the_codex(mac, capsys):
    mac.install()
    capsys.readouterr()
    installer.doctor(mac.factory, mac.assets, None)
    assert "Codex" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("body", "fix"),
    [
        ("echo \"  - Token scopes: 'repo'\"; echo gho_SEGREDO", "gh auth refresh -h github.com -s workflow"),
        ("echo gho_SEGREDO >&2; exit 1", "gh auth login -h github.com -s workflow"),
        ("echo gho_SEGREDO", "gh auth login"),
    ],
)
def test_github_problems_say_how_to_fix(mac, body, fix):
    mac.fake("gh", body)
    item = github_check()
    assert not item.ok and fix in str(item.fix)
    assert "gho_SEGREDO" not in repr(item)


def test_github_without_gh(mac, monkeypatch):
    monkeypatch.setenv("PATH", str(mac.home))
    assert not github_check().ok
