"""O ciclo inteiro em um projeto Python com uv e em um projeto Go com módulos, sem `factory.yml` (spec 004, B-18).

Reais: o executor, os verificadores, a tabela de pacotes, o download do Go pelo código, o `uv`, o `go` e o gravador.
Falso: o Claude Code. Os agentes falsos rodam exatamente as linhas que o pedido manda, e a conversa grava cada uma.
O tester-factory roda os comandos confirmados e os cenários; o código confere cada registro na conversa (B-19).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from factory_world import PLAN, World

from factory.contracts import RunState
from tests.git.git_samples import commit, git

TABLE = "| test | `python3 bin/lista ver` | — |\n"
RISK = (
    "### Riscos assumidos\n\n"
    "| ID | Tipo | Decisão | Quem decidiu | Data | Evidência contra | O que pode acontecer | Como conferir |\n"
    "|---|---|---|---|---|---|---|---|\n"
    "| R-01 | other | arquivo grande lido inteiro | pessoa | 2026-12-14 | nenhuma medida | lentidão | ler 3 itens |\n"
)
DATA = {"dados/itens.txt": "pão\nleite\ncafé\n"}


def needs(*names: str) -> None:
    for name in names:
        if shutil.which(name, path=os.defpath + ":/opt/homebrew/bin:/usr/local/bin") is None:
            pytest.skip(f"`{name}` não está neste Mac")


@pytest.fixture
def toolbox(programs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: None) -> Path:
    """O PATH do teste ganha só o `uv`, o `go` e um `python3` novo do Mac, numa pasta própria."""
    folder = tmp_path / "toolbox"
    folder.mkdir()
    for name in ("uv", "go", "gofmt", "python3"):  # `python3` está em "Precisa de": o do sistema é 3.9
        found = shutil.which(name, path="/opt/homebrew/bin:/usr/local/bin")
        if found:
            (folder / name).symlink_to(Path(found).resolve())
    monkeypatch.setenv("PATH", f"{folder}:{programs}")
    return folder


def plan(tmp: Path, rows: str, scenario_commands: dict[str, list[str]], refused_exit: int = 2) -> Path:
    """A feature de exemplo com outros comandos: a tabela do plano e o comando de cada cenário."""
    folder = tmp / "feature"
    shutil.copytree(PLAN, folder)
    text = (folder / "plan.md").read_text(encoding="utf-8")
    text = text.replace(TABLE, rows).replace("### Riscos assumidos\n\nNenhum.\n", RISK)
    (folder / "plan.md").write_text(text, encoding="utf-8")
    data = json.loads((folder / "scenarios.json").read_text(encoding="utf-8"))
    for item in data["scenarios"]:
        item["command"] = scenario_commands[item["id"]]
        if item["expect_exit"] == 2:  # `go run` sai com 1 quando o programa sai com outro código
            item["expect_exit"] = refused_exit
            item["expected"] = f"mensagem de recusa e saída {refused_exit}, sem ler o arquivo"
    (folder / "scenarios.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return folder


def cycle(world: World, test: str = "approve") -> None:
    """Plano aprovado até a branch `factory/<run>` pronta, com os dois aceites da pessoa."""
    world.confirm()
    run = world.work()
    assert run.state is RunState.REVIEW_GATE, world.verdicts()
    assert world.verdicts() == {"review": [("approve", None)], "test": [(test, None)], "security": [("approve", None)]}
    world.decide("aceitar")
    run = world.work()
    assert run.state is RunState.UAT_GATE
    (gate,) = world.person.open_decisions(run.run_id)
    assert "- CMD-install: passed, saiu com 0" in gate.context and "- CMD-test-1: passed, saiu com 0" in gate.context
    assert "- R-01: não aconteceu." in gate.context
    world.decide("aceitar")
    run = world.work()
    assert run.state is RunState.DELIVERED and run.shas is not None
    assert world.branches() == [run.branch, "main"]
    assert not (world.home / "cache" / run.run_id).exists()  # o cache do run sai com ele


def proved(world: World, *commands: str) -> None:
    """Cada comando confirmado aparece na conversa gravada do tester-factory, pelo gravador, com o argv exato."""
    (talk,) = [path for path in world.claude._folder.glob("*.jsonl") if "CMD-test-1" in path.read_text()]
    text = talk.read_text(encoding="utf-8")
    for command in commands:
        assert f"-- {command}" in text, command


# --------------------------------------------------------------------------- Python com uv

PYPROJECT = '[project]\nname = "lista"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = []\n'
LISTA_PY = """import sys
from pathlib import Path


def main(args: list[str]) -> int:
    if args[:1] != ["ver"] or any(".." in arg for arg in args):
        print("recusado", file=sys.stderr)
        return 2
    print(Path("dados/itens.txt").read_text(encoding="utf-8"), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
"""
TEST_PY = """import unittest

from lista import main


class Lista(unittest.TestCase):
    def test_refuses_a_path_out_of_the_data(self) -> None:
        self.assertEqual(main(["ver", "../segredo"]), 2)
"""
UV_ROWS = (
    "| install | `uv sync --offline` | — |\n"
    "| test | `uv run --offline python -m unittest` | python3 |\n"
    "| check | `uv run --offline python -m compileall -q lista.py` | — |\n"
)


def python_project(root: Path) -> None:
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    env = {**os.environ, "UV_CACHE_DIR": str(root.parent / "uv-cache"), "UV_PYTHON_PREFERENCE": "only-system"}
    subprocess.run(["uv", "lock", "--offline", "--quiet"], cwd=root, env=env, check=True)
    commit(root, {**DATA, "pyproject.toml": PYPROJECT, ".gitignore": ".venv/\n__pycache__/\n"})  # e o uv.lock
    assert "uv.lock" in git(root, "ls-files")


def python_files(folder: Path) -> None:
    (folder / "lista.py").write_text(LISTA_PY, encoding="utf-8")
    (folder / "test_lista.py").write_text(TEST_PY, encoding="utf-8")


def test_a_python_project_with_uv_goes_from_the_plan_to_the_branch(
    factory_home: Path, tmp_path: Path, toolbox: Path
) -> None:
    needs("uv")
    scenarios = {
        "S-01": ["uv", "run", "--offline", "python", "lista.py", "ver"],
        "S-02": ["uv", "run", "--offline", "python", "lista.py", "ver", "../segredo"],
    }
    world = World(tmp_path, factory_home, project=python_project, plan=plan(tmp_path, UV_ROWS, scenarios))
    world.cast.files = python_files
    world.cast.develop = ("uv sync --offline", "uv run --offline python -m unittest")
    cycle(world)
    proved(world, "uv sync --offline", "uv run --offline python -m unittest", "uv run --offline python lista.py ver")


# --------------------------------------------------------------------------- Go com módulos

GO_MOD = "module example.com/lista\n\ngo 1.22\n"
MAIN_GO = """package main

import (
\t"fmt"
\t"os"
\t"strings"
)

func run(args []string) int {
\tif len(args) == 0 || args[0] != "ver" {
\t\treturn 2
\t}
\tfor _, arg := range args {
\t\tif strings.Contains(arg, "..") {
\t\t\tfmt.Fprintln(os.Stderr, "recusado")
\t\t\treturn 2
\t\t}
\t}
\tdata, err := os.ReadFile("dados/itens.txt")
\tif err != nil {
\t\treturn 1
\t}
\tfmt.Print(string(data))
\treturn 0
}

func main() { os.Exit(run(os.Args[1:])) }
"""
MAIN_TEST_GO = """package main

import "testing"

func TestRefusesAPathOutOfTheData(t *testing.T) {
\tif run([]string{"ver", "../segredo"}) != 2 {
\t\tt.Fatal("leu fora da pasta de dados")
\t}
}
"""
GO_ROWS = "| install | `go mod download` | — |\n| test | `go test ./...` | — |\n| check | `go vet ./...` | — |\n"


def go_project(root: Path) -> None:
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    commit(root, {**DATA, "go.mod": GO_MOD})


def go_files(folder: Path) -> None:
    (folder / "main.go").write_text(MAIN_GO, encoding="utf-8")
    (folder / "main_test.go").write_text(MAIN_TEST_GO, encoding="utf-8")


def test_a_go_project_with_modules_goes_from_the_plan_to_the_branch(
    factory_home: Path, tmp_path: Path, toolbox: Path
) -> None:
    needs("go")
    scenarios = {"S-01": ["go", "run", ".", "ver"], "S-02": ["go", "run", ".", "ver", "../segredo"]}
    world = World(tmp_path, factory_home, project=go_project, plan=plan(tmp_path, GO_ROWS, scenarios, refused_exit=1))
    world.cast.files = go_files
    world.cast.develop = ("go test ./...",)
    # A factory ainda não confere idade, licença e falhas conhecidas de módulos Go: ressalva, e nunca aprovação.
    cycle(world, test="reservations")
    delivery = world.call("run_status")["data"]["delivery"]
    assert "a factory ainda não confere idade, licença e falhas conhecidas com `go`" in json.dumps(
        delivery, ensure_ascii=False
    )
    proved(world, "go mod download", "go test ./...", "go vet ./...", "go run . ver")
    # Os verificadores usaram o cache de módulos que o código baixou, só para leitura, e nunca o ~/go da pessoa.
    starts = [world.claude.prompts[step] for step in world.claude.opened if "/test/" in step]
    assert starts and "go mod download" in starts[0]
