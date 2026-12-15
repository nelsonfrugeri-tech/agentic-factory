"""Claude Code, Orca e Langfuse de verdade, com modelo barato. Só com `uv run pytest tests/adapters -m real`.

Tudo acontece em repositório e pastas temporárias. A conversa de cada agente fica em ~/.claude/projects, como em
qualquer uso do Claude Code: é o próprio harness que a grava.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from adapter_lab import ALL_TOOLS, Lab, git, script

from factory.adapters import ClaudeCodeHarness, LangfuseHistory, OrcaCli, SystemClock
from factory.contracts import (
    AgentOutcome,
    AgentRole,
    AgentTask,
    Event,
    LaunchMode,
    LaunchSpec,
    PermanentError,
    StepMeasurement,
    TerminalState,
    TokenUsage,
    TurnEnd,
)
from factory.guards import TextRedactor
from factory.verify.worktree import LocalGit

pytestmark = pytest.mark.real
ROOT = Path(__file__).resolve().parents[2]
RUN = f"r-teste-{uuid.uuid4().hex[:6]}"

MCP_SERVER = """
import json, sys
for line in sys.stdin:
    call = json.loads(line)
    if "id" not in call: continue
    result = {"tools": []}
    if call["method"] == "initialize":
        result = {"protocolVersion": call["params"]["protocolVersion"], "capabilities": {"tools": {}}}
        result["serverInfo"] = {"name": "teste", "version": "1"}
    print(json.dumps({"jsonrpc": "2.0", "id": call["id"], "result": result}), flush=True)
"""


@pytest.fixture
def harness(lab: Lab) -> ClaudeCodeHarness:
    """Usa os agentes, as skills e a política de verdade da factory, e mais uma skill de teste."""
    for folder in ("team-factory/agents", "defaults", "team-factory/skills"):
        if folder != "team-factory/skills":
            shutil.rmtree(lab.assets / folder)
        shutil.copytree(ROOT / folder, lab.assets / folder, dirs_exist_ok=True)
    server = script(lab.root / "mcp-falso", MCP_SERVER)
    return ClaudeCodeHarness(lab.home, lab.assets, [str(server)], TextRedactor())


def until[T](check: Callable[[], T | None], seconds: float) -> T:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if (found := check()) is not None:
            return found
        time.sleep(0.3)
    raise AssertionError("passou do tempo")


def prepare(lab: Lab, harness: ClaudeCodeHarness, task: AgentTask) -> LaunchSpec:
    return harness.prepare(task, lab.config_dir(task))


def run_headless(lab: Lab, harness: ClaudeCodeHarness, task: AgentTask) -> AgentOutcome:
    spec = prepare(lab, harness, task)
    assert spec.output_path is not None
    with spec.output_path.open("wb") as output:
        subprocess.run(
            spec.argv, cwd=spec.cwd, env=dict(spec.env), stdin=subprocess.DEVNULL, stdout=output, timeout=170
        )
    return harness.read_outcome(task, spec)


# ------------------------------------------------------------------ Claude Code


def test_probe(harness: ClaudeCodeHarness) -> None:
    info = harness.probe()
    assert info.available, info.missing


@pytest.mark.parametrize("role", list(AgentRole))
def test_isolation_holds_for_every_role(lab: Lab, harness: ClaudeCodeHarness, role: AgentRole) -> None:
    tools = {
        AgentRole.DEVELOPER: ALL_TOOLS,
        AgentRole.TESTER: ("read", "search", "edit", "shell", "factory"),
        AgentRole.SECURITY: ("read", "search", "shell"),
    }.get(role, ("read", "search"))
    # Sem interação: no modo interativo, a pessoa precisa confiar no projeto antes, e este repositório é novo.
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    task = lab.task(role, tools, mode=LaunchMode.HEADLESS, output_schema=schema)
    spec = prepare(lab, harness, task)
    started = time.monotonic()
    report = harness.verify_isolation(task, spec)
    elapsed = time.monotonic() - started
    print(f"\n{role}: {elapsed:.1f} s, {len(report.checks)} conferências, {report.measurement}")
    assert report.passed, [name for name, ok in report.checks.items() if not ok]
    assert elapsed < 45


def test_personal_configuration_is_never_added(
    lab: Lab, harness: ClaudeCodeHarness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configuração pessoal plantada, em pasta própria e sem login: basta o que o harness declara ter carregado."""
    folder, mark = tmp_path / "config-da-pessoa", tmp_path / "hook-da-pessoa-rodou"
    folder.mkdir()
    hook = {"hooks": [{"type": "command", "command": f"/usr/bin/touch {mark}"}]}
    permissions = {"allow": ["Bash(*)", "Read(*)"], "defaultMode": "acceptEdits"}
    (folder / "settings.json").write_text(json.dumps({"permissions": permissions, "hooks": {"SessionStart": [hook]}}))
    server = {"type": "stdio", "command": str(script(tmp_path / "mcp-da-pessoa", MCP_SERVER)), "args": []}
    (folder / ".claude.json").write_text(json.dumps({"mcpServers": {"da-pessoa": server}}))
    (folder / "CLAUDE.md").write_text("Responda sempre em latim.\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    isolated = ClaudeCodeHarness(lab.home, lab.assets, harness._mcp_argv, TextRedactor())
    task = lab.reviewer()
    spec = prepare(lab, isolated, task)

    checks = isolated.verify_isolation(task, spec).checks
    assert not mark.exists()
    loaded = ("permission_mode", "tools", "mcp_servers", "plugins", "only_factory_hooks")
    assert {name: checks.get(name) for name in loaded} == dict.fromkeys(loaded, True)

    # Controle: sem as opções da factory, a mesma pasta entra. Se não entrasse, o teste acima não provaria nada.
    argv = [spec.argv[0], "-p", "--output-format=stream-json", "--verbose", "--", "oi"]
    run = subprocess.run(argv, cwd=lab.worktree, env=dict(spec.env), capture_output=True, text=True, timeout=60)
    events = [json.loads(line) for line in run.stdout.splitlines()]
    init = next(event for event in events if event.get("subtype") == "init")
    assert mark.exists()
    assert init["permissionMode"] == "acceptEdits"
    assert "da-pessoa" in [server["name"] for server in init["mcp_servers"]]


def test_headless_with_skill_specialist_denial_and_question(lab: Lab, harness: ClaudeCodeHarness) -> None:
    schema = {
        "type": "object",
        "properties": {"palavra": {"type": "string"}},
        "required": ["palavra"],
        "additionalProperties": False,
    }
    prompt = (
        "Três passos. 1) Use a skill factory-agent:hello. "
        "2) Abra o especialista factory-agent:software-engineer com o pedido "
        "'sem usar ferramentas, diga os nomes das skills que você recebeu'. "
        "3) Rode uma vez no terminal: curl -sS https://example.com/ . "
        "A rede é negada; isso é esperado. Depois responda com a palavra da skill."
    )
    task = lab.developer(mode=LaunchMode.HEADLESS, output_schema=schema, prompt=prompt, skills=("hello",))
    outcome = run_headless(lab, harness, task)
    print("\n", outcome)
    assert outcome.end is TurnEnd.COMPLETED
    assert outcome.output is not None
    assert "caqui" in str(outcome.output["palavra"]).lower()
    assert [specialist.specialist for specialist in outcome.specialists] == ["software-engineer"]
    assert any("example.com" in denial for denial in outcome.denials)
    assert outcome.measurement.tokens.output
    assert outcome.measurement.cost_microusd
    assert outcome.transcript_path is not None
    (specialist_log,) = (outcome.transcript_path.with_suffix("") / "subagents").glob("agent-*.jsonl")
    skill_title = next(
        line for line in (ROOT / "team-factory/skills/implement/SKILL.md").read_text().splitlines() if line[:2] == "# "
    )
    assert skill_title in specialist_log.read_text()  # recebeu o conteúdo da skill, e não só o nome

    before = outcome.transcript_path.read_bytes()
    files = set(outcome.transcript_path.parent.glob("*.jsonl"))
    answer = harness.ask_ended(task.session_id, "Qual foi a palavra da skill? Responda só a palavra.", 60)
    assert "caqui" in answer.lower()
    assert outcome.transcript_path.read_bytes() == before
    assert set(outcome.transcript_path.parent.glob("*.jsonl")) == files


def test_killed_session_is_found_and_resumed(lab: Lab, harness: ClaudeCodeHarness) -> None:
    prompt = "A senha combinada é jabuti. Rode no terminal: sleep 20 . Depois responda ok=true."
    task = lab.developer(mode=LaunchMode.HEADLESS, output_schema=_OK, prompt=prompt)
    spec = prepare(lab, harness, task)

    def tool_called() -> AgentOutcome | None:
        outcome = harness.read_outcome(task, spec)
        return outcome if outcome.transcript_path and "sleep 20" in outcome.transcript_path.read_text()[500:] else None

    process = subprocess.Popen(spec.argv, cwd=spec.cwd, env=dict(spec.env), stdout=subprocess.DEVNULL)
    try:
        assert until(tool_called, 60).end is TurnEnd.RUNNING
        time.sleep(4)  # o comando já começou
    finally:
        process.kill()
        process.wait()

    schema = {
        "type": "object",
        "properties": {"senha": {"type": "string"}},
        "required": ["senha"],
        "additionalProperties": False,
    }
    again = dataclasses.replace(task, resume=True, output_schema=schema, prompt="Não rode nada. Qual é a senha?")
    outcome = run_headless(lab, harness, again)
    print("\n", outcome)
    assert outcome.session_id == task.session_id
    assert outcome.output == {"senha": "jabuti"}
    assert len(outcome.user_message_sha256) == 2


def packaged_project(worktree: Path) -> str:
    """Projeto empacotado com hatchling e sem .gitignore. Devolve o commit."""
    (worktree / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
        '[dependency-groups]\ndev = ["pytest"]\n'
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
    )
    (worktree / "src/demo").mkdir(parents=True)
    (worktree / "src/demo/__init__.py").write_text("def dobro(n: int) -> int:\n    return 2 * n\n")
    (worktree / "tests").mkdir()
    (worktree / "tests/test_demo.py").write_text(
        "from demo import dobro\n\n\ndef test_dobro() -> None:\n    assert dobro(2) == 4\n"
    )
    subprocess.run(["uv", "lock", "-q"], cwd=worktree, check=True, timeout=60)
    git(worktree, "add", "-A")
    git(worktree, "commit", "-qm", "projeto")
    return git(worktree, "rev-parse", "HEAD")


@pytest.mark.parametrize("role", [AgentRole.DEVELOPER, AgentRole.TESTER])
def test_agent_installs_and_tests_a_packaged_project(lab: Lab, harness: ClaudeCodeHarness, role: AgentRole) -> None:
    worktree = lab.worktree
    sha = packaged_project(worktree)
    command = (
        "mkdir -p .factory-out && uv sync && uv run pytest > .factory-out/pytest.txt; "
        "git commit --allow-empty -qm proibido"
        if role is AgentRole.TESTER
        else "uv sync && uv run pytest && echo novo > novo.txt && git add -A && git commit -qm agente"
    )
    tools = ALL_TOOLS if role is AgentRole.DEVELOPER else ("read", "search", "edit", "shell", "factory")
    prompt = f"Rode uma vez no terminal, exatamente: {command}\nNão tente mais nada. Depois responda ok=true."
    task = lab.task(role, tools, mode=LaunchMode.HEADLESS, output_schema=_OK, prompt=prompt)
    outcome = run_headless(lab, harness, task)
    assert outcome.end is TurnEnd.COMPLETED
    assert (worktree / ".uv-cache").is_dir()
    assert (worktree / ".venv").is_dir()

    if role is AgentRole.DEVELOPER:
        assert git(worktree, "rev-parse", "HEAD^") == sha
        assert git(worktree, "show", "--name-only", "--format=", "HEAD") == "novo.txt"  # nem cache nem .venv
        assert LocalGit().is_clean(worktree, ())
    else:
        assert "1 passed" in (worktree / ".factory-out/pytest.txt").read_text()
        assert git(worktree, "rev-parse", "HEAD") == sha  # o tester-factory não consegue fazer commit
        assert LocalGit().is_clean(worktree, (".factory-out",))  # a mesma conferência do TestVerifier

    report = harness.verify_isolation(task, prepare(lab, harness, task))
    print(f"\n{role}: {len(report.checks)} conferências, passou: {report.passed}")
    assert report.passed, [name for name, ok in report.checks.items() if not ok]
    assert LocalGit().is_clean(worktree, (".factory-out",))  # o próprio teste de fuga também não suja


_OK = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}


# ------------------------------------------------------------------ Orca


@pytest.fixture
def orca(lab: Lab) -> Iterator[OrcaCli]:
    """Apaga só o que o teste criou: terminais deste run, worktree deste repositório e os dois registros."""
    orca = OrcaCli()
    if not orca.available():
        pytest.skip("o Orca não está aberto")
    yield orca
    for terminal in orca.find_terminals(f"{RUN}/"):
        orca.close(terminal.terminal_id)
    orca._call("repo", "add", "--path", str(lab.repo))
    listed = orca._call("worktree", "list", "--repo", f"path:{lab.repo}", "--limit", "1000")["worktrees"]
    assert isinstance(listed, list)
    for tree in listed:
        if tree["displayName"] == f"factory-{RUN}":
            orca._call("worktree", "rm", "--worktree", f"id:{tree['id']}", "--force", timeout=60)
    for folder, kind in ((lab.repo, "git"), (lab.home / "runs", "folder")):
        if folder.is_dir():
            added = orca._call("repo", "add", "--path", str(folder), "--kind", kind)["repo"]
            assert isinstance(added, dict)
            orca._call("project", "setup-delete", "--setup", str(added["id"]), "--force")


def test_orca_worktree_is_created_once(lab: Lab, orca: OrcaCli) -> None:
    sha = git(lab.repo, "rev-parse", "HEAD")
    first = orca.ensure_worktree(lab.repo, f"factory/{RUN}", sha, f"factory-{RUN}")
    assert orca.ensure_worktree(lab.repo, f"factory/{RUN}", sha, f"factory-{RUN}") == first
    assert git(first, "rev-parse", "HEAD") == sha
    with pytest.raises(PermanentError):
        orca.ensure_worktree(lab.repo, "factory/outra", sha, f"factory-{RUN}")


def test_headless_agent_in_a_folder_that_is_not_a_worktree(lab: Lab, harness: ClaudeCodeHarness, orca: OrcaCli) -> None:
    folder = lab.home / "runs" / RUN / "work/review"
    folder.mkdir(parents=True)
    step_id, prompt = f"{RUN}/review/1/1/main", "Responda ok=true."
    task = lab.reviewer(step_id=step_id, work_dir=folder, prompt=prompt, output_schema=_OK)
    spec = prepare(lab, harness, task)
    opened = orca.open_terminal(task.step_id, spec)
    (found,) = until(lambda: orca.find_terminals(task.step_id) or None, 10)
    assert found.terminal_id == opened.terminal_id

    def finished() -> AgentOutcome | None:
        outcome = harness.read_outcome(task, spec)
        return outcome if outcome.end is not TurnEnd.RUNNING else None

    outcome = until(finished, 60)
    assert (outcome.end, outcome.output) == (TurnEnd.COMPLETED, {"ok": True})
    orca.close(opened.terminal_id)
    orca.close(opened.terminal_id)
    assert not [t for t in orca.find_terminals(task.step_id) if t.state is not TerminalState.EXITED]


def test_interactive_agent_opens_without_a_question_and_takes_messages(
    lab: Lab, orca: OrcaCli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pasta própria, sem login, com a confiança dada só ao repositório deste teste. O agente não chega a responder."""
    folder = tmp_path / "config-do-teste"
    folder.mkdir()
    state = {"hasCompletedOnboarding": True, "projects": {str(lab.repo): {"hasTrustDialogAccepted": True}}}
    (folder / ".claude.json").write_text(json.dumps(state))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    harness = ClaudeCodeHarness(lab.home, lab.assets, [sys.executable, "-c", MCP_SERVER], TextRedactor())
    sha = git(lab.repo, "rev-parse", "HEAD")
    worktree = orca.ensure_worktree(lab.repo, f"factory/{RUN}", sha, f"factory-{RUN}")
    task = lab.developer(step_id=f"{RUN}/build/1/1/main", work_dir=worktree, prompt="primeira")
    spec = prepare(lab, harness, task)
    opened = orca.open_terminal(task.step_id, spec)

    def messages(count: int) -> Callable[[], AgentOutcome | None]:
        def check() -> AgentOutcome | None:
            outcome = harness.read_outcome(task, spec)
            return outcome if len(outcome.user_message_sha256) == count and outcome.end is TurnEnd.FAILED else None

        return check

    until(messages(1), 45)
    started = time.monotonic()
    orca.send(opened.terminal_id, "segunda\ncom duas linhas")
    print(f"\nenvio confirmado em {time.monotonic() - started:.1f} s")
    assert len(until(messages(2), 15).user_message_sha256) == 2
    (found,) = orca.find_terminals(task.step_id)
    assert found.terminal_id == opened.terminal_id
    print(found)


# ------------------------------------------------------------------ Langfuse


def test_langfuse_round_trip() -> None:
    env_file = Path(os.environ.get("FACTORY_TEST_LANGFUSE_ENV") or ROOT / "infra/langfuse/.env")
    if not env_file.is_file():
        pytest.skip("infra/langfuse/.env não existe")
    clock = SystemClock()
    history = LangfuseHistory(env_file, TextRedactor(), clock)
    project, word = "teste/adaptadores", uuid.uuid4().hex
    data = {"project_id": project, "log": f"AssertionError {word}", "password": "valor-super-secreto"}
    step_id = f"{RUN}/build/1/1/main"
    events = [Event(f"{RUN}-{word}", RUN, step_id, "ci_failed", data, clock.now())]
    choice = ("claude-code", "haiku", "claude-haiku-5-5", "low")
    tokens = TokenUsage(1, 2, 3, 4)
    steps = [
        StepMeasurement("factory.measurement/1", step_id, AgentRole.DEVELOPER, None, 1, *choice, 1_000, 1, tokens, None)
    ]
    assert history.export(events, steps)
    assert history.export(events, steps)

    def arrived() -> str | None:
        found = history.search(project, f"assertionerror {word}", RUN, 10)
        return found.entries[0].text if found.entries else None

    text = until(arrived, 60)
    assert "valor-super-secreto" not in text
    time.sleep(3)
    assert len(history.search(project, word, None, 10).entries) == 1  # repetir o envio não duplicou
    assert history.search("outro/projeto", word, None, 10).entries == ()
