"""M-08 e M-11 a M-13: a raiz, o programa dentro dela, as perguntas e o cancelamento."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from factory.assets import INSTALL_COMMAND
from factory.setup import installer, program
from factory.setup.state import load_state
from tests.setup.conftest import seal
from tests.terminal import CTRL_C, CTRL_D, DOWN, ENTER, SPACE, in_python, talk

LOGIN = "gh auth login --hostname github.com --web --git-protocol https --scopes workflow"
NO_LOGIN = '[ "$2" = login ] && exit "${LOGIN_CODE:-0}"; exit 1'
Answers = Callable[..., list[str]]


@pytest.fixture
def without_login(mac):
    mac.fake("gh", NO_LOGIN)
    return mac


def ask_all(mac) -> int:
    """Como no `curl`: ninguém informou a raiz."""
    return installer.install(None, mac.assets, [])


def new_version(mac) -> None:
    with (mac.assets / "team-factory" / "agents" / "tester-factory.md").open("a") as file:
        file.write("\nversão nova\n")
    seal(mac.assets.parents[1])


# --------------------------------------------------------------------------- a tela inteira


QUESTIONS = [
    ("1. Onde instalar?", "Pasta: ", ENTER),
    ("2. Em quais harnesses?", "Enter continua", ENTER),
    ("3. Guardar o histórico dos agentes em um painel local?", "Enter escolhe", ENTER),
    ("4. Entrar no GitHub agora?", "Enter escolhe", ENTER),
    ("Resumo do que vou fazer", "Instalar? [S/n] ", ENTER),
]


def test_enter_in_every_question_installs_with_the_defaults(without_login):
    mac = without_login
    before = set(mac.snapshot())
    code, seen = talk(in_python(lambda: ask_all(mac)), [(wait, key) for _, wait, key in QUESTIONS])
    assert code == 0, seen
    places = [seen.index(title) for title, _, _ in QUESTIONS]
    assert places == sorted(places)
    assert seen.index("Instalar? [S/n]") < seen.index("[1/")
    assert not (mac.factory / "secrets").exists()  # histórico: agora não
    assert LOGIN in mac.calls  # GitHub: sim

    outside = {name for name in set(mac.snapshot()) - before if not name.startswith("agentic-factory")}
    assert outside == {".local/bin/factory", ".claude/settings.json"}
    assert os.readlink(mac.link) == str(program.command(mac.factory))
    assert {path.name for path in mac.factory.iterdir()} >= {"program", "python", "tools", "install.json"}


@pytest.mark.parametrize("key", [CTRL_C, CTRL_D])
@pytest.mark.parametrize("number", range(len(QUESTIONS)))
def test_giving_up_at_any_question_changes_nothing(without_login, number: int, key: str):
    mac = without_login
    start = mac.snapshot()
    answers = [(wait, keys) for _, wait, keys in QUESTIONS[:number]] + [(QUESTIONS[number][1], key)]
    code, seen = talk(in_python(lambda: ask_all(mac)), answers)
    assert code == 1
    assert seen.endswith("Nada foi mudado.\r\n")
    assert mac.snapshot() == start


@pytest.mark.parametrize("answer", ["n", "não", "talvez"])
def test_only_enter_or_yes_installs(mac, answers: Answers, answer: str, capsys):
    start = mac.snapshot()
    answers("", "", "", answer)
    assert ask_all(mac) == 1
    assert mac.snapshot() == start
    assert capsys.readouterr().out.endswith("Nada foi mudado.\n")


def test_choices_made_with_the_arrows_are_followed(without_login):
    mac = without_login
    answers = [
        ("Pasta: ", "~/outra\r"),
        ("continua", DOWN),
        ("> [ ] Codex", SPACE),
        ("ainda não pode", ENTER),
        ("painel local?", ""),
        ("escolhe", DOWN),
        ("> Sim", ENTER),
        ("GitHub agora?", ""),
        ("escolhe", DOWN),
        ("> Depois", ENTER),
        ("[S/n] ", "sim\r"),
    ]
    code, seen = talk(in_python(lambda: ask_all(mac)), answers)
    assert code == 0, seen
    assert (mac.home / "outra" / "secrets" / "langfuse.env").exists()
    assert LOGIN not in mac.calls and "gh auth login" in seen
    assert not mac.factory.exists() and not mac.codex.exists()


# --------------------------------------------------------------------------- a pasta


def repository(mac) -> str:
    (mac.home / "clone" / ".git").mkdir(parents=True)
    return "~/clone"


def inside_a_repository(mac) -> str:
    (mac.home / "clone" / ".git").mkdir(parents=True)
    return "~/clone/dentro/factory"


def project_with_tools(mac) -> str:
    (mac.home / "projeto" / "tools").mkdir(parents=True)
    (mac.home / "projeto" / "meu.py").write_text("x")
    return "~/projeto"


def link_to_the_cloud(mac) -> str:
    (mac.home / "Documents").mkdir()
    (mac.home / "atalho").symlink_to(mac.home / "Documents")
    return "~/atalho/factory"


def file(mac) -> str:
    (mac.home / "arquivo").write_text("x")
    return "~/arquivo"


def read_only(mac) -> str:
    (mac.home / "fechada").mkdir(mode=0o500)
    return "~/fechada/factory"


@pytest.mark.parametrize(
    ("bad", "said"),
    [
        (lambda mac: "~/com espaço", "sem espaço"),
        (lambda mac: "~/a;id", "caractere especial"),
        (lambda mac: "pasta", "caminho completo"),
        (lambda mac: "~", "pasta pessoal"),
        (lambda mac: "~/..", "pasta pessoal"),
        (lambda mac: "~/Documents/factory", "iCloud"),
        (lambda mac: "~/desktop", "iCloud"),
        (link_to_the_cloud, "iCloud"),
        (repository, "repositório git"),
        (inside_a_repository, "repositório git"),
        (project_with_tools, "não são da factory"),
        (file, "não é uma pasta"),
        (read_only, "não pode gravar"),
    ],
)
def test_a_refused_folder_says_why_and_asks_again(mac, answers: Answers, bad, said: str, capsys):
    folder = bad(mac)
    start = mac.snapshot()
    asked = answers(folder)
    assert ask_all(mac) == 1
    assert len(asked) == 2 and said in capsys.readouterr().out
    assert mac.snapshot() == start
    answers(folder, "", "", "", "")
    assert ask_all(mac) == 0
    assert mac.factory.exists()


def test_the_default_folder_can_also_be_refused(mac, answers: Answers, capsys):
    """Quem desenvolve a factory pode ter o clone em ~/agentic-factory."""
    (mac.factory / ".git").mkdir(parents=True)
    answers("", "~/raiz", "", "", "")
    assert ask_all(mac) == 0
    assert "repositório git" in capsys.readouterr().out
    assert (mac.home / "raiz" / "install.json").exists()


def test_a_finder_file_does_not_refuse_the_folder(mac):
    mac.factory.mkdir()
    (mac.factory / ".DS_Store").write_text("x")
    assert mac.install() == 0


def test_the_current_folder_is_the_default_and_the_only_one(mac, answers: Answers, capsys):
    answers("~/raiz", "", "", "")
    assert ask_all(mac) == 0
    assert "Enter aceita ~/agentic-factory" in capsys.readouterr().out
    start = mac.snapshot()
    answers("~/outra", "", "", "")
    assert ask_all(mac) == 0
    out = capsys.readouterr().out
    assert "Enter aceita ~/raiz" in out and "Nada a mudar" in out
    assert "A factory já está em ~/raiz. Para trocar, rode antes: factory uninstall" in out
    assert mac.install() == 1  # a mesma recusa com FACTORY_HOME em outra pasta
    assert mac.snapshot() == start


# --------------------------------------------------------------------------- o programa


@pytest.mark.parametrize("kind", ["file", "link"])
def test_another_factory_command_stops_before_the_questions(mac, answers: Answers, kind: str, capsys):
    other = mac.home / ".local" / "bin" / "factory"
    if kind == "file":
        other.write_text("#!/bin/sh\n")
        other.chmod(0o755)
    else:
        other.symlink_to(mac.home / "uv" / "tools" / "agentic-factory" / "bin" / "factory")
    start, asked = mac.snapshot(), answers()
    assert ask_all(mac) == 1
    assert asked == [] and str(other) in capsys.readouterr().err
    assert mac.snapshot() == start


def test_update_replaces_only_the_program(mac, capsys):
    mac.install()
    state, calls = load_state(mac.factory), len(mac.calls)
    new_version(mac)
    assert mac.install() == 0
    agents = program.installed_assets(mac.factory) / "team-factory" / "agents"
    assert "versão nova" in (agents / "tester-factory.md").read_text()
    changed = [call for call in mac.calls[calls:] if call.startswith("uv tool install")]
    assert len(changed) == 1 and changed[0].endswith(os.environ["FACTORY_SOURCE"])
    assert load_state(mac.factory) == state
    capsys.readouterr()
    assert mac.install() == 0
    assert "Nada a mudar" in capsys.readouterr().out


def altered(mac) -> None:
    (program.installed_assets(mac.factory) / "team-factory" / "agents" / "novo.md").write_text("x")


@pytest.mark.parametrize(
    "spoil", [altered, lambda mac: mac.link.unlink(), lambda mac: shutil.rmtree(mac.factory / "program")]
)
def test_the_same_command_repairs_the_program(mac, spoil: Callable[[object], None]):
    mac.install()
    start = mac.snapshot()
    spoil(mac)
    assert mac.install() == 0
    assert mac.snapshot() == start


def test_an_install_that_differs_from_the_source_is_not_success(mac, monkeypatch, capsys):
    monkeypatch.setattr(program, "kit_problems", lambda assets: ("team-factory/agents/tester-factory.md",))
    assert mac.install() == 1
    assert "diferente da versão oficial" in capsys.readouterr().err
    assert not mac.settings.exists()


def test_a_live_run_stops_the_update_but_not_the_own_delivery(mac, monkeypatch, capsys):
    mac.install()
    run = mac.factory / "runs" / "r-1"
    run.mkdir(parents=True)
    with (run / "executor.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        start = mac.snapshot()
        new_version(mac)
        assert mac.install() == 1
        assert "Termine ou cancele" in capsys.readouterr().err
        assert mac.snapshot() == start
        monkeypatch.delenv("FACTORY_SOURCE")  # na entrega, o uv já trocou o programa
        shutil.rmtree(mac.plugin)
        assert mac.install() == 0
        assert mac.plugin.exists()


def test_without_source_and_without_program_the_command_is_shown(mac, monkeypatch, capsys):
    monkeypatch.delenv("FACTORY_SOURCE")
    start = mac.snapshot()
    assert mac.install() == 1
    assert INSTALL_COMMAND in capsys.readouterr().err
    assert mac.snapshot() == start


def test_the_terminal_path_is_changed_only_when_needed(mac, monkeypatch, capsys):
    mac.install()
    assert "uv tool update-shell" not in mac.calls
    monkeypatch.setenv("PATH", f"{mac.bin}:/usr/bin:/bin")
    assert mac.install() == 0
    assert mac.calls.count("uv tool update-shell") == 1
    assert "Essa linha continua se você tirar a factory" in capsys.readouterr().out


# --------------------------------------------------------------------------- GitHub


def test_with_login_nothing_is_asked(mac, answers: Answers, capsys):
    answers("", "", "", "")
    assert ask_all(mac) == 0
    assert "Entrar no GitHub" not in capsys.readouterr().out
    assert not any("auth login" in call for call in mac.calls)


def test_a_failed_login_does_not_undo_the_install(without_login, answers: Answers, monkeypatch, capsys):
    monkeypatch.setenv("LOGIN_CODE", "1")
    answers("", "", "", "", "")
    assert ask_all(without_login) == 0
    assert without_login.calls.index(LOGIN) > max(
        at
        for at, call in enumerate(without_login.calls)
        if call.startswith(("uv tool install", "claude plugin install"))
    )
    assert "gh auth login -h github.com -s workflow" in capsys.readouterr().out
    assert load_state(without_login.factory).plugin is not None


def test_giving_up_the_login_keeps_the_install(mac):
    mac.fake("gh", '[ "$2" = login ] && echo "abra o navegador" && exec sleep 30; exit 1')
    answers = [(wait, key) for _, wait, key in QUESTIONS] + [("abra o navegador", CTRL_C)]
    code, seen = talk(in_python(lambda: ask_all(mac)), answers)
    assert code == 0
    assert "Pronto." in seen and "gh auth login -h github.com -s workflow" in seen


# --------------------------------------------------------------------------- desfazer


def test_uninstall_removes_the_program_and_the_root(mac):
    start = mac.snapshot()
    mac.install()
    (mac.factory / ".DS_Store").write_text("x")
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


def test_keeping_the_runs_removes_the_program_and_shows_the_folder(mac, capsys):
    mac.install()
    (mac.factory / "runs" / "r-1").mkdir(parents=True)
    assert mac.uninstall() == 0
    assert f"continuam em {mac.factory}" in capsys.readouterr().out
    assert not mac.link.is_symlink()
    assert {path.name for path in mac.factory.iterdir()} == {"install.json", "runs", "secrets"}
    assert mac.install() == 0
    assert (mac.factory / "runs" / "r-1").exists()


def test_the_command_of_someone_else_is_not_removed(mac):
    mac.install()
    mac.link.unlink()
    mac.link.symlink_to(mac.home / "outro" / "factory")
    assert mac.uninstall() == 0
    assert mac.link.is_symlink()


@pytest.mark.parametrize("key", [CTRL_C, CTRL_D, ENTER])
def test_giving_up_the_uninstall_changes_nothing(mac, key: str):
    mac.install()
    start = mac.snapshot()
    run = in_python(lambda: installer.uninstall(mac.factory, mac.assets, []))
    code, seen = talk(run, [("[s/N] ", key)])
    assert code == 1 and "Nada foi mudado." in seen
    assert mac.snapshot() == start


def test_state_file_is_the_first_version(mac):
    mac.install()
    assert json.loads((mac.factory / "install.json").read_text())["version"] == 1
    assert Path(load_state(mac.factory).plugin.settings) == mac.settings
