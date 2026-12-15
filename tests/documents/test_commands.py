"""Os comandos do projeto saem só da tabela do plan.md (B-18), e a factory recusa o que ela não sabe rodar sem shell."""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.contracts import InvalidContractError, LimitKind, ScenarioKind
from factory.documents import command_scenarios, load_commands, program_limits
from factory.documents.commands import recorder_python

HEAD = "# Plano\n\n## Ambiente e verificação\n\n"
TABLE = "| Uso | Comando | Precisa de |\n|---|---|---|\n"


def plan(*rows: str, body: str | None = None) -> str:
    return HEAD + (body if body is not None else TABLE + "".join(f"{row}\n" for row in rows)) + "\n## Riscos\n"


def test_the_table_becomes_commands_in_order_with_programs_and_needs() -> None:
    found = load_commands(
        plan(
            "| install | `go mod download` | — |",
            "| test | `go test ./...` | go, make |",
            "| test | `go test -run TestPort ./net` | local_port |",
            "| check | `./scripts/lint --strict` | — |",
        )
    )
    assert found.install is not None and found.install.argv == ("go", "mod", "download")
    assert [item.argv for item in found.test] == [("go", "test", "./..."), ("go", "test", "-run", "TestPort", "./net")]
    assert found.test[1].needs == (LimitKind.LOCAL_PORT,)
    assert found.checks[0].argv == ("./scripts/lint", "--strict")
    assert found.programs == ("go", "make")  # arquivo do projeto não é programa do Mac


def test_none_means_no_command_and_is_not_an_error() -> None:
    found = load_commands(plan(body="Nenhum.\n"))
    assert (found.install, found.test, found.checks, found.programs) == (None, (), (), ())
    assert command_scenarios(found) == ()


def test_commands_become_code_scenarios_with_reserved_ids() -> None:
    found = load_commands(
        plan("| install | `uv sync` | — |", "| test | `uv run pytest -q` | — |", "| check | `x` | — |")
    )
    scenarios = command_scenarios(found)
    assert [s.id for s in scenarios] == ["CMD-install", "CMD-test-1", "CMD-check-1"]
    assert {s.kind for s in scenarios} == {ScenarioKind.COMMAND}
    assert scenarios[1].command == ("uv", "run", "pytest", "-q") and scenarios[1].expect_exit == 0


@pytest.mark.parametrize(
    ("row", "said"),
    [
        ("| test | `pytest && rm -rf x` | — |", "operador de shell"),
        ("| test | `pytest | tee log` | — |", "colunas"),  # o `|` parte a linha da tabela
        ("| test | `pytest > log` | — |", "operador de shell"),
        ("| test | `echo $HOME` | — |", "operador de shell"),
        ("| test | `pytest; ls` | — |", "operador de shell"),
        ("| test | `pytest &` | — |", "operador de shell"),
        ("| test | `PYTHONPATH=. pytest` | — |", "variável"),
        ("| test | `bash -c pytest` | — |", "não pode ser comando confirmado"),
        ("| test | `/usr/bin/python3 -m pytest` | — |", "caminho"),
        ("| test | `../fora/script` | — |", "caminho"),
        ("| test | pytest | — |", "crases"),
        ("| test | `pytest 'aberta` | — |", "aspas"),
        ("| run | `pytest` | — |", "o uso `run` não existe"),
        ("| test | `pytest` | /opt/bin/go |", "nome de programa"),
        ("| test | `pytest` | sh |", "nome de programa"),
    ],
)
def test_what_a_shell_would_interpret_is_refused_with_the_line(row: str, said: str) -> None:
    with pytest.raises(InvalidContractError, match=said):
        load_commands(plan(row))


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("# Plano\n\n## Outra\n", "a seção não existe"),
        (plan(body="| Comando | Uso |\n|---|---|\n| `x` | test |\n"), "colunas"),
        (plan(body=TABLE), "nenhum comando"),
        (plan("| install | `uv sync` | — |", "| install | `uv lock` | — |"), "mais de um `install`"),
    ],
)
def test_a_table_out_of_format_is_explained(text: str, said: str) -> None:
    with pytest.raises(InvalidContractError, match=said):
        load_commands(text)


def test_a_heading_inside_a_code_block_does_not_end_the_section() -> None:
    body = "```text\n## Riscos\n```\n\n" + TABLE + "| test | `pytest` | — |\n"
    assert load_commands(plan(body=body)).test[0].argv == ("pytest",)


def test_a_program_missing_or_out_of_reach_of_the_agents_is_a_program_limit(tmp_path: Path) -> None:
    found = load_commands(plan("| test | `go test ./...` | make, gcc |", "| check | `ruff check` | — |"))
    places = {"go": "/opt/homebrew/bin/go", "make": str(tmp_path / "home" / "bin" / "make"), "ruff": None}
    tools = tmp_path / "home" / "tools"
    places["gcc"] = str(tools / "gcc")
    limits = program_limits(found, reachable=(tools,), which=places.get, home=tmp_path / "home", system=lambda _: None)
    assert [item.kind for item in limits] == [LimitKind.PROGRAM, LimitKind.PROGRAM]
    missing, unreachable = sorted(limits, key=lambda item: "make" in item.detail, reverse=False)
    assert "`ruff` não está neste Mac" in missing.detail
    assert "`make` está em" in unreachable.detail and "/usr/local" in unreachable.detail
    system = {"make": "/usr/bin/make"}.get  # o agente acha o do sistema, que vem depois no PATH dele
    again = program_limits(found, reachable=(tools,), which=places.get, home=tmp_path / "home", system=system)
    assert [item.detail for item in again] == [missing.detail]


@pytest.mark.parametrize(("code", "chosen"), [(0, "novo"), (1, None)])
def test_the_recorder_gets_a_python_that_runs_it_or_the_plain_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, chosen: str | None
) -> None:
    """O `python3` do sistema do Mac é 3.9, e o gravador não roda nele: sem um 3.11 ao alcance, o registro não sai."""
    fake = tmp_path / "novo"
    fake.write_text(f"#!/bin/sh\nexit {code}\n")
    fake.chmod(0o755)
    monkeypatch.setattr("factory.documents.commands.shutil.which", lambda name, path=None: None)
    monkeypatch.setattr("factory.documents.commands.PYTHON_PLACES", (str(fake),))
    found = recorder_python.__wrapped__()  # sem o cache do processo
    assert found == (str(fake) if chosen else "python3")
