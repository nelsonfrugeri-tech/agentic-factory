"""Este repositório também é um projeto da factory: a configuração e o CI dele seguem o mesmo contrato."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
import yaml

from factory.documents import load_factory_config

ROOT = Path(__file__).parents[2]
TEMPLATE = ROOT / "project-kit" / "factory-ci.yml"
CI = ROOT / ".github" / "workflows" / "factory.yml"


def test_factory_yml_is_valid_and_names_what_exists() -> None:
    config = load_factory_config(ROOT / "factory.yml")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert (ROOT / config.lockfile).is_file()
    assert config.delivery.smoke.split()[0] in project["scripts"]
    assert config.delivery.uninstall.split()[-1] == project["name"]
    assert config.delivery.install.endswith("@{ref}")
    assert {".github/**", "factory.yml"} <= set(config.protected_paths)


def test_ci_uses_the_same_pinned_actions_and_permissions_as_the_template() -> None:
    uses = re.compile(r"uses: (\S+@[0-9a-f]{40} # v\S+)")
    text = CI.read_text(encoding="utf-8")
    assert uses.findall(text) == uses.findall(TEMPLATE.read_text(encoding="utf-8"))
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


def test_the_guide_has_the_curl_of_this_version_and_no_uv() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    guide = (ROOT / "docs" / "guide.md").read_text(encoding="utf-8")
    address = f"https://raw.githubusercontent.com/nelsonfrugeri-tech/agentic-factory/v{version}/installer/install.sh"
    assert f"curl -fsSL {address} | sh\n" in guide
    assert re.search(r"\buv\b(?!\.lock)", guide) is None  # `uv.lock` é requisito do projeto, e não da instalação
