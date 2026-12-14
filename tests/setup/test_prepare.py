"""Preparação do projeto, com git de verdade e sem `gh`. O endereço do remoto só é lido: ninguém o acessa."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from factory.contracts import FactoryConfig, PermanentError
from factory.documents import load_factory_config
from factory.git import GitWorkspace
from factory.setup import FactorySetup
from factory.setup.project import Tree, detect, github_name
from factory.setup.tools import specify_path, specify_python
from tests.git.git_samples import picture

REPOSITORY = Path(__file__).parents[2]
PYPROJECT = """[project]
name = "demo"
version = "0.1.0"
dependencies = ["requests>=2"]
[project.scripts]
demo = "demo:main"
[project.optional-dependencies]
types = ["mypy>=1"]
[dependency-groups]
dev = ["pytest>=8", "ruff"]
"""
BASE = {"pyproject.toml": PYPROJECT, "uv.lock": "version = 1\n", "src/demo/__init__.py": "def main(): ...\n"}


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
            (self.root / name).symlink_to(target)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")
        return git(self.root, "rev-parse", "HEAD")

    def plan(self):
        return self.setup.plan(self.root)

    def files(self) -> dict[str, str]:
        return {item.path: item.content for item in self.plan().files}

    def adopt(self) -> None:
        """A pessoa diz sim e junta a branch à dela."""
        branch = self.setup.apply(self.plan()).branch
        git(self.root, "merge", "-q", "--ff-only", branch)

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
    git(root, "remote", "add", "origin", "https://github.com/OWNER/demo.git")
    made = Project(root, FactorySetup(mac.factory, mac.assets, GitWorkspace(), None))
    made.commit(dict(BASE))
    return made


# --------------------------------------------------------------------------- plano


def test_plan_has_everything_and_writes_nothing(project):
    before = picture(project.root)
    plan = project.plan()
    assert picture(project.root) == before and project.branches() == ["main"]
    assert (plan.github_name, plan.base_branch) == ("OWNER/demo", "main")
    assert plan.base_sha == git(project.root, "rev-parse", "HEAD")
    paths = {item.path for item in plan.files}
    assert {"factory.yml", "AGENTS.md", ".github/workflows/factory.yml", ".factory/managed.json"} <= paths
    assert {".specify/presets/factory-cycle/preset.yml", ".claude/skills/speckit-plan/SKILL.md"} <= paths
    assert not any(item.replaces for item in plan.files) and plan.kept == ()
    assert project.plan() == plan


def test_the_branch_brings_the_two_kits_and_nothing_of_the_agents(project, mac):
    """M-05 e M-07, com o preset e o team-factory de verdade."""
    preset = Path("spec-factory") / "factory-cycle"
    shutil.copytree(REPOSITORY / preset, mac.assets / preset, dirs_exist_ok=True)
    files = project.files()
    assert {"factory.yml", "AGENTS.md", ".github/workflows/factory.yml"} <= files.keys()
    assert ".specify/presets/factory-cycle/templates/spec-template.md" in files

    inside = [path for path in files if path.startswith(".claude/")]
    assert inside and all(path.startswith(".claude/skills/speckit-") for path in inside)
    team = (REPOSITORY / "team-factory").rglob("*")
    kit = [path for path in team if path.is_file() and "__pycache__" not in path.parts]
    assert not {path.read_bytes() for path in kit} & {content.encode() for content in files.values()}


def test_factory_yml_has_every_field_of_the_contract(project, tmp_path):
    (tmp_path / "factory.yml").write_text(project.files()["factory.yml"])
    assert load_factory_config(tmp_path / "factory.yml").lockfile == "uv.lock"
    data = yaml.safe_load(project.files()["factory.yml"])
    assert list(data) == list(FactoryConfig.__dataclass_fields__)
    assert data["install"] == "uv sync --locked --extra types"
    assert data["test"] == "uv run pytest"
    assert data["checks"] == ["uv run mypy src", "uv run ruff check"]
    assert data["health"] == "uv run demo --help"
    assert data["coverage_artifact"] == "coverage-json"
    assert data["delivery"] == {
        "install": "uv tool install --force --exclude-newer '7 days' git+https://github.com/OWNER/demo@{ref}",
        "smoke": "demo --help",
        "uninstall": "uv tool uninstall demo",
    }


def test_ci_is_valid_pinned_and_minimal(project):
    text = project.files()[".github/workflows/factory.yml"]
    workflow = yaml.safe_load(text)
    assert workflow[True] == {"pull_request": {"branches": ["main"]}, "push": {"branches": ["main"]}}
    assert workflow["permissions"] == {}
    job = workflow["jobs"]["factory"]
    assert job["name"] == "factory" and job["permissions"] == {"contents": "read"}
    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert len(uses) == 3 and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", item) for item in uses)
    assert job["steps"][0]["with"]["persist-credentials"] is False
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert runs == [
        "uv sync --locked --extra types",
        "uv run --with pytest-cov==7.1.0 python -m pytest --cov --cov-report=json:coverage.json",
        "uv run mypy src",
        "uv run ruff check",
    ]
    upload = next(step for step in job["steps"] if "upload-artifact" in step.get("uses", ""))
    assert upload["with"]["name"] == "coverage-json" and upload["with"]["path"] == "coverage.json"
    assert "@BASE@" not in text and "@TEST@" not in text


def test_tools_follow_the_project(project):
    project.commit(
        {
            "pyproject.toml": '[project]\nname = "lib"\n[dependency-groups]\nqa = ["PyTest", "pytest_cov", "mypy"]\n'
            '[tool.mypy]\nfiles = ["lib"]\n'
        }
    )
    files = project.files()
    data = yaml.safe_load(files["factory.yml"])
    assert data["install"] == "uv sync --locked --group qa"
    assert data["checks"] == ["uv run mypy"]
    assert data["health"] == "" and set(data["delivery"].values()) == {""}
    assert "run: uv run python -m pytest --cov" in files[".github/workflows/factory.yml"]


def test_agents_file_is_kept_and_completed(project):
    original = "# Minhas regras\n\nNão apague isto."
    project.commit({"AGENTS.md": original})
    item = next(item for item in project.plan().files if item.path == "AGENTS.md")
    assert item.replaces and item.content.startswith(original)
    assert item.content.count("<!-- factory:begin") == 1
    assert "SPECKIT_PYTHON_EXECUTABLE" in item.content


def test_agents_file_finds_the_python_in_any_root(project, tmp_path):
    """O arquivo vai para o projeto, e a raiz muda de pessoa para pessoa."""
    (line,) = re.findall(r"`(export SPECKIT_PYTHON_EXECUTABLE=.+)`", project.files()["AGENTS.md"])
    program = tmp_path / "factory"
    program.write_text('#!/bin/sh\n[ "$*" = home ] && echo /outra/raiz\n')
    program.chmod(0o755)
    shown = subprocess.run(
        ["/bin/sh", "-c", f'{line}; echo "$SPECKIT_PYTHON_EXECUTABLE"'],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert Path(shown.stdout.strip()) == specify_python(Path("/outra/raiz"))


def test_agents_link_is_followed_inside_the_repository(project):
    project.commit({"CLAUDE.md": "# Regras\r\nlinha\r\n"}, links={"AGENTS.md": "CLAUDE.md"})
    plan = project.plan()
    changed = {item.path: item for item in plan.files}
    assert "AGENTS.md" not in changed
    assert changed["CLAUDE.md"].content.startswith("# Regras\r\nlinha\r\n")
    assert "\n" not in changed["CLAUDE.md"].content.replace("\r\n", "")
    project.adopt()
    assert (project.root / "AGENTS.md").is_symlink()
    assert project.plan().files == ()


@pytest.mark.parametrize("target", ["../fora.md", "/etc/hosts", "AGENTS.md"])
def test_link_out_of_the_repository_is_left_alone(project, target):
    project.commit({}, links={"AGENTS.md": target})
    plan = project.plan()
    assert "AGENTS.md" in plan.kept
    assert not any("hosts" in item.path or "fora" in item.path for item in plan.files)


def test_linked_folder_is_left_alone(project):
    project.commit({"agentes/x.md": "x"}, links={".claude": "agentes"})
    plan = project.plan()
    assert ".claude/skills/speckit-plan/SKILL.md" in plan.kept
    assert not any(item.path.startswith((".claude", "agentes")) for item in plan.files)


def test_existing_files_are_preserved_and_listed(project):
    project.commit({"factory.yml": "meu: 1\n", ".github/workflows/ci.yml": "on: push\n", "AGENTS.md": b"\xff\xfe"})
    plan = project.plan()
    assert {"factory.yml", ".github/workflows/ci.yml", "AGENTS.md"} <= set(plan.kept)
    assert not {"factory.yml", ".github/workflows/ci.yml", "AGENTS.md"} & {item.path for item in plan.files}


def test_uncommitted_work_does_not_enter(project):
    (project.root / "AGENTS.md").write_text("rascunho secreto")
    assert "rascunho" not in project.files()["AGENTS.md"]


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"pyproject.toml": None}, "Python"),
        ({"uv.lock": None}, "uv lock"),
        ({"pyproject.toml": "[project]\nname='x'\n"}, "pytest"),
        ({"pyproject.toml": "[project"}, "formato"),
    ],
)
def test_unsupported_projects_say_what_to_do(project, files, message):
    for name, content in files.items():
        (project.root / name).unlink() if content is None else (project.root / name).write_text(content)
    project.commit({})
    with pytest.raises(PermanentError, match=message):
        project.plan()


def test_without_a_remote_only_the_delivery_commands_stay_empty(project, tmp_path):
    """B-22: o projeto pode nunca ter sido publicado."""
    git(project.root, "remote", "remove", "origin")
    plan = project.plan()
    assert plan.github_name is None
    text = next(item.content for item in plan.files if item.path == "factory.yml")
    (tmp_path / "factory.yml").write_text(text)
    config = load_factory_config(tmp_path / "factory.yml")
    assert set(yaml.safe_load(text)["delivery"].values()) == {""}
    assert (config.test, config.health) == ("uv run pytest", "uv run demo --help")
    assert project.setup.apply(plan).branch == plan.branch


@pytest.mark.parametrize(
    ("branches", "base"),
    [
        (["master"], "master"),
        (["master", "main"], "main"),
        (["tronco"], "tronco"),  # nenhum nome conhecido: a branch em que a pessoa está
        (["tronco", "main"], "main"),
    ],
)
def test_the_base_is_a_local_branch(project, branches, base):
    git(project.root, "branch", "-m", "main", branches[0])
    for name in branches[1:]:
        git(project.root, "branch", name)
    plan = project.plan()
    assert (plan.base_branch, plan.base_sha) == (base, git(project.root, "rev-parse", "HEAD"))


def test_the_default_branch_of_the_remote_comes_first_if_it_is_here(project):
    git(project.root, "update-ref", "refs/remotes/origin/develop", "HEAD")
    git(project.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert project.plan().base_branch == "main"
    git(project.root, "branch", "develop")
    assert project.plan().base_branch == "develop"


def test_without_a_base_it_says_what_to_do(project, mac):
    empty = mac.home / "vazio"
    git(mac.home, "init", "-q", "-b", "main", str(empty))
    with pytest.raises(PermanentError, match="primeiro commit"):
        project.setup.plan(empty)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/O/r.git", "O/r"),
        ("https://user:gho_SEGREDO@github.com/O/r", "O/r"),
        ("git@github.com:O/r.js.git", "O/r.js"),
        ("ssh://git@github.com/O/r/", "O/r"),
        ("https://gho_SEGREDO@gitlab.com/O/r.git", None),
        ("https://github.com.evil.org/O/r", None),
    ],
)
def test_remote_address(project, url, expected):
    git(project.root, "remote", "set-url", "origin", url)
    assert github_name(project.root) == expected


# --------------------------------------------------------------------------- entrega


def test_apply_creates_one_branch_and_never_touches_base_or_working_copy(project, mac):
    (project.root / "rascunho.txt").write_text("meu")
    (project.root / "uv.lock").write_text("sem commit")
    (project.root / "novo.txt").write_text("no índice")
    git(project.root, "add", "novo.txt")
    git(project.root, "config", "filter.lixo.clean", "false")
    mac.fake("gh", "exit 1")
    before, base = picture(project.root), git(project.root, "rev-parse", "main")
    plan = project.plan()
    result = project.setup.apply(plan)
    assert result.branch == plan.branch and plan.branch.startswith("factory/setup-")
    assert f"git merge {plan.branch}" in result.pending[0] and "`main`" in result.pending[0]
    assert any("demo --help" in note for note in result.pending)
    assert picture(project.root) == before
    assert project.branches() == [plan.branch, "main"]

    changed = git(project.root, "diff", "--name-only", "main", plan.branch).splitlines()
    assert sorted(changed) == sorted(item.path for item in plan.files)
    for item in plan.files:
        assert GitWorkspace().file_at(project.root, plan.branch, item.path) == item.content.encode()
    assert git(project.root, "ls-tree", plan.branch, ".specify/scripts/bash/common.sh").startswith("100755")
    assert git(project.root, "rev-parse", f"{plan.branch}^") == base
    assert "pessoa@example.org" not in git(project.root, "log", "-1", "--format=%ae%ce", plan.branch)

    assert project.setup.apply(project.plan()) == result
    assert project.branches() == [plan.branch, "main"]
    assert not any(call.startswith("gh ") for call in mac.calls)


def test_a_commit_of_the_person_on_the_branch_is_kept(project):
    plan = project.plan()
    branch = project.setup.apply(plan).branch
    git(project.root, "switch", "-q", branch)
    mine = project.commit({"README.md": "ajuste meu"})
    assert project.setup.apply(plan).branch == branch
    assert git(project.root, "rev-parse", branch) == mine


def test_undoing_the_adoption_and_asking_again_gives_a_branch_that_can_be_merged(project):
    """A branch antiga já está no histórico: juntá-la de novo não traria nada."""
    project.adopt()
    git(project.root, "revert", "--no-edit", "HEAD")
    project.adopt()
    assert (project.root / "factory.yml").exists() and project.plan().files == ()


def test_after_the_merge_there_is_nothing_to_do_and_edits_survive(project):
    project.adopt()
    before = project.branches()
    plan = project.plan()
    assert plan.files == () and plan.kept == ()
    assert project.setup.apply(plan).branch is None and project.branches() == before

    agents = (project.root / "AGENTS.md").read_text()
    config = (project.root / "factory.yml").read_text().replace("uv run pytest", "uv run pytest -x")
    project.commit({"factory.yml": config, "AGENTS.md": agents.replace("Nenhum agente", "Só eu") + "\nMinha regra.\n"})
    plan = project.plan()
    assert plan.files == () and plan.kept == ("AGENTS.md", "factory.yml")


def test_new_factory_version_updates_only_untouched_files(project, mac):
    project.adopt()
    edited = ".claude/skills/speckit-plan/SKILL.md"
    project.commit({edited: "plano da pessoa\n", "AGENTS.md": (project.root / "AGENTS.md").read_text() + "\nFim.\n"})
    (mac.assets / "spec-factory" / "factory-cycle" / "preset.yml").write_text(
        "preset: {id: factory-cycle, version: 2}\n"
    )
    plan = project.plan()
    changed = {item.path: item.replaces for item in plan.files}
    assert changed == {".specify/presets/factory-cycle/preset.yml": True, ".factory/managed.json": True}
    assert edited not in changed
    manifest = json.loads(next(item.content for item in plan.files if item.path == ".factory/managed.json"))
    assert manifest["version"] == 1


def test_block_is_updated_and_the_rest_stays(project):
    project.adopt()
    text = "Antes.\n" + (project.root / "AGENTS.md").read_text() + "Depois.\n"
    pyproject = PYPROJECT.replace('"ruff"', '"ruff", "pyright"')
    project.commit({"AGENTS.md": text, "pyproject.toml": pyproject})
    item = next(item for item in project.plan().files if item.path == "AGENTS.md")
    assert item.content.startswith("Antes.\n") and item.content.endswith("Depois.\n")
    assert "uv run pyright" in item.content and item.content.count("factory:begin") == 1


def test_missing_preset_or_specify_is_explained(project, mac):
    (mac.assets / "spec-factory" / "factory-cycle" / "preset.yml").unlink()
    with pytest.raises(PermanentError, match="preset"):
        project.plan()
    specify_path(mac.factory).unlink()
    with pytest.raises(PermanentError, match="factory install"):
        project.plan()


def test_diagnose(project):
    items = {item.name: item for item in project.setup.diagnose(project.root)}
    assert "GitHub" not in items and items["Projeto"].detail == str(project.root)
    assert not items["factory.yml"].ok and "prepare este projeto" in str(items["factory.yml"].fix)
    project.adopt()
    assert all(item.ok for item in project.setup.diagnose(project.root))
    assert not all(item.ok for item in project.setup.diagnose(project.root.parent))


def test_hooks_of_the_person_do_not_run(project):
    hooks = project.root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    mark = project.root.parent / "rodou"
    for name in ("post-checkout", "pre-commit", "reference-transaction", "post-commit"):
        (hooks / name).write_text(f"#!/bin/sh\ntouch {mark}\n")
        (hooks / name).chmod(0o755)
    project.setup.apply(project.plan())
    assert not mark.exists()


def test_this_repository_is_supported():
    """A própria factory é o projeto da entrega 1."""
    root = Path(__file__).parents[2]
    if not (root / ".git").exists() or os.environ.get("CI"):
        pytest.skip("precisa do repositório completo")
    config = detect(Tree.load(root, "HEAD"), "OWNER/REPO", "main")
    assert config.checks == ("uv run mypy", "uv run ruff check")
    assert config.health == "uv run factory --help"
