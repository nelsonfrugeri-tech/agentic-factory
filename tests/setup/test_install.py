"""O risco crítico: a configuração da pessoa não pode ser estragada.

O Codex está desligado na escolha; aqui ele é ligado para o código dele continuar provado. O plugin do Claude Code está
em test_plugin.py.
"""

from __future__ import annotations

import fcntl
import itertools
import json
import os
import signal
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import TransientError
from factory.setup import files, harnesses, installer, register, tools
from factory.setup.state import load_state

SETTINGS = """{
  "chaveDesconhecida": {"b": 1.0, "a": "ação", "z": [1,2 , 3]},
  "env": {"TOKEN": "segredo-da-pessoa"},
  "enabledPlugins": {"meu@loja": true}
}
"""
CODEX = """# comentário do topo
model = "x"   # no fim da linha

[mcp_servers.meu]   # meu servidor
command = 'x'
args = [ "1",  "2" ]
env = { TOKEN = "segredo-da-pessoa" }

[futuro."chave nova"]
valor = 1
# último comentário
"""


@pytest.fixture(autouse=True)
def codex_offered(monkeypatch):
    monkeypatch.setattr(harnesses, "OFFERED", frozenset({"claude-code", "codex"}))


@pytest.fixture
def configured(mac):
    mac.settings.write_text(SETTINGS)
    mac.settings.chmod(0o644)
    mac.codex.write_text(CODEX)
    mac.codex.chmod(0o600)
    return mac


def only_addition(before: str, after: str) -> str:
    """O trecho acrescentado. Falha se qualquer byte que existia mudou."""
    start = next((i for i, pair in enumerate(zip(before, after, strict=False)) if pair[0] != pair[1]), len(before))
    tail = len(before) - start
    assert before[start:] == (after[-tail:] if tail else "")
    return after[start : len(after) - tail]


def test_install_only_adds_what_was_shown(configured, capsys):
    assert configured.install() == 0
    shown = capsys.readouterr().out

    codex = configured.codex.read_text()
    command = str(configured.bin / "factory")
    assert tomllib.loads(codex)["mcp_servers"]["factory"] == {"command": command, "args": ["mcp"]}
    for row in filter(str.strip, only_addition(CODEX, codex).splitlines()):
        assert row.strip() in shown
    assert "segredo-da-pessoa" not in shown


def test_install_twice_then_uninstall_returns_to_the_start(configured):
    start = configured.snapshot()
    assert configured.install() == 0
    once = configured.snapshot()
    assert configured.install() == 0
    assert configured.snapshot() == once
    assert configured.uninstall() == 0
    assert configured.snapshot() == start


def test_without_any_file_returns_to_the_start(mac):
    mac.codex.parent.rmdir()
    start = mac.snapshot()
    assert mac.install() == 0
    assert mac.settings.exists() and mac.codex.exists()
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


@pytest.mark.parametrize(
    "text", ["", "a = 1", "a = 1\n\n\n", '[mcp_servers]\n[mcp_servers.x]\ncommand = "y"\n', "a = 1\r\n[t]\r\nb = 2\r\n"]
)
def test_codex_formats(mac, text):
    mac.codex.write_bytes(text.encode())
    assert mac.install() == 0
    assert mac.codex.read_bytes().startswith(text.encode())
    assert "factory" in tomllib.loads(mac.codex.read_bytes().decode())["mcp_servers"]
    assert mac.uninstall() == 0
    assert mac.codex.read_bytes() == text.encode()


def test_symbolic_links_stay_links(mac):
    dotfiles = mac.home / "dotfiles"
    dotfiles.mkdir()
    (dotfiles / "settings.json").write_text(SETTINGS)
    (dotfiles / "codex.toml").write_text(CODEX)
    mac.settings.symlink_to("../dotfiles/settings.json")
    mac.codex.symlink_to(dotfiles / "codex.toml")
    start = mac.snapshot()
    assert mac.install() == 0
    assert mac.settings.is_symlink() and mac.codex.is_symlink()
    assert "factory@agentic-factory" in json.loads((dotfiles / "settings.json").read_text())["enabledPlugins"]
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


def test_uninstall_keeps_later_edits(configured, capsys):
    configured.install()
    with configured.codex.open("a") as file:
        file.write('# nota nova\n[mcp_servers.novo]\ncommand = "z"\n')
    assert configured.uninstall() == 0
    assert configured.codex.read_text() == CODEX + '# nota nova\n[mcp_servers.novo]\ncommand = "z"\n'
    assert list((configured.factory / "backups").iterdir())
    assert "backups" in capsys.readouterr().out


def test_uninstall_handles_rewritten_codex_table(configured):
    configured.install()
    text = configured.codex.read_text() + 'startup_timeout_sec = 20\n\n[mcp_servers.factory.tools.x]\nmode = "a"\n'
    configured.codex.write_text(text + "\n# da pessoa\n[ultimo]\nb = 2\n")
    assert configured.uninstall() == 0
    assert configured.codex.read_text() == CODEX + "\n# da pessoa\n[ultimo]\nb = 2\n"


def test_uninstall_leaves_entry_the_person_changed(configured, capsys):
    configured.install()
    text = configured.codex.read_text().replace(str(configured.bin / "factory"), "/meu/factory")
    configured.codex.write_text(text)
    assert configured.uninstall() == 0
    assert configured.codex.read_text() == text
    assert "Deixei como está" in capsys.readouterr().out


def test_new_command_path_updates_entry_and_still_undoes(configured, monkeypatch):
    start = configured.snapshot()
    configured.install()
    other = configured.home.parent / "other"
    other.mkdir()
    (configured.bin / "factory").rename(other / "factory")
    monkeypatch.setenv("PATH", f"{other}:{os.environ['PATH']}")
    assert configured.install() == 0
    server = json.loads((configured.plugin / "factory" / ".mcp.json").read_text())["mcpServers"]["factory"]
    assert server["command"] == str(other / "factory")
    assert configured.codex.read_text().count("[mcp_servers.factory]") == 1
    assert configured.uninstall() == 0
    assert configured.snapshot() == start


@pytest.mark.parametrize(
    "codex",
    [
        "a = [1",
        'mcp_servers = { x = { command = "y" } }\n',
        '[mcp_servers.factory]\ncommand = "da-pessoa"\n',
    ],
)
def test_unsafe_config_is_refused_before_any_change(mac, codex, capsys):
    mac.codex.write_text(codex)
    start = mac.snapshot()
    assert mac.install() == 1
    assert mac.snapshot() == start
    assert "Parei" in capsys.readouterr().err


def test_read_only_and_hard_linked_files_are_refused(configured):
    configured.settings.chmod(0o444)
    start = configured.snapshot()
    assert configured.install("--yes", "--harness", "claude-code") == 1
    assert configured.snapshot() == start
    configured.settings.chmod(0o600)
    os.link(configured.settings, configured.home / "copia.json")
    start = configured.snapshot()
    assert configured.install("--yes", "--harness", "claude-code") == 1
    assert configured.snapshot() == start


def test_dry_run_changes_nothing(configured, capsys):
    start = configured.snapshot()
    assert configured.install("--dry-run") == 0
    assert configured.snapshot() == start
    out = capsys.readouterr().out
    assert "[mcp_servers.factory]" in out and "claude plugin install factory@agentic-factory --scope user" in out
    assert configured.uninstall("--dry-run") == 0
    assert configured.snapshot() == start


def test_harness_option_limits_the_change(configured):
    assert configured.install("--yes", "--harness", "codex") == 0
    assert configured.settings.read_text() == SETTINGS
    assert "mcp_servers.factory" in configured.codex.read_text()


def test_asks_for_each_harness(configured, answers: Callable[..., list[str]]):
    asked = answers("n", "s", "n", "s")
    assert installer.install(configured.factory, configured.assets, []) == 0
    assert ["Claude Code" in asked[0], "Codex" in asked[1]] == [True, True]
    assert configured.settings.read_text() == SETTINGS
    assert "mcp_servers.factory" in configured.codex.read_text()
    assert not (configured.factory / "secrets").exists()


def test_no_person_means_no_change(configured, answers: Callable[..., list[str]]):
    start = configured.snapshot()
    answers()
    assert installer.install(configured.factory, configured.assets, []) == 1
    answers("s", "s", "n", "n")
    assert installer.install(configured.factory, configured.assets, []) == 1
    assert configured.snapshot() == start


# --------------------------------------------------------------------------- falha no meio


def test_network_failure_stops_before_personal_files(configured, monkeypatch):
    def down(url: str) -> bytes:
        raise TransientError("sem rede")

    good = tools.fetch
    monkeypatch.setattr(tools, "fetch", down)
    assert configured.install() == 1
    assert configured.settings.read_text() == SETTINGS
    assert configured.codex.read_text() == CODEX
    monkeypatch.setattr(tools, "fetch", good)
    assert configured.install() == 0


def test_altered_download_is_refused(configured, monkeypatch, capsys):
    monkeypatch.setattr(tools, "fetch", lambda url: b"outro arquivo")
    assert configured.install() == 1
    assert not tools.gitleaks_path(configured.factory).exists()
    assert "SHA-256" in capsys.readouterr().err
    assert configured.settings.read_text() == SETTINGS


@pytest.mark.parametrize("moment", ["before_replace", "after_replace"])
def test_kill_at_any_write_leaves_whole_files_and_can_be_redone(configured, moment):
    """kill -9 em cada troca de arquivo, até a instalação terminar. Depois refaz, desfaz e confere o começo."""
    start = configured.snapshot()
    killed = 0
    for nth in itertools.count(1):
        child = os.fork()
        if child == 0:
            install_and_die(configured, moment, nth)
        _, status = os.waitpid(child, 0)
        killed += os.WIFSIGNALED(status)

        only_addition(CODEX, configured.codex.read_text())
        json.loads(configured.settings.read_text())
        tomllib.loads(configured.codex.read_text())

        assert configured.install() == 0
        assert configured.uninstall() == 0
        assert configured.snapshot() == start
        if not os.WIFSIGNALED(status):
            break

    assert killed > 10  # pasta, gitleaks, senhas, plugin, cópias, registro e o Codex


def install_and_die(mac, moment: str, nth: int) -> None:
    real = Path.replace
    count = 0

    def replace(self: Path, target: Path) -> Path:
        nonlocal count
        count += 1
        if count == nth and moment == "before_replace":
            os.kill(os.getpid(), signal.SIGKILL)
        result = real(self, target)
        if count == nth:
            os.kill(os.getpid(), signal.SIGKILL)
        return result

    Path.replace = replace  # type: ignore[method-assign]
    try:
        mac.install()
    finally:
        os._exit(0)


def test_file_changed_meanwhile_is_not_overwritten(configured, monkeypatch):
    real = register.replace_personal

    def slow(path: Path, before: bytes | None, after: bytes | None) -> None:
        if path == configured.codex:
            path.write_text('outro = "programa gravou"')
        real(path, before, after)

    monkeypatch.setattr(register, "replace_personal", slow)
    assert configured.install() == 1
    assert configured.codex.read_text() == 'outro = "programa gravou"'


def test_write_failure_keeps_old_file(tmp_path: Path, monkeypatch):
    path = tmp_path / "a"
    path.write_text("antes")

    def full(descriptor: int) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(files.os, "fsync", full)
    with pytest.raises(OSError, match="disco cheio"):
        files.write(path, b"depois")
    assert [item.read_text() for item in tmp_path.iterdir()] == ["antes"]


# --------------------------------------------------------------------------- pasta, segredos e runs


def test_home_is_private_and_secrets_are_not_shown(mac, capsys):
    mac.install()
    for path in [mac.factory, *mac.factory.rglob("*")]:
        if "tools" not in path.parts and not path.is_symlink():
            assert path.stat().st_mode & 0o077 == 0, path
    env = dict(row.split("=", 1) for row in (mac.factory / "secrets" / "langfuse.env").read_text().splitlines())
    assert all(env.values())
    assert len(env["ENCRYPTION_KEY"]) == 64
    output = capsys.readouterr()
    for key in ("ENCRYPTION_KEY", "LANGFUSE_SECRET_KEY", "POSTGRES_PASSWORD"):
        assert env[key] not in output.out + output.err
    assert "gho_SEGREDO" not in output.out + output.err
    before = (mac.factory / "secrets" / "langfuse.env").read_bytes()
    mac.install()
    assert (mac.factory / "secrets" / "langfuse.env").read_bytes() == before


def test_specify_is_isolated_and_pinned(mac):
    mac.install()
    assert any("specify-cli==1.4.9" in call for call in mac.calls if call.startswith("uv"))
    assert tools.specify_python(mac.factory).exists()
    assert not (mac.home / ".local").exists()


@pytest.mark.parametrize("bad", ["", "com espaco", "pessoal"])
def test_home_must_be_only_for_the_factory(mac, bad):
    folder = mac.home if not bad else mac.home / ("com espaco" if bad == "com espaco" else "projetos")
    folder.mkdir(exist_ok=True)
    (folder / "meu.txt").write_text("x")
    start = mac.snapshot()
    assert installer.install(folder, mac.assets, ["--yes"]) == 1
    assert mac.snapshot() == start


def test_other_factory_home_goes_to_the_server(mac):
    other = mac.home / "outra"
    assert installer.install(other, mac.assets, ["--yes"]) == 0
    server = json.loads((other / "claude-plugin" / "factory" / ".mcp.json").read_text())["mcpServers"]["factory"]
    assert server["env"] == {"FACTORY_HOME": str(other)}
    assert tomllib.loads(mac.codex.read_text())["mcp_servers"]["factory"]["env"] == {"FACTORY_HOME": str(other)}


def test_runs_leave_only_with_explicit_confirmation(mac, answers: Callable[..., list[str]]):
    def add_run() -> Path:
        run = mac.factory / "runs" / "r-1"
        run.mkdir(parents=True)
        (run / "log.txt").write_text("x")
        return run

    mac.install()
    run = add_run()
    assert mac.uninstall() == 0
    assert run.exists() and (mac.factory / "secrets" / "langfuse.env").exists()
    assert not mac.settings.exists()

    mac.install()
    answers("s", "")
    assert installer.uninstall(mac.factory, mac.assets, []) == 0
    assert run.exists()

    mac.install()
    answers("s", "apagar")
    assert installer.uninstall(mac.factory, mac.assets, []) == 0
    assert not mac.factory.exists()

    mac.install()
    add_run()
    assert mac.uninstall("--yes", "--delete-runs") == 0
    assert not mac.factory.exists()


def test_delivery_records_follow_the_runs(mac):
    """`deliveries/` diz qual foi a última versão boa: some só com os runs e nunca impede reinstalar."""
    record = mac.factory / "deliveries" / "OWNER__REPO.json"
    mac.install()
    record.parent.mkdir()
    record.write_text("{}")
    assert mac.uninstall() == 0
    assert record.read_text() == "{}"

    assert mac.install() == 0
    assert record.exists()
    assert mac.uninstall("--yes", "--delete-runs") == 0
    assert not mac.factory.exists()


def test_install_accepts_a_folder_with_only_delivery_records(mac):
    """Sobra de uma versão que não apagava esta pasta."""
    (mac.factory / "deliveries").mkdir(parents=True)
    assert mac.install() == 0


def test_uninstall_waits_for_a_live_run(mac):
    mac.install()
    run = mac.factory / "runs" / "r-1"
    run.mkdir(parents=True)
    with (run / "executor.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = mac.snapshot()
        assert mac.uninstall("--yes", "--delete-runs") == 1
        assert mac.snapshot() == before


def test_uninstall_keeps_edited_secret_file(mac):
    mac.install()
    path = mac.factory / "secrets" / "langfuse.env"
    path.write_text(path.read_text() + "MEU=1\n")
    assert mac.uninstall() == 0
    assert path.read_text().endswith("MEU=1\n")


def test_uninstall_without_install_does_nothing(mac):
    start = mac.snapshot()
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


def test_state_has_version_and_hashes(mac):
    mac.install()
    state = load_state(mac.factory)
    assert state is not None and state.version == 2
    assert set(state.files) == {"secrets/langfuse.env", "tools/gitleaks/8.30.1/gitleaks"}
    assert set(state.harnesses) == {"codex"}
    assert state.plugin is not None and state.plugin.backup is None


def test_not_macos_is_refused(mac, monkeypatch):
    monkeypatch.setattr("factory.setup.checks.platform.system", lambda: "Linux")
    start = mac.snapshot()
    assert mac.install() == 1
    assert mac.snapshot() == start


def test_temporary_environment_is_refused(mac, monkeypatch):
    cache = mac.home.parent / "archive-v0"
    cache.mkdir()
    (mac.bin / "factory").rename(cache / "factory")
    (mac.bin / "factory").symlink_to(cache / "factory")
    assert mac.install() == 1
    assert not mac.settings.exists()
