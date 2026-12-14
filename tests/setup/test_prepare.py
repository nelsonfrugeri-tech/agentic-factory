"""Preparação do projeto, com repositório git local e GitHub falso."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from factory.contracts import FactoryConfig, PermanentError, PullRequest, ShaPair, UnknownOutcomeError
from factory.documents import load_factory_config
from factory.setup import FactorySetup
from factory.setup.project import Tree, detect, github_project
from factory.setup.tools import specify_path, specify_python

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


class FakeGitHub:
    """Só o que a preparação usa. Guarda o commit recebido em um repositório próprio."""

    def __init__(self, remote: Path) -> None:
        self.remote = remote
        self.prs: dict[str, PullRequest] = {}
        self.bodies: list[str] = []
        self.configured: list[tuple[str, str, str]] = []
        self.pushes = 0
        self.problems: list[str] = []
        self.lose_answer = False

    def auth_problems(self):
        return self.problems

    def branch_head(self, project_id, branch):
        return git(self.remote, "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}") or None

    def push(self, project_id, source, sha, branch):
        assert branch != "main"
        self.pushes += 1
        git(self.remote, "fetch", "-q", str(source), f"{sha}:refs/heads/{branch}")

    def find_pr(self, project_id, branch):
        return self.prs.get(branch)

    def open_pr(self, project_id, branch, base, title, body):
        self.bodies.append(body)
        number = len(self.bodies)
        shas = ShaPair(self.branch_head(project_id, branch) or "", self.branch_head(project_id, base) or "")
        pr = PullRequest(number, f"https://github.com/{project_id}/pull/{number}", True, False, None, shas)
        self.prs[branch] = pr
        if self.lose_answer:
            raise UnknownOutcomeError("sem resposta")
        return pr

    def configure_repository(self, project_id, base_branch, required_check):
        self.configured.append((project_id, base_branch, required_check))
        return ["proteção da branch indisponível neste plano"]


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


class Project:
    def __init__(self, root: Path, remote: Path, setup: FactorySetup, github: FakeGitHub) -> None:
        self.root, self.remote, self.setup, self.github = root, remote, setup, github

    def commit(self, files: dict[str, str | bytes], links: dict[str, str] | None = None) -> str:
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        for name, target in (links or {}).items():
            (self.root / name).symlink_to(target)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")
        git(self.root, "push", "-q", str(self.remote), "HEAD:main")
        return git(self.root, "rev-parse", "HEAD")

    def plan(self):
        return self.setup.plan(self.root)

    def files(self) -> dict[str, str]:
        return {item.path: item.content for item in self.plan().files}

    def merge(self) -> None:
        """A pessoa faz o merge do último PR e atualiza a cópia dela."""
        branch = list(self.github.prs)[-1]
        git(self.root, "fetch", "-q", str(self.remote), branch)
        git(self.root, "merge", "-q", "--ff-only", "FETCH_HEAD")
        git(self.root, "push", "-q", str(self.remote), "HEAD:main")
        self.github.prs[branch] = PullRequest(1, "u", False, True, "x", ShaPair("", ""))


@pytest.fixture
def project(mac, monkeypatch) -> Project:
    mac.install()
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Pessoa")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "pessoa@example.org")
    root, remote = mac.home / "demo", mac.home.parent / "remote.git"
    git(mac.home, "init", "-q", "-b", "main", str(root))
    git(mac.home, "init", "-q", "--bare", "-b", "main", str(remote))
    git(root, "remote", "add", "origin", "https://github.com/OWNER/demo.git")
    github = FakeGitHub(remote)
    made = Project(root, remote, FactorySetup(mac.factory, mac.assets, github, None), github)
    made.commit(dict(BASE))
    return made


def state_of(root: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in root.rglob("*") if path.is_file()}


# --------------------------------------------------------------------------- plano


def test_plan_has_everything_and_writes_nothing(project):
    before = state_of(project.root)
    plan = project.plan()
    assert state_of(project.root) == before
    assert (plan.project_id, plan.base_branch) == ("OWNER/demo", "main")
    assert plan.base_sha == git(project.root, "rev-parse", "HEAD")
    paths = {item.path for item in plan.files}
    assert {"factory.yml", "AGENTS.md", ".github/workflows/factory.yml", ".factory/managed.json"} <= paths
    assert {".specify/presets/factory-cycle/preset.yml", ".claude/skills/speckit-plan/SKILL.md"} <= paths
    assert not any(item.replaces for item in plan.files) and plan.kept == ()
    assert project.plan() == plan


def test_the_pr_brings_the_two_kits_and_nothing_of_the_agents(project, mac):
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
    project.setup.apply(plan)
    project.merge()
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


def test_outdated_copy_is_refused(project):
    other = project.root.parent / "outra"
    git(project.root.parent, "clone", "-q", str(project.remote), str(other))
    (other / "novo").write_text("x")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "y")
    git(other, "push", "-q", "origin", "main")
    with pytest.raises(PermanentError, match="git fetch"):
        project.plan()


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
    if expected:
        assert github_project(project.root) == expected
        return
    with pytest.raises(PermanentError) as error:
        github_project(project.root)
    assert "SEGREDO" not in str(error.value)


# --------------------------------------------------------------------------- entrega


def test_apply_opens_one_pr_and_never_touches_base_or_working_copy(project):
    (project.root / "rascunho.txt").write_text("meu")
    git(project.root, "config", "filter.lixo.clean", "false")
    before, base = state_of(project.root), git(project.remote, "rev-parse", "main")
    plan = project.plan()
    result = project.setup.apply(plan)
    assert result.pr_url == "https://github.com/OWNER/demo/pull/1"
    assert "proteção da branch indisponível neste plano" in result.pending
    assert state_of(project.root) == before
    assert git(project.remote, "rev-parse", "main") == base
    assert project.github.configured == [("OWNER/demo", "main", "factory")]

    branch = next(iter(project.github.prs))
    changed = git(project.remote, "diff", "--name-only", "main", branch).splitlines()
    assert sorted(changed) == sorted(item.path for item in plan.files)
    assert git(project.remote, "ls-tree", branch, ".specify/scripts/bash/common.sh").startswith("100755")
    assert git(project.remote, "rev-parse", f"{branch}^") == base
    assert "pessoa@example.org" not in git(project.remote, "log", "-1", "--format=%ae%ce", branch)

    assert project.setup.apply(project.plan()).pr_url == result.pr_url
    assert project.github.pushes == 1 and len(project.github.bodies) == 1


def test_lost_answer_and_closed_pr_do_not_duplicate(project):
    project.github.lose_answer = True
    plan = project.plan()
    assert project.setup.apply(plan).pr_url
    assert len(project.github.bodies) == 1
    project.github.lose_answer = False
    branch = next(iter(project.github.prs))
    project.github.prs[branch] = PullRequest(1, "u", False, False, None, ShaPair("", ""))
    project.setup.apply(plan)
    assert project.github.pushes == 1 and len(project.github.bodies) == 2


def test_after_merge_there_is_nothing_to_do_and_edits_survive(project):
    project.setup.apply(project.plan())
    project.merge()
    plan = project.plan()
    assert plan.files == () and plan.kept == ()
    assert project.setup.apply(plan).pr_url is None

    agents = (project.root / "AGENTS.md").read_text()
    config = (project.root / "factory.yml").read_text().replace("uv run pytest", "uv run pytest -x")
    project.commit({"factory.yml": config, "AGENTS.md": agents.replace("Nenhum agente", "Só eu") + "\nMinha regra.\n"})
    plan = project.plan()
    assert plan.files == () and plan.kept == ("AGENTS.md", "factory.yml")


def test_new_factory_version_updates_only_untouched_files(project, mac):
    project.setup.apply(project.plan())
    project.merge()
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
    project.setup.apply(project.plan())
    project.merge()
    text = "Antes.\n" + (project.root / "AGENTS.md").read_text() + "Depois.\n"
    pyproject = PYPROJECT.replace('"ruff"', '"ruff", "pyright"')
    project.commit({"AGENTS.md": text, "pyproject.toml": pyproject})
    item = next(item for item in project.plan().files if item.path == "AGENTS.md")
    assert item.content.startswith("Antes.\n") and item.content.endswith("Depois.\n")
    assert "uv run pyright" in item.content and item.content.count("factory:begin") == 1


def test_github_not_ready_stops_before_push(project):
    plan = project.plan()
    project.github.problems = ["falta o escopo workflow"]
    with pytest.raises(PermanentError, match="workflow"):
        project.setup.apply(plan)
    assert project.github.pushes == 0


def test_missing_workflow_scope_stops_before_push(project, mac):
    plan = project.plan()
    mac.fake("gh", "echo \"  - Token scopes: 'repo'\"")
    with pytest.raises(PermanentError, match=r"gh auth refresh .* workflow"):
        project.setup.apply(plan)
    assert project.github.pushes == 0
    assert not {item.name: item for item in project.setup.diagnose(None)}["GitHub"].ok


def test_missing_preset_or_specify_is_explained(project, mac):
    (mac.assets / "spec-factory" / "factory-cycle" / "preset.yml").unlink()
    with pytest.raises(PermanentError, match="preset"):
        project.plan()
    specify_path(mac.factory).unlink()
    with pytest.raises(PermanentError, match="factory install"):
        project.plan()


def test_diagnose(project):
    items = {item.name: item for item in project.setup.diagnose(project.root)}
    assert items["GitHub"].ok and items["Projeto"].detail == "OWNER/demo"
    assert not items["factory.yml"].ok and "prepare este projeto" in str(items["factory.yml"].fix)
    project.setup.apply(project.plan())
    project.merge()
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
