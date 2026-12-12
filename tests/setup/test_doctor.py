from __future__ import annotations

import pytest

from factory.setup import checks, installer
from factory.setup.checks import github_check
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


def test_doctor_finds_missing_registration(mac, capsys):
    mac.install()
    mac.codex.unlink()
    (mac.bin / "factory").unlink()
    capsys.readouterr()
    assert installer.doctor(mac.factory, mac.assets, None) == 1
    out = capsys.readouterr().out
    assert "falta o servidor `factory`" in out and "programa ausente" in out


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


def test_langfuse_is_optional(mac, monkeypatch, capsys):
    mac.install()
    installer.doctor(mac.factory, mac.assets, None)
    assert "preparado, mas parado" in capsys.readouterr().out
    monkeypatch.setattr(checks, "langfuse_running", lambda: True)
    installer.doctor(mac.factory, mac.assets, None)
    assert "no ar" in capsys.readouterr().out
