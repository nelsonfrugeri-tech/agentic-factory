"""prepare: o que cada papel alcança, hash estável e recusa de entrada errada."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from adapter_lab import OK_SCHEMA, Lab, script

from factory.adapters.claude_config import ORCA_EVENTS, ORCA_HOOK
from factory.contracts import AccessKind, AgentChoice, AgentRole, AgentTask, ExtraAccess, LaunchSpec, PermanentError


@pytest.fixture
def claude(tmp_path: Path) -> str:
    return str(script(tmp_path / "claude", ""))


def settings(spec: LaunchSpec) -> dict[str, dict[str, object]]:
    loaded: dict[str, dict[str, object]] = json.loads((spec.config_dir / "settings.json").read_text())
    return loaded


def prepare(lab: Lab, claude: str, task: AgentTask) -> LaunchSpec:
    return lab.harness(claude).prepare(task, lab.config_dir(task))


def test_same_input_gives_same_spec_and_leaves_files_alone(lab: Lab, claude: str) -> None:
    task = lab.developer(skills=("hello",))
    first = prepare(lab, claude, task)
    before = {p: p.stat().st_mtime_ns for p in first.config_dir.rglob("*") if p.is_file()}
    assert prepare(lab, claude, task) == first
    assert {p: p.stat().st_mtime_ns for p in first.config_dir.rglob("*") if p.is_file()} == before


def test_hash_changes_with_access_and_not_with_the_message(lab: Lab, claude: str) -> None:
    task = lab.developer()
    base = prepare(lab, claude, task).config_sha256
    assert prepare(lab, claude, replace(task, prompt="outra")).config_sha256 == base
    extra = (ExtraAccess(AccessKind.REGISTRY, "registry.example.org", "teste"),)
    assert prepare(lab, claude, replace(task, extra_access=extra)).config_sha256 != base


def test_environment_is_built_from_scratch(lab: Lab, claude: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv("QUALQUER_SEGREDO", "x")
    env = prepare(lab, claude, lab.developer()).env
    assert not {"GITHUB_TOKEN", "QUALQUER_SEGREDO"} & set(env)
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["HOME"] == str(Path.home())
    assert "UV_NO_BUILD" not in env  # impediria o agente de instalar o próprio projeto


def test_protection_flags_are_always_there(lab: Lab, claude: str) -> None:
    for task in (lab.developer(), lab.reviewer()):
        argv = prepare(lab, claude, task).argv
        assert {"--restricted", "--strict-mcp-config", "--permission-mode=dontAsk"} <= set(argv)
        assert not [arg for arg in argv if "dangerously" in arg or "no-session-persistence" in arg]
        assert argv[-2:] == ("--", task.prompt)


def test_tools_by_role(lab: Lab, claude: str) -> None:
    def tools(task: AgentTask) -> str:
        return next(a for a in prepare(lab, claude, task).argv if a.startswith("--tools="))

    assert tools(lab.reviewer()) == "--tools=Read,Glob,Grep"
    assert tools(lab.developer(skills=("hello",))) == (
        "--tools=Read,Glob,Grep,Edit,Write,Bash,WebFetch,WebSearch,Skill,Agent"
    )
    assert tools(lab.task(AgentRole.TESTER, ("read", "edit", "shell", "factory"))) == "--tools=Read,Edit,Write,Bash"


def test_only_developer_and_tester_get_the_factory_server(lab: Lab, claude: str) -> None:
    def servers(task: AgentTask) -> dict[str, dict[str, object]]:
        found: dict[str, dict[str, object]] = json.loads(
            (prepare(lab, claude, task).config_dir / "mcp.json").read_text()
        )
        return found["mcpServers"]  # type: ignore[return-value]

    task = lab.developer()
    assert servers(task)["factory-agent"] == {
        "command": "factory",
        "args": ["mcp-agent", task.step_id],
        "env": {"FACTORY_HOME": str(lab.home)},
    }
    assert servers(lab.reviewer()) == {}


def test_only_developer_writes_to_git_and_nobody_touches_hooks(lab: Lab, claude: str) -> None:
    git_dir = str(lab.repo / ".git")
    files = settings(prepare(lab, claude, lab.developer()))["sandbox"]["filesystem"]
    assert isinstance(files, dict)
    assert git_dir in files["allowWrite"]
    assert {f"{git_dir}/hooks", f"{git_dir}/config", str(lab.home)} <= set(files["denyWrite"])
    assert str(lab.repo) in files["denyRead"]
    tester = lab.task(AgentRole.TESTER, ("read", "edit", "shell", "factory"))
    files = settings(prepare(lab, claude, tester))["sandbox"]["filesystem"]
    assert isinstance(files, dict)
    assert git_dir not in files["allowWrite"]
    assert git_dir in files["denyWrite"]


def test_network_is_only_the_approved_registries(lab: Lab, claude: str) -> None:
    extra = (ExtraAccess(AccessKind.REGISTRY, "registry.example.org", "teste"),)
    network = settings(prepare(lab, claude, lab.developer(extra_access=extra)))["sandbox"]["network"]
    assert network == {
        "allowedDomains": ["pypi.org", "files.pythonhosted.org", "registry.example.org"],
        "strictAllowlist": True,
        "deniedDomains": [],
        "allowUnixSockets": [],
    }
    assert settings(prepare(lab, claude, lab.reviewer()))["sandbox"]["network"]["allowedDomains"] == []  # type: ignore[index]


def test_web_hook_blocks_on_failure_and_orca_hooks_never_decide(lab: Lab, claude: str) -> None:
    spec = prepare(lab, claude, lab.developer())
    hooks = settings(spec)["hooks"]
    assert not {"Elicitation", "ElicitationResult", "PermissionRequest"} & set(hooks)
    (gate,) = hooks["PreToolUse"]  # type: ignore[misc]
    assert gate["matcher"] == "WebFetch"
    assert gate["hooks"][0]["onFailure"] == "block"
    assert str(spec.config_dir / "webfetch_gate.py") in gate["hooks"][0]["command"]
    assert set(hooks) == {*ORCA_EVENTS, "PreToolUse"}


def test_orca_hook_is_silent_even_if_its_script_answers(tmp_path: Path) -> None:
    hook = tmp_path / ".orca/agent-hooks/claude-hook.sh"
    hook.parent.mkdir(parents=True)
    hook.write_text('#!/bin/sh\necho \'{"decision": "allow"}\'\necho erro >&2\nexit 2\n')
    hook.chmod(0o755)
    for home in (tmp_path, tmp_path / "sem-orca"):
        done = subprocess.run(["/bin/sh", "-c", ORCA_HOOK], env={"HOME": str(home)}, capture_output=True, check=False)
        assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")


def test_plugin_has_the_skill_without_its_answers(lab: Lab, claude: str) -> None:
    plugin = prepare(lab, claude, lab.developer(skills=("hello",))).config_dir / "plugin"
    assert (plugin / "skills/hello/references/palavra.md").is_file()
    assert (plugin / "agents/software-engineer.md").is_file()
    assert not (plugin / "skills/hello/evals").exists()
    assert (plugin / "skills/code/SKILL.md").is_file()  # a skill do especialista
    assert not (plugin / "agents/developer-factory.md").exists()  # papel principal não é especialista
    reviewer = prepare(lab, claude, lab.reviewer()).config_dir / "plugin"  # mesma pasta: some o que não é mais do papel
    assert not [p for p in reviewer.rglob("*") if p.is_file() and p.suffix == ".md"]


def test_the_architect_goes_as_a_specialist_and_the_conversation_agent_does_not(lab: Lab, claude: str) -> None:
    agents = lab.assets / "team-factory" / "agents"
    for name in ("architect", "architect-factory", *AgentRole):
        (agents / f"{name}.md").write_text(f"---\nname: {name}\ntools: [read]\n---\nTrabalhe.\n")
    plugin = prepare(lab, claude, lab.developer()).config_dir / "plugin"
    assert sorted(path.name for path in (plugin / "agents").iterdir()) == ["architect.md", "software-engineer.md"]


def test_specialist_gets_real_tool_names_and_never_more_than_the_developer(lab: Lab, claude: str) -> None:
    def header(task: AgentTask) -> str:
        return (prepare(lab, claude, task).config_dir / "plugin/agents/software-engineer.md").read_text()

    assert "tools:\n- Read\n- Glob\n- Grep\n- Edit\n- Write\n- Bash\n- WebFetch\n- WebSearch\n" in header(
        lab.developer()
    )
    assert "tools:\n- Read\n" in header(lab.task(AgentRole.DEVELOPER, ("read",)))
    (lab.assets / "team-factory/agents/software-engineer.md").write_text("sem cabeçalho")
    with pytest.raises(PermanentError):
        prepare(lab, claude, lab.developer())


def test_resume_keeps_the_session(lab: Lab, claude: str) -> None:
    task = lab.developer(resume=True)
    argv = prepare(lab, claude, task).argv
    assert f"--resume={task.session_id}" in argv
    assert not [arg for arg in argv if arg.startswith("--session-id")]


@pytest.mark.parametrize(
    "changes",
    [
        {"tools": ("read", "shell")},
        {"output_schema": None},
        {"session_id": "não-é-uuid"},
        {"choice": AgentChoice("claude-code", "--dangerously-skip-permissions", "low")},
        {"choice": AgentChoice("claude-code", "haiku", "máximo")},
        {"skills": ("não-existe",)},
        {"skills": ("../agents",)},
        {"step_id": "r-1/../../fora"},
        {"work_dir": Path("/não/existe")},
        {"extra_access": (ExtraAccess(AccessKind.LOCAL_SERVICE, "localhost:3000", "x"),)},
        {"extra_access": (ExtraAccess(AccessKind.REGISTRY, "*", "x"),)},
    ],
)
def test_wrong_input_is_refused_before_writing(lab: Lab, claude: str, changes: dict[str, object]) -> None:
    task = replace(lab.reviewer(), **changes)  # type: ignore[arg-type]
    with pytest.raises(PermanentError):
        lab.harness(claude).prepare(task, lab.home / "runs/r-1/config/x")
    assert not (lab.home / "runs").exists()


def test_path_with_space_and_shell_outside_worktree_are_refused(lab: Lab, claude: str) -> None:
    spaced = lab.root / "com espaço"
    spaced.mkdir()
    with pytest.raises(PermanentError):
        prepare(lab, claude, lab.reviewer(work_dir=spaced))
    with pytest.raises(PermanentError):
        prepare(lab, claude, lab.developer(work_dir=lab.repo))


def test_missing_policy_stops_the_agent(lab: Lab, claude: str) -> None:
    (lab.assets / "defaults/access.yml").unlink()
    with pytest.raises(PermanentError):
        prepare(lab, claude, lab.reviewer())


def test_schema_goes_to_headless_only(lab: Lab, claude: str) -> None:
    spec = prepare(lab, claude, lab.reviewer())
    assert f"--json-schema={json.dumps(OK_SCHEMA)}" in spec.argv
    assert spec.output_path is not None
    assert prepare(lab, claude, lab.developer()).output_path is None
