"""M-02, M-03, M-04 e M-08: o plugin da conversa, com um `claude` falso que regrava settings.json."""

from __future__ import annotations

import json
import os
from collections.abc import Callable

import pytest

from factory.assets import INSTALL_COMMAND
from factory.setup import installer

ORIGINAL = """{
  "theme": "dark",   "permissions": {"allow": ["Read(ação)"]},
  "enabledPlugins": {"meu@loja": true}
}
"""
PLUGIN_ID = "agentic-factory@agentic-factory"
OLD_ID = "factory@agentic-factory"
LISTS = ["claude plugin list --json", "claude plugin marketplace list --json"]


def changes(mac) -> list[str]:
    """As chamadas ao `claude` que mudam algo, na ordem."""
    asked = (*LISTS, "claude --version")
    return [call for call in mac.calls if call.startswith("claude") and call not in asked]


@pytest.fixture
def person(mac):
    mac.settings.write_text(ORIGINAL)
    mac.settings.chmod(0o644)
    return mac


# --------------------------------------------------------------------------- instalar


def test_install_registers_the_plugin_in_order_and_shows_it_before(person, capsys):
    assert person.install() == 0
    shown = capsys.readouterr().out
    commands = [
        f"claude plugin marketplace add {person.plugin} --scope user",
        f"claude plugin install {PLUGIN_ID} --scope user",
    ]
    assert changes(person) == commands
    assert all(f"Rodar: {command}" in shown for command in commands)
    assert shown.index("Resumo do que vou fazer") < shown.index("[1/")

    settings = json.loads(person.settings.read_text())
    assert settings["enabledPlugins"] == {"meu@loja": True, PLUGIN_ID: True}
    server = json.loads((person.plugin / "agentic-factory" / ".mcp.json").read_text())["mcpServers"]["builder-factory"]
    assert server == {
        "command": str(person.factory / "program" / "agentic-factory" / "bin" / "factory"),
        "args": ["mcp"],
        "env": {"FACTORY_HOME": str(person.factory)},
    }
    assert [path.name for path in (person.plugin / "agentic-factory" / "agents").iterdir()] == ["architect-factory.md"]
    assert not (person.home / ".claude.json").exists()


def test_repeating_changes_nothing(person, capsys):
    person.install()
    once, calls = person.snapshot(), changes(person)
    capsys.readouterr()
    assert person.install() == 0
    assert "Nada a mudar" in capsys.readouterr().out
    assert (person.snapshot(), changes(person)) == (once, calls)


def test_turned_off_plugin_is_turned_on_again(person):
    person.install()
    settings = json.loads(person.settings.read_text())
    settings["enabledPlugins"][PLUGIN_ID] = False
    person.settings.write_text(json.dumps(settings))
    assert person.install() == 0
    assert changes(person)[-1] == f"claude plugin enable {PLUGIN_ID} --scope user"
    assert json.loads(person.settings.read_text())["enabledPlugins"][PLUGIN_ID] is True


def test_update_only_rewrites_the_files(person):
    person.install()
    calls, skill = changes(person), person.plugin / "agentic-factory" / "skills" / "discovery" / "SKILL.md"
    official = skill.read_bytes()
    skill.write_text("versão anterior")
    (person.plugin / "agentic-factory" / "agents" / "antigo.md").write_text("x")
    assert person.install() == 0
    assert skill.read_bytes() == official
    assert not (person.plugin / "agentic-factory" / "agents" / "antigo.md").exists()
    assert changes(person) == calls


def test_refuses_what_would_hide_the_plugin(person, capsys):
    (person.home / ".claude.json").write_text('{"mcpServers": {"builder-factory": {"command": "antigo"}}}')
    start = person.snapshot()
    assert person.install() == 1
    assert "claude mcp remove --scope user builder-factory" in capsys.readouterr().err
    assert person.snapshot() == start


def test_refuses_the_marketplace_of_another_factory_home(person, capsys):
    person.install()
    person.link.unlink()  # sem o link, só o Claude Code ainda conhece a outra raiz
    other = person.home / "outra"
    start = person.snapshot()
    assert installer.install(other, person.assets, ["--yes"]) == 1
    assert "claude plugin marketplace remove agentic-factory" in capsys.readouterr().err
    assert person.snapshot() == start


def test_a_plugin_that_does_not_load_is_not_success(person, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_FAKE", "broken")
    assert person.install() == 1
    assert "claude plugin list" in capsys.readouterr().err
    assert person.install() == 1


@pytest.mark.parametrize("command", ["marketplace add", "plugin install", "plugin list", "marketplace list"])
def test_a_command_that_fails_stops_and_can_be_redone(person, monkeypatch, command, capsys):
    start = person.snapshot()
    monkeypatch.setenv("CLAUDE_FAKE", command)
    assert person.install() == 1
    assert "Parei" in capsys.readouterr().err
    monkeypatch.delenv("CLAUDE_FAKE")
    assert person.install() == 0
    assert person.uninstall() == 0
    assert person.snapshot() == start


# --------------------------------------------------------------------------- nome antigo


@pytest.fixture
def renamed(person):
    """Um Mac com a v0.1.0-rc.1, em que o plugin se chamava `factory`."""
    person.install()
    records = person.home / ".claude" / "plugins" / "fake.json"
    for file in (records, person.settings):
        file.write_text(file.read_text().replace(PLUGIN_ID, OLD_ID))
    (person.plugin / "agentic-factory").rename(person.plugin / "factory")
    market = person.plugin / ".claude-plugin" / "marketplace.json"
    market.write_text(market.read_text().replace('"./agentic-factory"', '"./factory"'))
    return person


def test_installing_over_the_old_name_leaves_only_the_new_one(renamed, capsys):
    before = len(changes(renamed))
    capsys.readouterr()
    assert renamed.install() == 0
    commands = [
        f"claude plugin uninstall {OLD_ID} --scope user",
        "claude plugin marketplace update agentic-factory",
        f"claude plugin install {PLUGIN_ID} --scope user",
    ]
    assert changes(renamed)[before:] == commands
    shown = capsys.readouterr().out
    assert [shown.index(f"Rodar: {command}") for command in commands] == sorted(
        shown.index(f"Rodar: {command}") for command in commands
    )
    assert json.loads(renamed.settings.read_text())["enabledPlugins"] == {"meu@loja": True, PLUGIN_ID: True}
    assert sorted(path.name for path in renamed.plugin.iterdir()) == [".claude-plugin", "agentic-factory"]
    assert renamed.install() == 0
    assert len(changes(renamed)) == before + 3


@pytest.mark.parametrize("update_first", [True, False])
def test_uninstall_after_the_old_name_returns_the_settings(renamed, update_first):
    if update_first:
        assert renamed.install() == 0
    assert renamed.uninstall() == 0
    assert renamed.settings.read_text() == ORIGINAL
    assert not renamed.plugin.exists()


@pytest.mark.parametrize("nth", range(1, 5))
def test_killed_while_changing_the_name(renamed, nth):
    child = os.fork()
    if child == 0:
        os.environ["CLAUDE_FAKE"] = f"kill:{nth}"
        try:
            renamed.install()
        finally:
            os._exit(0)
    _, status = os.waitpid(child, 0)
    assert os.WIFSIGNALED(status)
    assert renamed.install() == 0
    assert json.loads(renamed.settings.read_text())["enabledPlugins"] == {"meu@loja": True, PLUGIN_ID: True}
    assert renamed.uninstall() == 0
    assert renamed.settings.read_text() == ORIGINAL


# --------------------------------------------------------------------------- desfazer


@pytest.mark.parametrize("text", [None, "", "{}", ORIGINAL, '{"enabledPlugins":{}}\n'])
def test_uninstall_returns_the_settings_byte_by_byte(mac, text, capsys):
    if text is not None:
        mac.settings.write_text(text)
    start = mac.snapshot()
    assert mac.install() == 0
    assert mac.uninstall() == 0
    assert mac.snapshot() == start
    assert changes(mac)[2:] == [
        f"claude plugin uninstall {PLUGIN_ID} --scope user",
        "claude plugin marketplace remove agentic-factory",
    ]
    assert "idêntico" in capsys.readouterr().out


def test_uninstall_keeps_later_edits(person, capsys):
    person.install()
    settings = json.loads(person.settings.read_text()) | {"theme": "light"}
    person.settings.write_text(json.dumps(settings))
    assert person.uninstall() == 0
    left = json.loads(person.settings.read_text())
    assert left["theme"] == "light"
    assert left["enabledPlugins"] == {"meu@loja": True}
    assert [path.read_text() for path in (person.factory / "backups").iterdir()] == [ORIGINAL]
    assert "as suas mudanças ficaram" in capsys.readouterr().out


def test_uninstall_without_claude_stops_and_keeps_everything(person, capsys):
    person.install()
    program = (person.bin / "claude").read_text()
    (person.bin / "claude").unlink()
    before = person.snapshot()
    assert person.uninstall() == 1
    said = capsys.readouterr().err
    assert f"claude plugin uninstall {PLUGIN_ID} --scope user" in said
    assert "claude plugin marketplace remove agentic-factory" in said
    assert person.snapshot() == before
    (person.bin / "claude").write_text(program)
    (person.bin / "claude").chmod(0o755)
    assert person.uninstall() == 0


def test_uninstall_after_the_person_removed_the_plugin(person):
    start = person.snapshot()
    person.install()
    records = person.home / ".claude" / "plugins" / "fake.json"
    records.unlink()
    assert person.uninstall() == 0
    assert person.snapshot() == start


@pytest.mark.parametrize("nth", range(1, 5))
@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_killed_at_any_write_of_the_claude_code(person, command, nth):
    """kill -9 logo depois de cada gravação do `claude`. Depois refaz, desfaz e confere o começo."""
    start = person.snapshot()
    if command == "uninstall":
        person.install()
    child = os.fork()
    if child == 0:
        os.environ["CLAUDE_FAKE"] = f"kill:{nth}"
        try:
            getattr(person, command)()
        finally:
            os._exit(0)
    _, status = os.waitpid(child, 0)
    assert os.WIFSIGNALED(status)
    assert person.install() == 0
    assert person.uninstall() == 0
    assert person.snapshot() == start


# --------------------------------------------------------------------------- escolha do harness e pré-requisitos


def test_codex_is_shown_as_future_and_cannot_be_marked(mac, answers: Callable[..., list[str]], capsys):
    answers("2", "1", "", "1", "", "", "")  # o Codex, tira o Claude Code, Enter sem nada marcado, e volta
    assert installer.install(mac.factory, mac.assets, []) == 0
    shown = capsys.readouterr().out
    assert "[ ] 2. Codex (em uma entrega futura)" in shown and "[x] 2." not in shown
    assert "Marque pelo menos um" in shown
    assert mac.settings.exists() and not mac.codex.exists()


def test_choosing_codex_fails_without_changing_anything(mac, capsys):
    start = mac.snapshot()
    assert mac.install("--yes", "--harness", "codex") == 1
    assert "Codex: em uma entrega futura." in capsys.readouterr().err
    assert mac.snapshot() == start and mac.calls == []


STEPS = {"claude": "https://code.claude.com/docs/en/setup", "orca": "https://orca.dev", "gh": "https://cli.github.com/"}


@pytest.mark.parametrize("absent", [("claude",), ("orca",), ("gh",), ("claude", "orca", "gh")])
def test_missing_programs_are_listed_together_and_nothing_changes(mac, absent, capsys, monkeypatch):
    for name in absent:
        (mac.bin / name).unlink()
    if "gh" in absent:
        monkeypatch.setenv("PATH", str(mac.bin))  # no Linux do CI há um gh em /usr/bin
    start = mac.snapshot()
    assert mac.install() == 1
    shown = capsys.readouterr()
    assert {name for name, step in STEPS.items() if step in shown.out} == set(absent)
    assert "Nada foi mudado" in shown.err
    assert mac.snapshot() == start
    assert changes(mac) == [] and not any(call.startswith("uv") for call in mac.calls)


@pytest.mark.parametrize(("version", "code"), [("2.1.318", 1), ("2.1.319", 0), ("2.2.0", 0)])
def test_claude_code_needs_the_minimum_version(mac, monkeypatch, version, code, capsys):
    monkeypatch.setenv("CLAUDE_VERSION", version)
    assert mac.install() == code
    assert ("claude update" in capsys.readouterr().out) == bool(code)


def test_github_without_login_and_without_person_only_warns(mac, capsys):
    mac.fake("gh", "exit 1")
    assert mac.install() == 0
    assert "gh auth login" in capsys.readouterr().out
    assert not any("auth login" in call for call in mac.calls)


def test_an_altered_factory_is_not_installed(mac, monkeypatch, capsys):
    monkeypatch.setattr(installer, "kit_problems", lambda assets: ("team-factory/agents/tester-factory.md",))
    start = mac.snapshot()
    assert mac.install() == 1
    assert INSTALL_COMMAND in capsys.readouterr().err
    assert mac.snapshot() == start
