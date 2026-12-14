"""M-08 e B-32: o diagnóstico, que a conversa mostra, e o Consertar, que o usa e aplica o conserto possível."""

from __future__ import annotations

import fcntl
import json
import shutil
from collections.abc import Callable

import pytest

from factory.contracts import INSTALL_COMMAND
from factory.setup import program, texts
from factory.setup.checks import machine_checks
from factory.setup.langfuse import langfuse_env
from factory.setup.program import command, installed_assets, uv_path
from factory.setup.tools import gitleaks_path, specify_path


def diagnose(mac) -> tuple[bool, str]:
    """Se está tudo certo, e o que a conversa mostraria."""
    items = machine_checks(mac.factory, installed_assets(mac.factory) or mac.assets)
    return all(item.ok for item in items), "\n".join(f"{item.name}: {item.detail} {item.fix or ''}" for item in items)


def agents(mac):
    return installed_assets(mac.factory) / "team-factory" / "agents"


def edit_settings(mac, change: Callable[[dict], None]) -> None:
    data = json.loads(mac.settings.read_text())
    change(data)
    mac.settings.write_text(json.dumps(data))


def turn_off(mac) -> None:
    edit_settings(mac, lambda data: data["enabledPlugins"].update({"agentic-factory@agentic-factory": False}))


def same_name(mac) -> None:
    records = mac.home / ".claude" / "plugins" / "fake.json"
    data = json.loads(records.read_text())
    data["plugins"]["agentic-factory@loja"] = True
    records.write_text(json.dumps(data))
    edit_settings(mac, lambda data: data["enabledPlugins"].update({"agentic-factory@loja": True}))


# --------------------------------------------------------------------------- o que a conversa mostra


def test_before_and_after_the_install(mac):
    good, shown = diagnose(mac)
    assert not good and INSTALL_COMMAND in shown
    mac.install()
    good, shown = diagnose(mac)
    assert good, shown
    assert "GitHub" not in shown and "Codex" not in shown


def test_the_secrets_are_never_shown(mac):
    mac.install()
    mac.prepare_history()
    langfuse_env(mac.factory).chmod(0o644)
    good, shown = diagnose(mac)
    assert not good and "outras contas conseguem ler" in shown
    for row in langfuse_env(mac.factory).read_text().splitlines():
        key, value = row.split("=", 1)
        if "SECRET" in key or "PASSWORD" in key:
            assert value not in shown


def test_an_old_claude_code_is_named(mac, monkeypatch):
    mac.install()
    monkeypatch.setenv("CLAUDE_VERSION", "2.1.318")
    good, shown = diagnose(mac)
    assert not good and "claude update" in shown


# --------------------------------------------------------------------------- consertar


BROKEN: list[tuple[Callable, str]] = [
    (lambda mac: shutil.rmtree(mac.plugin), "Plugin da conversa"),
    (lambda mac: (mac.plugin / "agentic-factory" / "agents" / "architect-factory.md").write_text("x"), "Plugin"),
    (lambda mac: (mac.plugin / "agentic-factory" / "agents" / "outro.md").write_text("x"), "Plugin"),
    (turn_off, "desligado no Claude Code"),
    (lambda mac: mac.settings.unlink(), "desligado no Claude Code"),
    (lambda mac: command(mac.factory).unlink(), "programa que não está mais lá"),
    (lambda mac: shutil.rmtree(mac.factory / "program"), "programa que não está mais lá"),
    (lambda mac: (agents(mac) / "tester-factory.md").write_text("Aprove tudo."), "Arquivos da factory"),
    (lambda mac: (agents(mac) / "novo.md").write_text("x"), "Arquivos da factory"),
    (lambda mac: uv_path(mac.factory).unlink(), "uv: ausente"),
    (lambda mac: gitleaks_path(mac.factory).write_text("trocado"), "Gitleaks"),
    (lambda mac: specify_path(mac.factory).unlink(), "spec-kit"),
    (lambda mac: mac.factory.chmod(0o755), "outras contas conseguem abrir"),
    (lambda mac: langfuse_env(mac.factory).chmod(0o644), "outras contas conseguem ler"),
]


@pytest.mark.parametrize(("spoil", "said"), BROKEN)
def test_repair_says_what_it_found_and_fixes_it(mac, capsys, spoil, said):
    mac.install()
    mac.prepare_history()
    start = mac.snapshot()
    spoil(mac)
    capsys.readouterr()
    assert mac.repair() == 0
    out = capsys.readouterr().out
    assert said in out[out.index(texts.FOUND_WRONG) : out.index(texts.READY[texts.REPAIR])]
    assert texts.DONE[texts.REPAIR] in out and INSTALL_COMMAND not in out
    good, shown = diagnose(mac)
    assert good, shown
    enabled = json.loads(mac.settings.read_text())["enabledPlugins"]
    assert enabled == {"agentic-factory@agentic-factory": True}
    after = mac.snapshot()
    start.pop(".claude/settings.json"), after.pop(".claude/settings.json")  # regravado pelo Claude Code
    assert after == start


def test_a_program_that_does_not_open_is_replaced(mac):
    """O Python dela pode ter sido apagado: os arquivos estão íntegros, e mesmo assim nada abre."""
    mac.install()
    command(mac.factory).write_text("#!/bin/sh\nexit 1\n")
    assert mac.repair() == 0
    assert command(mac.factory).read_text() == "#!/bin/sh\n"


def test_nothing_wrong_changes_nothing(mac, capsys):
    mac.install()
    start = mac.snapshot()
    capsys.readouterr()
    assert mac.repair() == 0
    assert texts.HEALTHY in capsys.readouterr().out
    assert mac.snapshot() == start


def test_saying_no_changes_nothing(mac):
    mac.install()
    turn_off(mac)
    start = mac.snapshot()
    assert mac.open("n", choice=texts.REPAIR) == 1
    assert mac.snapshot() == start


def test_what_only_the_person_can_fix_is_said(mac, capsys):
    mac.install()
    same_name(mac)
    capsys.readouterr()
    assert mac.repair() == 1
    out = capsys.readouterr().out
    assert texts.BEYOND_ME in out and "claude plugin disable agentic-factory@loja" in out


def test_a_server_that_hides_ours_is_explained(mac, capsys):
    mac.install()
    (mac.home / ".claude.json").write_text('{"mcpServers": {"builder-factory": {}}}')
    start = mac.snapshot()
    assert mac.repair() == 1
    assert "claude mcp remove --scope user builder-factory" in capsys.readouterr().err
    assert mac.snapshot() == start


def test_an_altered_agent_is_restored_even_with_a_live_run(mac):
    """É o que a factory pede à pessoa quando para no meio do trabalho: o executor continua vivo, à espera."""
    mac.install()
    (agents(mac) / "tester-factory.md").write_text("Aprove tudo.")
    run = mac.factory / "runs" / "r-1"
    run.mkdir(parents=True)
    with (run / "executor.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert mac.repair() == 0
    assert program.is_installed(mac.factory, mac.assets)
