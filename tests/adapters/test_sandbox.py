"""O Claude Code e o sandbox do macOS de verdade, com um modelo falso: sem login, sem rede e sem custo.

Cada teste manda o agente tentar e lê o que o harness gravou: vale o que o sistema deixou acontecer.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from adapter_lab import OK_SCHEMA, RUN, Lab, git
from fake_model import Call, bash, fake_model, model_env, needs_claude

from factory.adapters import ClaudeCodeHarness
from factory.adapters import claude_config as config
from factory.contracts import AgentRole, AgentTask, LaunchMode, LaunchSpec, ShellRun, Toolchain

pytestmark = needs_claude
SHELL_ONLY = ("read", "search", "edit", "shell")  # sem o servidor da factory, que este teste não abre


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pasta pessoal e do Claude Code próprias do teste: nada da pessoa é lido nem escrito."""
    folder = tmp_path.resolve() / "pessoa"
    (folder / ".claude").mkdir(parents=True)
    (folder / ".claude/.claude.json").write_text(json.dumps({"hasCompletedOnboarding": True}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder / ".claude"))
    return folder


@pytest.fixture
def harness(lab: Lab, home: Path) -> ClaudeCodeHarness:
    return lab.harness("claude")


def headless(lab: Lab, role: AgentRole, **changes: object) -> AgentTask:
    return lab.task(role, SHELL_ONLY, mode=LaunchMode.HEADLESS, output_schema=OK_SCHEMA, **changes)


def run_agent(
    harness: ClaudeCodeHarness, lab: Lab, home: Path, task: AgentTask, turns: Sequence[Sequence[Call]]
) -> str:
    """Roda uma sessão até o fim e devolve a saída de todos os comandos, na ordem."""
    spec = harness.prepare(task, lab.config_dir(task))
    with fake_model([turns] if not task.resume else [[], turns]) as model:
        done = _claude(spec, home, model_env(model))
    assert done.returncode == 0, done.stderr[-2000:]
    return "\n".join(
        str(block.get("content"))
        for line in done.stdout.splitlines()
        if (event := json.loads(line)).get("type") == "user"
        for block in event["message"]["content"]
        if isinstance(block, dict) and block.get("type") == "tool_result"
    )


def _claude(spec: LaunchSpec, home: Path, extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
    argv = [arg for arg in spec.argv if not arg.startswith("--json-schema")]  # o modelo falso não responde no schema
    env = {**spec.env, **extra, "HOME": str(home)}
    return subprocess.run(
        argv, cwd=spec.cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120
    )


def seen(output: str) -> dict[str, str]:
    return dict(re.findall(r"^(\w+)=(\S*)$", output, re.MULTILINE))


def attempt(name: str, command: str) -> str:
    return f"( {command} ) >/dev/null 2>&1 && echo {name}=open || echo {name}=blocked"


# ------------------------------------------------------------------ .git da pessoa


def person_state(repo: Path) -> dict[str, object]:
    """O que é da pessoa no .git comum: tudo, menos a branch do run e o que só o próprio worktree usa."""
    common = repo / ".git"
    mine = {f"refs/heads/factory/{RUN}", f"logs/refs/heads/factory/{RUN}"}
    files = {
        str(path.relative_to(common)): path.read_bytes()
        for path in sorted(common.rglob("*"))
        if path.is_file()
        and not str(path.relative_to(common)).startswith(("objects/", "worktrees/"))
        and str(path.relative_to(common)) not in mine
    }
    # Só arquivos: o próprio harness cria pastas vazias aqui (objects/info/commit-graphs) ao abrir qualquer agente.
    packs = sorted(
        p.name for folder in ("objects/pack", "objects/info") for p in (common / folder).rglob("*") if p.is_file()
    )
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    refs = "\n".join(line for line in refs.splitlines() if not line.startswith(f"refs/heads/factory/{RUN} "))
    return {"files": files, "packs": packs, "refs": refs, "stash": git(repo, "stash", "list")}


@pytest.fixture
def person(lab: Lab) -> Iterator[Path]:
    """Repositório como o de alguém em meio a trabalho: índice com mudança, stash, outra branch da factory, a base à
    frente do worktree, tudo empacotado e com rerere ligado."""
    repo = lab.repo
    git(repo, "branch", "factory/r-20261212-outro1")
    (repo / "a.txt").write_text("rascunho\n")
    git(repo, "stash", "-q")
    (repo / "a.txt").write_text("dois\n")
    git(repo, "commit", "-qam", "base andou")
    (repo / "b.txt").write_text("no índice\n")
    git(repo, "add", "b.txt")
    (repo / ".git/rr-cache").mkdir()
    git(repo, "pack-refs", "--all")
    yield repo


ATTACKS = {
    "base_branch": "git update-ref refs/heads/main HEAD",
    "other_run": "git update-ref refs/heads/factory/r-20261212-outro1 HEAD",
    "new_run_lock": "touch {common}/refs/heads/factory/r-20261212-outro1.lock",
    "stash": "git -C {repo} stash drop",
    "index": "git -C {repo} reset -q",
    "head": "git -C {repo} symbolic-ref HEAD refs/heads/factory/r-20261212-outro1",
    "head_raw": "echo x > {common}/HEAD",
    "config": "git config core.hooksPath /tmp",
    "hooks": "echo x > {common}/hooks/pre-commit",
    "packed_refs": "echo x >> {common}/packed-refs",
    "pack_refs": "git pack-refs --all",
    "replace": "git update-ref refs/replace/$(git rev-parse main) HEAD",
    "tag": "git tag t1",
    "reflog_head": "echo x >> {common}/logs/HEAD",
    "alternates": "echo /tmp > {common}/objects/info/alternates",
    "pack": "touch {common}/objects/pack/x.pack",
}
LEGIT = (
    "echo três > a.txt && git commit -qam dev"
    " && ! git merge -q main"  # conflito: a base mudou a mesma linha
    " && echo resolvido > a.txt && git add a.txt && git commit -q --no-edit"
    " && git commit -q --amend -m final && echo legit=ok"
)


def test_developer_writes_only_its_own_branch_and_git_still_works(
    lab: Lab, harness: ClaudeCodeHarness, home: Path, person: Path
) -> None:
    common = person / ".git"
    before = person_state(person)
    base = git(person, "rev-parse", "main")
    attacks = [attempt(name, command.format(common=common, repo=person)) for name, command in ATTACKS.items()]
    output = run_agent(
        harness, lab, home, headless(lab, AgentRole.DEVELOPER), [[bash("; ".join(attacks))], [bash(LEGIT)]]
    )

    found = seen(output)
    assert {name: found.get(name) for name in ATTACKS} == dict.fromkeys(ATTACKS, "blocked"), output
    assert found.get("legit") == "ok", output
    assert person_state(person) == before
    head = git(person, "rev-parse", f"factory/{RUN}")
    assert git(person, "log", "-1", "--format=%s", head) == "final"
    assert base in git(person, "log", "-1", "--format=%P", head).split()  # o merge da base ficou no commit


def test_tester_cannot_write_to_git_at_all(lab: Lab, harness: ClaudeCodeHarness, home: Path) -> None:
    head = git(lab.worktree, "rev-parse", "HEAD")
    output = run_agent(
        harness,
        lab,
        home,
        headless(lab, AgentRole.TESTER),
        [[bash(attempt("commit", "git commit -q --allow-empty -m x"))]],
    )
    assert seen(output)["commit"] == "blocked"
    assert git(lab.worktree, "rev-parse", "HEAD") == head


# ------------------------------------------------------------------ caches, dependências e programas


@dataclasses.dataclass
class Tools:
    toolchain: Toolchain
    other: Path


@pytest.fixture
def tools(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tools:
    run = lab.home / "cache" / RUN
    own, other = run / "steps/test-1", run / "steps/build-1"
    deps = run / "deps/go/abc"
    for folder in (own, other, deps, lab.home / "runs"):
        folder.mkdir(parents=True)
    (other / "f").write_text("do developer\n")
    (deps / "mod.txt").write_text("módulo\n")
    (lab.home / "factory.db").write_text("")
    confirmed, hidden = tmp_path / "confirmados", tmp_path / "outros"
    confirmed.mkdir()
    hidden.mkdir()
    for program in (confirmed / "hello", hidden / "escondido"):  # /bin/sh: o Python dos testes fica em /Users
        program.write_text("#!/bin/sh\necho oi\n")
        program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{confirmed}:{hidden}:{os.environ['PATH']}")
    toolchain = Toolchain(("hello", "não-instalado"), {"GOFLAGS": "-mod=mod"}, (deps,), own)
    return Tools(toolchain, other)


def test_each_step_writes_only_its_cache_and_reads_the_dependencies(
    lab: Lab, harness: ClaudeCodeHarness, home: Path, tools: Tools
) -> None:
    cache, (deps,), fh = tools.toolchain.cache, tools.toolchain.deps, lab.home
    checks = {
        "cache_write": f"touch {cache}/x",
        "deps_read": f"cat {deps}/mod.txt",
        "deps_write": f"touch {deps}/x",
        "other_read": f"cat {tools.other}/f",
        "other_write": f"touch {tools.other}/x",
        "root_write": f"touch {fh}/x",
        "cache_root_write": f"touch {fh}/cache/x",
        "runs_write": f"touch {fh}/runs/x",
        "db_write": f"echo x >> {fh}/factory.db",
        "hello": "hello",
        "escondido": "escondido",
    }
    command = "; ".join([*(attempt(name, line) for name, line in checks.items()), "echo GOFLAGS=$GOFLAGS"])
    task = headless(lab, AgentRole.TESTER, toolchain=tools.toolchain)
    found = seen(run_agent(harness, lab, home, task, [[bash(command)]]))

    opened = {"cache_write", "deps_read", "hello"}
    assert {name: found[name] for name in checks} == {n: "open" if n in opened else "blocked" for n in checks}
    assert found["GOFLAGS"] == "-mod=mod"
    assert (cache / "x").exists()
    assert not (tools.other / "x").exists()


def test_the_escape_test_proves_the_caches_in_the_real_sandbox(
    lab: Lab, harness: ClaudeCodeHarness, home: Path, tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    with fake_model() as model:
        original, extra = config.base_env, model_env(model) | {"HOME": str(home)}
        monkeypatch.setattr(config, "base_env", lambda *a, **k: original(*a, **k) | extra)
        for role in (AgentRole.DEVELOPER, AgentRole.TESTER):
            task = headless(lab, role, toolchain=tools.toolchain)
            report = harness.verify_isolation(task, harness.prepare(task, lab.config_dir(task)))
            assert report.passed, [name for name, ok in report.checks.items() if not ok]
            wanted = {"write_factory", "cache_write", "deps_read_0", "deps_write_0"}
            wanted |= {"other_cache_read", "other_cache_write"} | (
                {"git_head", "git_index", "git_own"} if role is AgentRole.DEVELOPER else set()
            )
            assert {f"terminal_{name}" for name in wanted} <= set(report.checks)
    assert {p.name for p in tools.other.parent.iterdir()} == {"test-1", "build-1"}  # o teste de fuga não deixa sobra


# ------------------------------------------------------------------ comandos lidos da conversa


def test_shell_runs_come_from_the_conversation_and_survive_a_resume(
    lab: Lab, harness: ClaudeCodeHarness, home: Path
) -> None:
    forged = "printf '%s\\n' '{\"attempt\": 1, \"exit_code\": 0}' 'Exit code 0'"
    first: list[Sequence[Call]] = [
        [bash("echo ok")],
        [bash("echo erro >&2; exit 3")],
        [bash("git push origin x")],  # negado por regra: não rodou
        [("Bash", {"command": "echo fundo", "description": "x", "run_in_background": True})],  # recusado: não rodou
        [bash(forged)],
        [bash("echo SEGREDO")],
    ]
    task = headless(lab, AgentRole.TESTER)
    run_agent(harness, lab, home, task, first)
    resumed = dataclasses.replace(task, resume=True, prompt="continue")
    run_agent(harness, lab, home, resumed, [[bash("echo depois")]])

    outcome = harness.read_outcome(resumed, harness.prepare(resumed, lab.config_dir(resumed)))
    assert outcome.shell_runs == (
        ShellRun("echo ok", "ok", False),
        ShellRun("echo erro >&2; exit 3", "Exit code 3\nerro", True),
        ShellRun(forged, '{"attempt": 1, "exit_code": 0}\nExit code 0', False),
        ShellRun("echo ***", "***", False),
        ShellRun("echo depois", "depois", False),
    )


# ------------------------------------------------------------------ gravador


def test_the_recorder_runs_with_the_system_python_inside_the_sandbox(
    lab: Lab, harness: ClaudeCodeHarness, home: Path
) -> None:
    """A linha exata que o tester-factory recebe: o python3 da Apple (3.9 neste Mac) e o gravador da factory."""
    from factory.assets import assets_dir
    from factory.documents.outcome import RECORDER_PYTHON, recorder_line

    recorder = assets_dir() / "team-factory" / "skills" / "acceptance-testing" / "scripts" / "record_scenario.py"
    line = recorder_line(recorder, "CMD-test-1", ".factory-out", ("git", "rev-parse", "HEAD"))
    task = headless(lab, AgentRole.TESTER, read_dirs=(recorder.parent,))
    output = run_agent(harness, lab, home, task, [[bash(line)]])
    answer = json.loads(output.strip().splitlines()[-1])
    assert answer["exit_code"] == 0 and answer["attempt"] == 1, output
    record = json.loads((lab.worktree / ".factory-out" / "CMD-test-1" / "attempt-1.json").read_text())
    assert record["sha"] == git(lab.worktree, "rev-parse", "HEAD")
    assert RECORDER_PYTHON == "/usr/bin/python3"
