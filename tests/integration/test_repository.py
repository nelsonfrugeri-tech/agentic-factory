"""Este repositório também é um projeto da factory: a configuração e o CI dele seguem o mesmo contrato."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

from factory.assets import INSTALL_COMMAND
from factory.documents import load_factory_config

ROOT = Path(__file__).parents[2]
TEMPLATE = ROOT / "project-kit" / "factory-ci.yml"
CI = ROOT / ".github" / "workflows" / "factory.yml"
PAGES = ROOT / ".github" / "workflows" / "pages.yml"
PINNED = re.compile(r"uses: (\S+@[0-9a-f]{40} # v\S+)")


def test_factory_yml_is_valid_and_names_what_exists() -> None:
    config = load_factory_config(ROOT / "factory.yml")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert (ROOT / config.lockfile).is_file()
    assert config.delivery.smoke.split()[0] in project["scripts"]
    assert config.delivery.uninstall == ""
    assert {".github/**", "factory.yml"} <= set(config.protected_paths)


def test_ci_uses_the_same_pinned_actions_and_permissions_as_the_template() -> None:
    text = CI.read_text(encoding="utf-8")
    assert PINNED.findall(text) == PINNED.findall(TEMPLATE.read_text(encoding="utf-8"))
    assert text.count("uses: ") == 3

    ci = yaml.safe_load(text)
    assert ci["permissions"] == {}
    assert list(ci["jobs"]) == ["factory"]
    job = ci["jobs"]["factory"]
    assert job["name"] == "factory"  # o nome do check que o merge exige
    assert job["permissions"] == {"contents": "read"}
    upload = job["steps"][-1]["with"]
    assert (upload["name"], upload["path"]) == ("coverage-json", "coverage.json")


def test_ci_runs_every_check_of_factory_yml() -> None:
    config = load_factory_config(ROOT / "factory.yml")
    text = CI.read_text(encoding="utf-8")
    assert all(command in text for command in (config.install, *config.checks))


@pytest.mark.parametrize("module", ["installer", "agent-kit", "spec-kit-preset", "project-kit", "src/factory"])
def test_every_module_has_a_short_page(module: str) -> None:
    text = (ROOT / module / "README.md").read_text(encoding="utf-8")
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == ["O que é", "Onde fica", "Quem muda"]
    assert len(text.splitlines()) <= 15
    assert f"({module}/README.md)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_own_delivery_installs_in_the_root_in_use(tmp_path: Path) -> None:
    """Roda o comando do factory.yml como o executor, com um `uv` falso."""
    root, programs, calls = tmp_path / "raiz", tmp_path / "bin", tmp_path / "calls"
    for folder in (programs, root / "program" / "agentic-factory" / "bin"):
        folder.mkdir(parents=True)
    for path in (programs / "uv", root / "program" / "agentic-factory" / "bin" / "factory"):
        path.write_text('#!/bin/sh\necho "$0 $* [$UV_TOOL_DIR] [$UV_PYTHON_INSTALL_DIR]" >> "$CALLS"\n')
        path.chmod(0o755)
    env = {"PATH": f"{programs}:/usr/bin:/bin", "FACTORY_HOME": str(root), "CALLS": str(calls)}
    command = load_factory_config(ROOT / "factory.yml").delivery.install
    argv = [part.replace("{ref}", "a" * 40) for part in shlex.split(command)]
    subprocess.run(argv, env=env, check=True, timeout=30)
    installed, configured = calls.read_text().splitlines()
    assert installed.startswith(f"{programs}/uv tool install --force --link-mode copy --managed-python")
    assert installed.endswith(
        f"git+https://github.com/nelsonfrugeri-tech/agentic-factory@{'a' * 40} [{root}/program] [{root}/python]"
    )
    assert configured == f"{root}/program/agentic-factory/bin/factory install --yes [] []"


# --------------------------------------------------------------------------- endereço do instalador


def test_the_site_is_only_the_installer_with_the_commit_inside(tmp_path: Path) -> None:
    """Roda o passo do workflow em um repositório temporário."""
    text = PAGES.read_text(encoding="utf-8")
    assert len(PINNED.findall(text)) == text.count("uses: ") == 3
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {}
    assert workflow[True] == {"push": {"tags": ["v[0-9]+.[0-9]+.[0-9]+", "v0.1.0-rc.*"]}}  # `on` vira True no YAML
    (build, upload) = workflow["jobs"]["publish"]["steps"][1:3]
    assert upload["with"] == {"path": "site"}

    (tmp_path / "installer").mkdir()
    script = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
    (tmp_path / "installer" / "install.sh").write_text(script, encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}
    commit = "git init -q . && git add . && git -c user.name=t -c user.email=t@example.invalid commit -qm x"
    for command in (commit, build["run"]):
        subprocess.run(["/bin/sh", "-ec", command], cwd=tmp_path, env=env, check=True, timeout=60)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, env=env, capture_output=True, text=True).stdout
    assert [path.name for path in (tmp_path / "site").iterdir()] == ["index.html"]
    page = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert page == script.replace('REF="@REF@"', f'REF="{sha.strip()}"')


def test_the_guide_has_the_same_command_as_the_messages() -> None:
    guide = (ROOT / "docs" / "guide.md").read_text(encoding="utf-8")
    assert f"```sh\n{INSTALL_COMMAND}\n```" in guide
    assert len(re.findall(r"curl ", guide)) == 1


def test_every_address_is_of_our_account() -> None:
    """Quem controla o endereço controla o que roda no Mac: `agentic-factory` é o nome do projeto, e não da conta."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    other = re.compile(r"github(?:usercontent)?\.com[/:]agentic-factory/|//agentic-factory\.github\.io")
    for name in filter(None, listed.split("\0")):
        path = ROOT / name
        if path.is_file() and path != Path(__file__):
            assert other.search(path.read_text(encoding="utf-8", errors="replace")) is None, name
