"""Adoção do spec-kit (B-14 a B-16), com git de verdade e sem `gh`. O `specify` aqui é falso: o real está em
test_adoption_real.py. O falso também gera arquivos que o B-15 não deixa entrar, para provar o filtro.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from factory.contracts import FACTORY_PRESET, PermanentError
from factory.git import GitWorkspace
from factory.setup import FactorySetup, prepare
from factory.setup.tools import specify_path
from tests.git.git_samples import picture

ALLOWED = (".specify/", ".claude/skills/speckit-")
BASE = {"go.mod": "module example.test/app\n", "main.go": "package main\n"}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


class Project:
    def __init__(self, root: Path, setup: FactorySetup) -> None:
        self.root, self.setup = root, setup

    def commit(self, files: dict[str, str | bytes], links: dict[str, str] | None = None) -> str:
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        for name, target in (links or {}).items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).symlink_to(target)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")
        return git(self.root, "rev-parse", "HEAD")

    def plan(self):
        return self.setup.plan(self.root)

    def adopt(self) -> None:
        """A pessoa diz sim e junta a branch à dela."""
        plan = self.plan()
        self.setup.apply(plan)
        git(self.root, "merge", "-q", "--ff-only", plan.branch)

    def branches(self) -> list[str]:
        return git(self.root, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()


@pytest.fixture
def project(mac, monkeypatch) -> Project:
    mac.install()
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Pessoa")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "pessoa@example.org")
    root = mac.home / "demo"
    git(mac.home, "init", "-q", "-b", "main", str(root))
    made = Project(root, FactorySetup(mac.factory, mac.assets, GitWorkspace(), None))  # type: ignore[arg-type]
    made.commit(dict(BASE))
    return made


# --------------------------------------------------------------------------- plano


def test_plan_brings_only_the_official_layout_and_writes_nothing(project):
    """B-15: do que o `specify init` gera, só `.specify/` e as skills `speckit-*` do Claude Code."""
    before = picture(project.root)
    plan = project.plan()
    assert picture(project.root) == before and project.branches() == ["main"]
    assert (plan.base_branch, plan.base_sha) == ("main", git(project.root, "rev-parse", "HEAD"))
    assert plan.branch == f"factory/adopt-{plan.base_sha[:12]}"
    assert all(path.startswith(ALLOWED) for path in plan.files), sorted(plan.files)
    assert {FACTORY_PRESET, ".claude/skills/speckit-plan/SKILL.md", ".specify/memory/constitution.md"} <= set(
        plan.files
    )
    for stray in ("CLAUDE.md", ".gitignore", "specs/README.md", ".claude/settings.local.json"):
        assert stray not in plan.files and stray not in plan.different
    assert not [path for path in plan.files if path.startswith((".claude/commands/", ".claude/skills/outra/"))]
    assert plan.different == {}
    assert project.plan() == plan  # mesma base, mesmo plano: a hora da geração não entra


def test_the_init_asks_for_the_preset_of_the_factory_in_one_command(project, mac, monkeypatch):
    seen: list[str] = []
    real = prepare.run
    monkeypatch.setattr(prepare, "run", lambda argv, **kw: seen.append(" ".join(argv)) or real(argv, **kw))
    project.plan()
    (init,) = seen
    assert "init --here --force --non-interactive --ignore-agent-tools --integration claude --script sh" in init
    assert f"--preset {mac.assets / 'spec-factory' / 'factory-cycle'}" in init


def test_a_file_of_the_person_is_never_replaced_and_the_difference_is_shown(project):
    """B-16: o arquivo dela fica; a branch não o leva, e a diferença vai para o form."""
    mine = "# Minha constitution\n\nRegras minhas.\n"
    project.commit({".specify/memory/constitution.md": mine, ".claude/skills/speckit-plan/SKILL.md": "meu plano\n"})
    plan = project.plan()
    assert ".specify/memory/constitution.md" not in plan.files
    assert ".claude/skills/speckit-plan/SKILL.md" not in plan.files
    diff = plan.different[".specify/memory/constitution.md"]
    assert "-Regras minhas." in diff and "+# [PROJECT_NAME] Constitution" in diff and "o seu, fica" in diff
    project.setup.apply(plan)
    assert GitWorkspace().file_at(project.root, plan.branch, ".specify/memory/constitution.md") == mine.encode()
    assert git(project.root, "diff", "--name-only", "main", plan.branch).splitlines() == sorted(plan.files)


def test_an_identical_file_is_neither_added_nor_shown(project):
    project.commit({".claude/skills/speckit-plan/SKILL.md": "plan\n"})
    plan = project.plan()
    assert ".claude/skills/speckit-plan/SKILL.md" not in {*plan.files, *plan.different}


@pytest.mark.parametrize(
    ("files", "links", "blocked"),
    [
        ({"agentes/x.md": "x"}, {".claude": "agentes"}, ".claude/skills/speckit-plan/SKILL.md"),
        ({".specify/memory": "um arquivo no lugar da pasta"}, {}, ".specify/memory/constitution.md"),
        ({}, {".specify/memory/constitution.md": "/etc/hosts"}, ".specify/memory/constitution.md"),
    ],
)
def test_links_and_files_in_the_way_are_left_alone(project, files, links, blocked):
    project.commit(files, links=links)
    plan = project.plan()
    assert blocked not in plan.files and "a factory não mexe" in plan.different[blocked]
    assert not any(path.startswith("agentes") for path in plan.files)


def test_uncommitted_work_does_not_count(project):
    (project.root / ".specify" / "memory").mkdir(parents=True)
    (project.root / ".specify" / "memory" / "constitution.md").write_text("rascunho secreto")
    plan = project.plan()
    assert ".specify/memory/constitution.md" in plan.files and plan.different == {}


def test_a_project_that_already_has_the_preset_is_refused(project):
    project.adopt()
    with pytest.raises(PermanentError, match="já existe"):
        project.plan()


def test_the_base_is_the_branch_the_person_is_on(project):
    git(project.root, "switch", "-q", "-c", "tronco")
    sha = project.commit({"b.go": "package main\n"})
    plan = project.plan()
    assert (plan.base_branch, plan.base_sha, plan.branch) == ("tronco", sha, f"factory/adopt-{sha[:12]}")


def test_without_a_branch_or_a_commit_it_says_what_to_do(project, mac):
    empty = mac.home / "vazio"
    git(mac.home, "init", "-q", "-b", "main", str(empty))
    with pytest.raises(PermanentError, match="branch com ao menos um commit"):
        project.setup.plan(empty)
    git(project.root, "switch", "-q", "--detach")
    with pytest.raises(PermanentError, match="branch com ao menos um commit"):
        project.plan()


def test_missing_preset_or_specify_is_explained(project, mac):
    (mac.assets / "spec-factory" / "factory-cycle" / "preset.yml").unlink()
    with pytest.raises(PermanentError, match="preset"):
        project.plan()
    specify_path(mac.factory).unlink()
    with pytest.raises(PermanentError, match="Consertar"):
        project.plan()


# --------------------------------------------------------------------------- entrega


def test_apply_creates_one_branch_and_never_touches_base_or_working_copy(project, mac):
    (project.root / "rascunho.txt").write_text("meu")
    (project.root / "novo.txt").write_text("no índice")
    git(project.root, "add", "novo.txt")
    mac.fake("gh", "exit 1")
    before, base = picture(project.root), git(project.root, "rev-parse", "main")
    plan = project.plan()
    sha = project.setup.apply(plan)
    assert picture(project.root) == before
    assert project.branches() == [plan.branch, "main"] and git(project.root, "rev-parse", plan.branch) == sha
    assert git(project.root, "diff", "--name-only", "main", plan.branch).splitlines() == sorted(plan.files)
    for path, content in plan.files.items():
        assert GitWorkspace().file_at(project.root, plan.branch, path) == content
    assert git(project.root, "ls-tree", plan.branch, ".specify/scripts/bash/common.sh").startswith("100755")
    assert git(project.root, "rev-parse", f"{plan.branch}^") == base
    assert "pessoa@example.org" not in git(project.root, "log", "-1", "--format=%ae%ce", plan.branch)
    assert project.setup.apply(project.plan()) == sha  # o mesmo pedido acha a mesma branch
    assert not any(call.startswith("gh ") for call in mac.calls)


def test_after_the_merge_the_project_has_the_official_layout(project):
    project.adopt()
    assert (project.root / FACTORY_PRESET).is_file()
    assert not (project.root / "CLAUDE.md").exists() and not (project.root / ".gitignore").exists()
    tracked = git(project.root, "ls-files").splitlines()
    assert sorted(path for path in tracked if path not in BASE) == sorted(
        path for path in tracked if path.startswith(ALLOWED)
    )


def test_diagnose_of_the_project(project):
    items = {item.name: item for item in project.setup.diagnose(project.root)}
    assert "GitHub" not in items and "factory.yml" not in items and items["Projeto"].detail == str(project.root)
    assert not items["spec-kit"].ok and "comece este projeto" in str(items["spec-kit"].fix)
    project.adopt()
    assert {item.name: item.ok for item in project.setup.diagnose(project.root)}["spec-kit"]


def test_hooks_of_the_person_do_not_run(project):
    hooks = project.root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    mark = project.root.parent / "rodou"
    for name in ("post-checkout", "pre-commit", "reference-transaction", "post-commit"):
        (hooks / name).write_text(f"#!/bin/sh\ntouch {mark}\n")
        (hooks / name).chmod(0o755)
    project.setup.apply(project.plan())
    assert not mark.exists()


def test_the_speckit_env_points_to_the_python_of_the_factory(project, mac):
    (value,) = project.setup.speckit_env().values()
    assert Path(value).is_relative_to(mac.factory) and Path(value).exists()
