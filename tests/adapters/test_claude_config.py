"""prepare: o que cada papel alcança, hash estável e recusa de entrada errada."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from adapter_lab import OK_SCHEMA, RUN, Lab, git, script

from factory.adapters.claude_config import FACTORY_ITEMS, ORCA_EVENTS, ORCA_HOOK, base_env
from factory.contracts import (
    AccessKind,
    AgentChoice,
    AgentRole,
    AgentTask,
    ExtraAccess,
    LaunchSpec,
    PermanentError,
    Toolchain,
)
from factory.setup.state import _KNOWN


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


def filesystem(spec: LaunchSpec) -> dict[str, list[str]]:
    files = settings(spec)["sandbox"]["filesystem"]
    assert isinstance(files, dict)
    return files


def test_developer_writes_only_its_worktree_objects_and_branch_in_git(lab: Lab, claude: str) -> None:
    """O Claude Code abre o .git comum inteiro num worktree; por isso o que é da pessoa precisa estar negado."""
    common = lab.repo / ".git"
    git(lab.repo, "branch", "factory/r-20261212-outro1")
    git(lab.repo, "branch", "feature/so-empacotada")
    git(lab.repo, "pack-refs", "--all")  # as branches ficam só em packed-refs
    files = filesystem(prepare(lab, claude, lab.developer()))
    own = common / "worktrees" / lab.worktree.name
    mine = [common / "objects", common / "refs/heads/factory", common / "logs/refs/heads/factory"]
    assert set(files["allowWrite"]) == {str(path) for path in (lab.worktree, own, *mine)}
    person = ["HEAD", "index", "index.lock", "packed-refs", "config", "hooks", "info", "refs/stash", "refs/replace"]
    person += ["refs/tags", "refs/heads/main", "refs/heads/main.lock", "refs/heads/feature", "logs/HEAD"]
    person += ["refs/heads/factory/r-20261212-outro1", "refs/heads/factory/r-20261212-outro1.lock"]
    person += ["logs/refs/heads/main", "objects/pack", "objects/info", "ORIG_HEAD", "MERGE_HEAD", "rr-cache"]
    assert {str(common / name) for name in person} <= set(files["denyWrite"])
    run = f"refs/heads/factory/{RUN}"
    for allowed in (run, f"{run}.lock", f"logs/{run}", "objects", "refs/heads/factory", "refs", "logs"):
        assert not [d for d in files["denyWrite"] if (common / allowed).is_relative_to(d)], allowed
    assert str(lab.repo) in files["denyRead"]


def test_only_developer_writes_to_git(lab: Lab, claude: str) -> None:
    tester = lab.task(AgentRole.TESTER, ("read", "edit", "shell", "factory"))
    files = filesystem(prepare(lab, claude, tester))
    assert str(lab.repo / ".git") in files["denyWrite"]
    assert not [path for path in files["allowWrite"] if path.startswith(str(lab.repo))]


def test_the_factory_folder_is_closed_by_its_items(lab: Lab, claude: str) -> None:
    """A raiz fica fechada porque nada a abre. Negar a raiz inteira fecharia também o cache de cada etapa."""
    files = filesystem(prepare(lab, claude, lab.developer()))
    assert {str(lab.home / name) for name in FACTORY_ITEMS} <= set(files["denyWrite"])
    assert str(lab.home) not in files["denyWrite"]
    assert str(lab.home) in files["denyRead"]
    assert set(FACTORY_ITEMS) == _KNOWN - {"cache"}


def test_toolchain_gives_the_step_its_cache_and_read_only_dependencies(lab: Lab, claude: str) -> None:
    cache, deps = lab.home / "cache" / RUN / "steps/test-1", lab.home / "cache" / RUN / "deps/go/abc"
    task = lab.developer(toolchain=Toolchain(("git",), {"GOFLAGS": "-mod=mod"}, (deps,), cache))
    spec = prepare(lab, claude, task)
    files = filesystem(spec)
    assert str(cache) in files["allowWrite"]
    assert {str(cache), str(deps)} <= set(files["allowRead"])
    assert str(deps) in files["denyWrite"]
    assert not [path for path in files["allowWrite"] if path.startswith(str(lab.home / "cache")) and path != str(cache)]
    assert cache.is_dir()
    assert spec.env["GOFLAGS"] == "-mod=mod"
    assert "UV_CACHE_DIR" not in spec.env  # vem da tabela do gerenciador, e não mais do worktree


@pytest.mark.parametrize(
    "toolchain",
    [
        Toolchain(("/bin/sh",), {}, (), Path("cache/x")),
        Toolchain(("go",), {"bad name": "x"}, (), Path("cache/x")),
        Toolchain(("go",), {}, (), Path("/tmp/fora")),
        Toolchain(("go",), {}, (Path("runs"),), Path("cache/x")),
    ],
)
def test_wrong_toolchain_is_refused_before_writing(lab: Lab, claude: str, toolchain: Toolchain) -> None:
    fixed = replace(
        toolchain,
        cache=toolchain.cache if toolchain.cache.is_absolute() else lab.home / toolchain.cache,
        deps=tuple(lab.home / path for path in toolchain.deps),
    )
    with pytest.raises(PermanentError):
        lab.harness(claude).prepare(lab.reviewer(toolchain=fixed), lab.home / "runs/r-1/config/x")
    assert not (lab.home / "runs").exists()


@pytest.mark.parametrize("name", ["PATH", "HOME", "GIT_CONFIG_GLOBAL", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"])
def test_toolchain_cannot_change_the_protection(lab: Lab, claude: str, name: str) -> None:
    task = lab.reviewer(toolchain=Toolchain((), {name: "/outro"}, (), lab.home / "cache/x"))
    with pytest.raises(PermanentError):
        prepare(lab, claude, task)


def test_the_branch_folder_comes_back_and_reftable_is_refused(lab: Lab, claude: str) -> None:
    folder = lab.repo / ".git/refs/heads/factory"
    git(lab.repo, "pack-refs", "--all")  # o git da pessoa apaga a pasta ao empacotar
    assert not folder.exists()
    prepare(lab, claude, lab.developer())
    assert folder.is_dir()
    (lab.repo / ".git/reftable").mkdir()
    with pytest.raises(PermanentError, match="reftable"):
        prepare(lab, claude, lab.developer())


def test_path_has_only_the_confirmed_programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed, other, person = tmp_path / "a", tmp_path / "b", Path("/Users/alguem/.cargo/bin")
    (other / "link").mkdir(parents=True)
    (other / "link/node").symlink_to(person / "node")  # pasta comum, programa de verdade em /Users
    places = {"go": confirmed / "go", "make": Path("/usr/bin/make"), "cargo": person / "cargo", "gh": other / "gh"}
    places["node"] = other / "link/node"
    monkeypatch.setattr(shutil, "which", lambda name: str(places[name]) if name in places else None)
    path = base_env(("go", "make", "cargo", "node", "não-existe"))["PATH"].split(":")
    assert path == [str(confirmed), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    assert base_env(("cargo",), (person,))["PATH"].split(":")[0] == str(person)  # a pasta que o sandbox reabre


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
