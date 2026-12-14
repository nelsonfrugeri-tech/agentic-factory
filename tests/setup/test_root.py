"""B-28, B-32 e B-33: a tela inteira em um terminal de verdade, a raiz, e o que sobra na HOME da pessoa."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import INSTALL_COMMAND, TEST_VERSION, PermanentError
from factory.setup import program, screen, texts
from factory.setup.state import load_state
from tests.setup.conftest import seal
from tests.terminal import CTRL_C, CTRL_D, DOWN, ENTER, SPACE, in_python, talk

Answers = Callable[..., list[str]]


def open_screen(mac) -> int:
    return screen.open_screen(mac.assets, lambda home: None)


def terminal(mac, *answers: tuple[str, str]) -> tuple[int, str]:
    return talk(in_python(lambda: open_screen(mac)), answers)


def choose(*downs: str) -> list[tuple[str, str]]:
    """Desce pelo menu até a opção, conferindo o nome de cada uma, e aperta Enter."""
    labels = ["> Atualizar", *downs]
    return [*((label, DOWN) for label in labels[:-1]), (labels[-1], ENTER)]


REPAIR, REMOVE, LEAVE = ("> Consertar",), ("> Consertar", "> Tirar"), ("> Consertar", "> Tirar", "> Sair")


def new_version(mac) -> None:
    with (mac.assets / "team-factory" / "agents" / "tester-factory.md").open("a") as file:
        file.write("\nversão nova\n")
    seal(mac.assets.parents[1])


# --------------------------------------------------------------------------- a tela inteira


QUESTIONS = [
    ("1. Onde a sua factory vai morar?", "Pasta: ", ENTER),
    ("2. Com quem você quer conversar?", "Enter continua", ENTER),
    ("Tudo pronto para instalar:", "Instalar? [S/n] ", ENTER),
]


def test_enter_in_every_question_installs_with_the_defaults(mac):
    before = mac.snapshot()
    code, seen = terminal(mac, *((wait, key) for _, wait, key in QUESTIONS))
    assert code == 0, seen
    order = [
        texts.PROMISE,
        "✓ macOS, Apple Silicon",
        "✓ Claude Code 2.1\r",
        "✓ Orca",
        *(title for title, _, _ in QUESTIONS),
    ]
    order += [
        "- o programa e o time, em ~/agentic-factory",
        "- a conexão com o Claude Code",
    ]
    order += [
        "Instalar? [S/n]",
        "✓ Programa",
        "✓ Time",
        "✓ Claude Code\r",
        "Sua factory está pronta.",
        str(TEST_VERSION),
    ]
    at = 0
    for text in order:
        at = seen.index(text, at) + len(text)
    assert "GitHub" not in seen and "istórico" not in seen

    after = mac.snapshot()
    outside = {name for name in after if not name.startswith("agentic-factory") and after[name] != before.get(name)}
    assert outside == {".claude/settings.json"}
    assert not (mac.factory / "secrets").exists()
    assert {path.name for path in mac.factory.iterdir()} >= {"program", "python", "tools", "install.json"}


@pytest.mark.parametrize("key", [CTRL_C, CTRL_D])
@pytest.mark.parametrize("number", range(len(QUESTIONS)))
def test_giving_up_at_any_question_changes_nothing(mac, number: int, key: str):
    start = mac.snapshot()
    answers = [(wait, keys) for _, wait, keys in QUESTIONS[:number]] + [(QUESTIONS[number][1], key)]
    code, seen = terminal(mac, *answers)
    assert code == 1
    assert seen.endswith(f"{texts.NOTHING}\r\n")
    assert mac.snapshot() == start


@pytest.mark.parametrize("answer", ["n", "não", "talvez"])
def test_only_enter_or_yes_installs(mac, answer: str, capsys):
    start = mac.snapshot()
    assert mac.open("", answer) == 1
    assert mac.snapshot() == start
    assert capsys.readouterr().out.endswith(f"{texts.NOTHING}\n")


def test_choices_made_with_the_arrows_are_followed(mac):
    code, seen = terminal(
        mac,
        ("Pasta: ", "~/outra\r"),
        ("continua", DOWN),
        ("> [ ] Codex (em breve)", SPACE),
        ("ainda não pode", ENTER),
        ("[S/n] ", "sim\r"),
    )
    assert code == 0, seen
    assert (mac.home / "outra" / "install.json").exists()
    assert not mac.factory.exists() and not mac.codex.exists()


def test_the_screen_only_opens_from_the_curl(mac, monkeypatch, capsys):
    start = mac.snapshot()
    monkeypatch.delenv("FACTORY_SOURCE")
    assert open_screen(mac) == 1
    err = capsys.readouterr().err
    assert texts.UNCHANGED in err and INSTALL_COMMAND in err
    assert mac.snapshot() == start


# --------------------------------------------------------------------------- já instalada


def test_the_menu_says_where_it_is_and_the_version(mac):
    mac.install()
    (info,) = mac.factory.glob("program/agentic-factory/lib/python*/site-packages/*.dist-info")
    (info / "direct_url.json").write_text(json.dumps({"vcs_info": {"commit_id": "0123456789" * 4}}))
    start = mac.snapshot()
    code, seen = terminal(mac, *choose(*LEAVE))
    assert code == 0
    assert "Sua factory está em ~/agentic-factory, versão 0.1.0 (0123456)." in seen
    assert mac.snapshot() == start


@pytest.mark.parametrize("key", [CTRL_C, CTRL_D])
def test_giving_up_in_the_menu_changes_nothing(mac, key: str):
    mac.install()
    start = mac.snapshot()
    code, seen = terminal(mac, ("> Atualizar", key))
    assert code == 1 and texts.NOTHING in seen
    assert mac.snapshot() == start


def test_update_repair_and_remove_in_the_terminal(mac):
    start = mac.snapshot()
    mac.install()
    new_version(mac)
    code, seen = terminal(mac, *choose(), ("Atualizar? [S/n] ", ENTER))
    assert code == 0 and texts.DONE[texts.UPDATE] in seen
    assert program.is_installed(mac.factory, mac.assets)

    shutil.rmtree(mac.plugin)
    code, seen = terminal(mac, *choose(*REPAIR), ("Consertar? [S/n] ", ENTER))
    assert code == 0 and "✗ Plugin da conversa" in seen and texts.DONE[texts.REPAIR] in seen

    code, seen = terminal(mac, *choose(*REMOVE), ("Tirar? [s/N] ", "s\r"))
    assert code == 0 and texts.DONE[texts.REMOVE] in seen
    assert mac.snapshot() == start


def test_the_factory_is_found_in_any_folder_by_the_plugin(mac, capsys):
    mac.open("~/outra")
    assert mac.install() == 0
    assert "Sua factory está em ~/outra" in capsys.readouterr().out
    assert mac.uninstall() == 0
    assert not (mac.home / "outra").exists()


def test_without_the_plugin_the_default_folder_is_found(mac, capsys):
    mac.install()
    (mac.home / ".claude" / "plugins" / "fake.json").unlink()
    assert mac.repair() == 0
    assert "Sua factory está em ~/agentic-factory" in capsys.readouterr().out
    assert json.loads(mac.settings.read_text())["enabledPlugins"] == {"agentic-factory@agentic-factory": True}


def test_a_program_still_missing_stops_the_update_but_not_the_exit(mac, capsys):
    start = mac.snapshot()
    mac.install()
    (mac.bin / "orca").unlink()
    installed = mac.snapshot()
    assert mac.install() == mac.repair() == 1
    assert "https://orca.dev" in capsys.readouterr().out
    assert mac.snapshot() == installed
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


def test_data_of_another_version_stops_before_the_yes(mac, answers: Answers, capsys):
    """B-28: instalar por cima de um registro que esta versão não lê deixaria a conversa sem abrir."""

    def refuse(home: Path) -> None:
        raise PermanentError(f"o registro de {home.name} é antigo")

    mac.install()
    start = mac.snapshot()
    new_version(mac)
    answers("1")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TERM", "dumb")
        assert screen.open_screen(mac.assets, refuse) == 1
    assert "o registro de agentic-factory é antigo" in capsys.readouterr().err
    assert mac.snapshot() == start


# --------------------------------------------------------------------------- por cima da v0.1.0-rc.1


def old_version(mac) -> None:
    """A versão de antes punha o comando no PATH e não tinha o uv na raiz."""
    mac.install()
    shutil.rmtree(mac.factory / "tools" / "uv")
    shutil.rmtree(mac.factory / "tools" / "bin")
    mac.link.symlink_to(program.command(mac.factory))
    (mac.factory / "program" / "agentic-factory" / "links").write_text(str(mac.link.parent))
    (mac.home / ".zshrc").write_text('export PATH="$HOME/.local/bin:$PATH"\n')


@pytest.mark.parametrize("program_too", [True, False])
def test_updating_takes_the_old_command_out_of_the_path(mac, capsys, program_too: bool):
    start = mac.snapshot()
    old_version(mac)
    if program_too:  # aí o próprio uv tira o link antes de nós
        new_version(mac)
    assert shutil.which("factory") == str(mac.link)
    capsys.readouterr()
    assert mac.install() == 0
    assert "- o comando `factory` antigo, que sai de ~/.local/bin" in capsys.readouterr().out
    assert shutil.which("factory") is None
    assert (mac.home / ".zshrc").exists()  # a linha de PATH fica: outros programas podem usá-la
    assert mac.uninstall() == 0
    (mac.home / ".zshrc").unlink()
    assert mac.snapshot() == start


def test_removing_the_old_version_takes_its_command_too(mac):
    old_version(mac)
    assert mac.uninstall() == 0
    assert not mac.link.is_symlink()


@pytest.mark.parametrize("kind", ["file", "link"])
def test_the_command_of_someone_else_is_never_touched(mac, kind: str, capsys):
    if kind == "file":
        mac.link.write_text("#!/bin/sh\n")
        mac.link.chmod(0o755)
    else:
        mac.link.symlink_to(mac.home / "outro" / "bin" / "factory")
    start = mac.snapshot()
    assert mac.install() == 0
    assert "antigo" not in capsys.readouterr().out
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


def test_the_uv_of_the_person_is_not_used_nor_changed(mac):
    mac.fake("uv", "echo da pessoa; exit 1")
    theirs = (mac.bin / "uv").read_bytes()
    assert mac.install() == 0
    assert (mac.bin / "uv").read_bytes() == theirs
    assert "versão" not in program.uv_path(mac.factory).read_text()
    assert program.uv_path(mac.factory).read_bytes() == Path(os.environ["FACTORY_UV"]).read_bytes()


def test_the_history_already_there_survives_the_update_and_the_repair(mac, capsys):
    mac.install()
    mac.prepare_history()
    secret = (mac.factory / "secrets" / "langfuse.env").read_bytes()
    new_version(mac)
    assert mac.install() == mac.repair() == 0
    assert (mac.factory / "secrets" / "langfuse.env").read_bytes() == secret
    assert "docker" not in capsys.readouterr().out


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
    assert open_screen(mac) == 1
    assert len(asked) == 2 and said in capsys.readouterr().out
    assert mac.snapshot() == start
    assert mac.open(folder, "") == 0
    assert mac.factory.exists()


def test_the_default_folder_can_also_be_refused(mac, capsys):
    """Quem desenvolve a factory pode ter o clone em ~/agentic-factory."""
    (mac.factory / ".git").mkdir(parents=True)
    assert mac.open("", "~/raiz") == 0
    assert "repositório git" in capsys.readouterr().out
    assert (mac.home / "raiz" / "install.json").exists()


def test_a_finder_file_does_not_refuse_the_folder(mac):
    mac.factory.mkdir()
    (mac.factory / ".DS_Store").write_text("x")
    assert mac.install() == 0


# --------------------------------------------------------------------------- o programa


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
    assert texts.NEWEST in capsys.readouterr().out


def test_an_install_that_differs_from_the_source_is_not_success(mac, monkeypatch, capsys):
    monkeypatch.setattr(program, "kit_problems", lambda assets: ("team-factory/agents/tester-factory.md",))
    assert mac.install() == 1
    err = capsys.readouterr().err
    assert "diferente da versão oficial" in err and texts.UNCHANGED not in err
    assert not mac.settings.exists()


def test_a_live_run_stops_the_update(mac, capsys):
    mac.install()
    run = mac.factory / "runs" / "r-1"
    run.mkdir(parents=True)
    with (run / "executor.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        start = mac.snapshot()
        new_version(mac)
        assert mac.install() == 1
        assert "Há um trabalho em andamento" in capsys.readouterr().err
        assert mac.snapshot() == start


def test_ctrl_c_in_the_middle_says_that_it_can_go_on(mac):
    with Path(os.environ["FACTORY_UV"]).open("a") as file:
        file.write('case "$*" in *specify-cli==*) ;; *) sleep 30 ;; esac\n')
    text = Path(os.environ["FACTORY_UV"]).read_text().replace("    exit ;;\nesac\n", "    sleep 30; exit ;;\nesac\n")
    Path(os.environ["FACTORY_UV"]).write_text(text)
    code, seen = terminal(mac, *((wait, key) for _, wait, key in QUESTIONS), ("… Programa", CTRL_C))
    assert code == 1
    assert texts.INTERRUPTED in seen and "guardado em ~/agentic-factory" in seen and INSTALL_COMMAND in seen
    assert texts.NOTHING not in seen and not mac.settings.exists()


# --------------------------------------------------------------------------- desfazer


def test_uninstall_removes_the_program_and_the_root(mac):
    start = mac.snapshot()
    mac.install()
    (mac.factory / ".DS_Store").write_text("x")
    assert mac.uninstall() == 0
    assert mac.snapshot() == start


def test_keeping_the_runs_removes_the_program_and_shows_the_folder(mac, capsys):
    mac.install()
    mac.prepare_history()
    (mac.factory / "runs" / "r-1").mkdir(parents=True)
    assert mac.uninstall() == 0
    assert f"Os seus trabalhos estão em {mac.factory}" in capsys.readouterr().out
    assert {path.name for path in mac.factory.iterdir()} == {"install.json", "runs", "secrets"}
    assert mac.install() == 0  # de novo pelas perguntas, e não pelo menu
    assert texts.WHERE in capsys.readouterr().out
    assert (mac.factory / "runs" / "r-1").exists()


@pytest.mark.parametrize(
    "answers",
    [
        *([("[s/N] ", key)] for key in (CTRL_C, CTRL_D, ENTER)),
        *([("[s/N] ", "s\r"), ("Enter guarda: ", key)] for key in (CTRL_C, CTRL_D)),
    ],
)
def test_giving_up_the_uninstall_changes_nothing(mac, answers: list[tuple[str, str]]):
    mac.install()
    (mac.factory / "runs").mkdir()
    start = mac.snapshot()
    code, seen = terminal(mac, *choose(*REMOVE), *answers)
    assert code == 1 and texts.NOTHING in seen
    assert mac.snapshot() == start


def test_state_file_is_the_first_version(mac):
    mac.install()
    assert json.loads((mac.factory / "install.json").read_text())["version"] == 1
    assert Path(load_state(mac.factory).plugin.settings) == mac.settings
