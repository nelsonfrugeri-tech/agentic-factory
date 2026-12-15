"""Este repositório também é um projeto da factory: a configuração e o CI dele seguem o mesmo contrato."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from factory.contracts import INSTALL_COMMAND

ROOT = Path(__file__).parents[2]
CI = ROOT / ".github" / "workflows" / "factory.yml"
PAGES = ROOT / ".github" / "workflows" / "pages.yml"
PINNED = re.compile(r"uses: (\S+@[0-9a-f]{40} # v\S+)")


def test_ci_uses_pinned_actions_and_no_permission_beyond_reading() -> None:
    text = CI.read_text(encoding="utf-8")
    assert len(PINNED.findall(text)) == text.count("uses: ") == 3

    ci = yaml.safe_load(text)
    assert ci["permissions"] == {}
    assert list(ci["jobs"]) == ["factory"]
    job = ci["jobs"]["factory"]
    assert job["name"] == "factory"  # o nome do check que o merge exige
    assert job["permissions"] == {"contents": "read"}
    upload = job["steps"][-1]["with"]
    assert (upload["name"], upload["path"]) == ("coverage-json", "coverage.json")


def test_ci_runs_every_check_of_the_project() -> None:
    """Sem `factory.yml` (spec 004, B-18): a lista é a mesma que o AGENTS.md pede antes de entregar."""
    text = CI.read_text(encoding="utf-8")
    for command in ("uv sync --locked", "uv run mypy", "uv run ruff check", "uv run ruff format --check", "pytest"):
        assert command in text


@pytest.mark.parametrize("module", ["installer", "team-factory", "spec-factory", "src/factory"])
def test_every_module_has_a_short_page(module: str) -> None:
    text = (ROOT / module / "README.md").read_text(encoding="utf-8")
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == ["O que é", "Onde fica", "Quem muda"]
    assert len(text.splitlines()) <= 15
    assert f"({module}/README.md)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_no_text_sends_the_person_to_a_factory_command() -> None:
    """B-32: o caminho é pedir na conversa ou rodar o `curl` de novo. O que já foi decidido não é reescrito."""
    command = re.compile(r"\bfactory[\"'`]?\s+[\"'`]?(?:install|uninstall|doctor|home)\b", re.IGNORECASE)
    assert command.search("rode `factory install`") and command.search("$(factory home)/x")
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True)
    found = []
    for name in listed.stdout.splitlines():
        path = ROOT / name
        if path.is_file() and not name.startswith(("specs/", "tests/", "docs/decisions.md")):
            # `\s` inclui a quebra de linha: um comando partido em duas também conta.
            found += [f"{name}: {match[0]}" for match in command.finditer(path.read_text("utf-8", errors="replace"))]
    assert found == []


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
