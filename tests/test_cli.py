"""O comando `factory`: só liga as peças. Os servidores MCP rodam aqui como processos de verdade."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

import factory.mcp_server.agent
import factory.mcp_server.person
import factory.orchestrator
import factory.setup
from factory import wiring
from factory.adapters import SystemClock
from factory.assets import assets_dir
from factory.cli import main
from factory.contracts import INSTALL_COMMAND, AgentRole, PermanentError, Step, StepName, StepStatus
from factory.guards import TextRedactor
from factory.registry import open_executor_registry, open_person_registry
from factory.setup.langfuse import langfuse_env
from factory.setup.program import uv_path

HELLO = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
}


def run(argv: Sequence[str], stdin: str = "", cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv), input=stdin, cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True, timeout=60
    )


def make_run(home: Path) -> str:
    project = home.parent / "project"
    project.mkdir(exist_ok=True)
    registry = open_person_registry(home, SystemClock())
    saved = registry.save_project(project, "a" * 40)
    return registry.create_draft(saved.project_id, project, "001-x", "objetivo", "main").run_id


def open_step(home: Path) -> str:
    """Um run com a etapa do developer-factory aberta, como o executor deixa antes de abrir o agente."""
    run_id = make_run(home)
    step_id = f"{run_id}/build/1/1/main"
    registry = open_executor_registry(home, SystemClock())
    lease = registry.acquire(run_id)
    started = datetime(2026, 12, 12, tzinfo=UTC)
    registry.save_step(
        lease,
        Step(
            step_id, run_id, StepName.BUILD, AgentRole.DEVELOPER, 1, "a" * 40, 1, "main", StepStatus.RUNNING,
            "11111111-1111-4111-8111-111111111111", None, "claude-code", "opus", "high", False, started, None,
        ),
    )  # fmt: skip
    registry.release(lease)
    return step_id


# --------------------------------------------------------------------------- ajuda e entrada errada


def test_help_answers_without_loading_the_factory_and_says_it_is_internal() -> None:
    code = (
        "import sys\nfrom factory.cli import main\n"
        "try:\n    main(['--help'])\nexcept SystemExit: pass\n"
        "print('HEAVY', [m for m in ('mcp', 'yaml', 'pydantic', 'sqlite3', 'factory.setup') if m in sys.modules])"
    )
    shown = run([sys.executable, "-c", code]).stdout
    assert "Uso interno" in shown
    assert set(re.findall(r"^    (\S+)  ", shown, re.MULTILINE)) == {"setup", "mcp", "mcp-agent", "executor"}
    assert "HEAVY []" in shown


@pytest.mark.parametrize(
    "argv",
    [
        [],
        *([name] for name in ("outro", "install", "uninstall", "doctor", "home", "executor", "mcp-agent")),
        ["mcp", "sobra"],
        ["setup", "--yes"],
    ],
)
def test_wrong_usage_stops_before_doing_anything(argv: list[str], factory_home: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    assert stopped.value.code == 2
    assert not factory_home.exists()


# --------------------------------------------------------------------------- a tela e a raiz


def test_the_screen_opens_without_a_root_and_checks_the_old_data(
    factory_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACTORY_HOME", "relativo")  # quem escolhe a pasta é a pessoa, na tela
    seen: list[Any] = []
    monkeypatch.setattr(factory.setup, "open_screen", lambda *args: seen.append(args) or 7)
    assert main(["setup"]) == 7
    ((assets, check_data),) = seen
    assert assets == assets_dir()
    check_data(factory_home)  # sem registro, nada a recusar
    assert not factory_home.exists()
    factory_home.mkdir()
    with closing(sqlite3.connect(factory_home / "factory.db")) as old:
        old.executescript("CREATE TABLE runs (id); INSERT INTO runs VALUES (1); PRAGMA user_version = 1;")
    with pytest.raises(PermanentError, match="versão anterior"):
        check_data(factory_home)


def test_the_root_is_the_environment_or_where_the_program_is(
    factory_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, seen = tmp_path / "raiz", []
    monkeypatch.setattr(wiring, "serve_conversation", lambda home, assets: seen.append(home))
    monkeypatch.setattr(sys, "prefix", str(root / "program" / "agentic-factory"))
    assert main(["mcp"]) == 0
    monkeypatch.delenv("FACTORY_HOME")
    assert main(["mcp"]) == 0
    assert seen == [factory_home, root]
    assert os.environ["FACTORY_HOME"] == str(root)  # o executor herda


def test_the_uv_of_the_root_comes_first(factory_home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(wiring, "serve_conversation", lambda home, assets: None)
    for folder in (tmp_path, factory_home / "tools" / "uv"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "uv").write_text("#!/bin/sh\n")
        (folder / "uv").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert main(["mcp"]) == 0
    assert shutil.which("uv") == str(uv_path(factory_home))


def test_without_a_root_the_curl_is_shown(
    factory_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("FACTORY_HOME")
    for command in (["mcp"], ["mcp-agent", "r-1/x"], ["executor", "r-1"]):
        assert main(command) == 1
        out, err = capsys.readouterr()
        assert out == "" and INSTALL_COMMAND in err


@pytest.mark.parametrize("home", ["relativo/pasta", "/com espaco"])
def test_a_home_the_factory_cannot_use_is_refused(
    home: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FACTORY_HOME", home)
    assert main(["mcp"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "FACTORY_HOME" in err


@pytest.mark.parametrize("error", [PermanentError("falta o gh"), PermissionError("sem permissão")])
def test_expected_error_is_one_line_and_code_1(
    error: Exception, factory_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object) -> int:
        raise error

    monkeypatch.setattr(wiring, "serve_conversation", fail)
    assert main(["mcp"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"factory: {error}\n"


# --------------------------------------------------------------------------- servidores MCP


def test_person_server_speaks_only_the_protocol_on_stdout(factory_home: Path) -> None:
    ready = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    tools = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    status = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "run_status", "arguments": {}}}
    code = (
        "import json, subprocess, sys\n"
        "p = subprocess.Popen(sys.argv[2:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)\n"
        "for m in json.loads(sys.argv[1]):\n"
        "    p.stdin.write(json.dumps(m) + '\\n'); p.stdin.flush()\n"
        "    if 'id' in m: print(p.stdout.readline(), end='')\n"
        "p.stdin.close(); print(p.stdout.read(), end=''); sys.exit(p.wait(30))"
    )
    messages = json.dumps([HELLO, ready, tools, status])
    done = run([sys.executable, "-c", code, messages, *wiring.own_command("mcp")])
    assert done.returncode == 0, done.stderr
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2, 3]
    names = {tool["name"] for tool in replies[1]["result"]["tools"]}
    assert {"confirm_plan", "decide", "start_feature", "review_spec", "enable_history"} <= names
    assert "start_discovery" not in names
    assert replies[2]["result"]["structuredContent"]["error"]["code"] == "not_found"


def test_agent_server_offers_only_the_agent_tools(factory_home: Path) -> None:
    command, *args = [*wiring.own_command("mcp-agent"), open_step(factory_home)]

    async def names() -> set[str]:
        params = StdioServerParameters(command=command, args=args, env={"FACTORY_HOME": str(factory_home)})
        async with Client(params) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert anyio.run(names) == {"request_access", "access_status", "search_history", "finish_step"}


def test_agent_server_knows_its_project_and_never_loads_the_person_server(factory_home: Path) -> None:
    code = (
        "import sys\nimport factory.mcp_server.agent as agent\nfrom factory.cli import main\n"
        "def show(registry, history, project_id):\n"
        "    print(registry.step_id, project_id, 'factory.mcp_server.person' in sys.modules)\n"
        "agent.serve_agent = show\nsys.exit(main(sys.argv[1:]))"
    )
    step_id = open_step(factory_home)
    saved = open_executor_registry(factory_home, SystemClock()).get_run(step_id.split("/")[0])
    assert saved is not None
    assert run([sys.executable, "-c", code, "mcp-agent", step_id]).stdout == f"{step_id} {saved.project_id} False\n"


def test_agent_server_refuses_an_unknown_step_without_touching_stdout(factory_home: Path) -> None:
    done = run([*wiring.own_command("mcp-agent"), "r-nada/build/1/1/main"], json.dumps(HELLO) + "\n")
    assert (done.returncode, done.stdout) == (1, "")
    assert "Traceback" not in done.stderr
    assert "etapa desconhecida" in done.stderr


def test_code_in_the_working_folder_is_never_imported(factory_home: Path, tmp_path: Path) -> None:
    """O servidor do agente roda fora da proteção, na pasta em que o agente escreve."""
    folder = tmp_path / "worktree"
    for name in ("yaml", "json", "mcp", "factory"):
        (folder / name).mkdir(parents=True)
        (folder / name / "__init__.py").write_text(f"open({str(tmp_path / 'pwned')!r}, 'w')")
    step_id = open_step(factory_home)
    done = run(
        [*wiring.own_command("mcp-agent"), step_id], json.dumps(HELLO) + "\n", cwd=folder, PYTHONPATH=str(folder)
    )
    assert not (tmp_path / "pwned").exists()
    assert json.loads(done.stdout)["id"] == 1


# --------------------------------------------------------------------------- executor


def test_executor_refuses_an_unknown_run_and_creates_nothing(
    factory_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["executor", "../../fora"]) == 1
    out, err = capsys.readouterr()
    assert (out, "run desconhecido" in err) == ("", True)
    assert not (factory_home / "runs").exists()


def test_conversation_opens_the_executor_in_its_own_process_with_a_log(
    factory_home: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """O processo de verdade, pelo lançador de verdade. O run não existe, então ele sai sem chamar Orca ou GitHub."""
    factory_home.mkdir()
    launcher = factory.orchestrator.ProcessLauncher(factory_home, wiring.own_command("executor"), SystemClock())
    assert launcher.ensure_running("r-20261212-nenhum") is False
    log = factory_home / "runs" / "r-20261212-nenhum" / "logs" / "executor.log"
    assert log.read_text(encoding="utf-8") == "factory: run desconhecido: r-20261212-nenhum\n"
    assert log.stat().st_mode & 0o777 == 0o600
    assert capfd.readouterr() == ("", "")  # nada cai no stdout, que é do protocolo MCP


def test_executor_gets_the_real_parts_and_logs_the_failure_without_secrets(
    factory_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "valor-local-de-teste-123"
    langfuse_env(factory_home).parent.mkdir(parents=True)
    langfuse_env(factory_home).write_text(f"LANGFUSE_HOST=http://localhost:3000\nREDIS_AUTH={secret}\n")
    run_id = make_run(factory_home)

    def stop(ports: factory.orchestrator.Ports, given: str) -> None:
        assert given == run_id
        assert set(ports.verifiers) == {StepName.REVIEW, StepName.TEST, StepName.SECURITY}
        assert all(verifier.kind is name for name, verifier in ports.verifiers.items())
        assert set(ports.harnesses) == {"claude-code"}
        assert ports.redactor.redact(secret) != secret
        raise PermanentError(f"parou com {secret}")

    monkeypatch.setattr(factory.orchestrator, "run_executor", stop)
    assert main(["executor", run_id]) == 1
    log = factory_home / "runs" / run_id / "logs" / "executor.log"
    assert "parou com" in log.read_text()
    assert secret not in log.read_text()
    assert secret not in capsys.readouterr().err
    assert log.stat().st_mode & 0o777 == 0o600


# --------------------------------------------------------------------------- segredos


def test_orca_in_the_path_is_used_as_the_diagnosis_accepts_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = tmp_path / "orca"
    program.write_text(
        '#!/bin/sh\necho \'{"ok": true, "result": {"runtime": {"state": "ready", "reachable": true}}}\'\n'
    )
    program.chmod(0o755)
    monkeypatch.setattr("factory.adapters.orca.DEFAULT_EXECUTABLE", tmp_path / "ausente")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert not wiring.orca_cli().available()
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    assert wiring.orca_cli().available()


def test_every_generated_langfuse_value_is_hidden_and_the_addresses_are_not(tmp_path: Path) -> None:
    from factory.setup.langfuse import new_secrets

    env_file = tmp_path / "langfuse.env"
    env_file.write_bytes(new_secrets(assets_dir()))
    redactor = TextRedactor()
    wiring.learn_secrets(env_file, assets_dir(), redactor)
    template = (assets_dir() / "infra" / "langfuse" / ".env.example").read_text().splitlines()
    for row in env_file.read_text().splitlines():
        value = row.partition("=")[2]
        assert (value in redactor.redact(f"a {value} b")) == (row in template), row.partition("=")[0]


def test_without_langfuse_there_is_nothing_to_learn(tmp_path: Path) -> None:
    redactor = TextRedactor()
    wiring.learn_secrets(tmp_path / "ausente.env", assets_dir(), redactor)
    assert redactor.redact("texto comum") == "texto comum"


def test_wiring_and_setup_agree_on_where_the_langfuse_keys_live(tmp_path: Path) -> None:
    assert wiring.langfuse_keys(tmp_path) == langfuse_env(tmp_path)
