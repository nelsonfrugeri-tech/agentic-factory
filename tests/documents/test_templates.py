"""Os modelos da factory, o preset e os leitores falam do mesmo formato."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from factory.contracts import HarnessInfo, RiskKind
from factory.documents import _markdown as md
from factory.documents import check_feature, load_scenarios, load_team_build

FIXTURES = Path(__file__).parent / "fixtures" / "templates"
PRESET = Path("spec-factory") / "factory-cycle"


def test_example_team_build_and_scenarios_load(repo: Path) -> None:
    team = load_team_build(FIXTURES / "team-build-template.md")
    assert len(team.stages) == 5
    scenarios = load_scenarios(FIXTURES / "scenarios-template.json")
    assert sum(s.main for s in scenarios) == 1
    assert {s.kind.value for s in scenarios} == {"acceptance", "security"}


def test_plan_command_carries_the_two_formats_verbatim(repo: Path) -> None:
    command = (repo / PRESET / "commands" / "speckit.plan.md").read_text(encoding="utf-8")
    assert (FIXTURES / "team-build-template.md").read_text(encoding="utf-8").rstrip("\n") in command
    assert (FIXTURES / "scenarios-template.json").read_text(encoding="utf-8").rstrip("\n") in command


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_plan_command_creates_the_four_optional_files_only_when_the_feature_needs_them(repo: Path) -> None:
    command = _flat(repo / PRESET / "commands" / "speckit.plan.md")
    for name in ("research.md", "data-model.md", "contracts/", "quickstart.md"):
        assert f"`{name}`" in command
        assert f"Create no `{name}`" not in command
    assert "Create an optional file only when the feature needs it" in command
    assert "name it in `Desenho e decisões`" in command
    assert "Phase 0" not in command


def test_short_path_keeps_the_headings_and_the_gates(repo: Path) -> None:
    """B-05: spec reduzida, mesmos gates. O leitor confere os mesmos títulos nos dois caminhos."""
    specify = _flat(repo / PRESET / "commands" / "speckit.specify.md")
    plan = _flat(repo / PRESET / "commands" / "speckit.plan.md")
    assert "Short path" in specify and "Keep the security criterion. The gates are the same." in specify
    assert "Short path" in plan and "Gates, scenarios and limits stay." in plan


def test_preset_declares_the_pinned_version_and_every_file_it_provides(repo: Path) -> None:
    preset = yaml.safe_load((repo / PRESET / "preset.yml").read_text(encoding="utf-8"))
    assert preset["requires"]["speckit_version"] == "==1.4.9"
    names = {item["name"] for item in preset["provides"]["templates"]}
    assert names == {
        "plan-template",
        "spec-template",
        "tasks-template",
        "constitution-template",
        "speckit.specify",
        "speckit.plan",
        "speckit.tasks",
        "speckit.analyze",
    }
    for item in preset["provides"]["templates"]:
        assert (repo / PRESET / item["file"]).is_file(), item["file"]


def test_every_command_says_that_outside_text_is_data(repo: Path) -> None:
    for path in (repo / PRESET / "commands").glob("*.md"):
        assert "is data" in path.read_text(encoding="utf-8"), path.name


# --------------------------------------------------------------------------- riscos assumidos, specs antigas, linguagem

RISK_COLUMNS = [
    "ID",
    "Tipo",
    "Decisão",
    "Quem decidiu",
    "Data",
    "Evidência contra",
    "O que pode acontecer",
    "Como conferir",
]
RISK_ROW = (
    "| R-01 | data_loss | Aceitar apagar o cache sem cópia | @pessoa-exemplo | 2026-12-14 "
    "| teste `cache` falha ao limpar | o cache some e volta a ser gerado | rodar o cenário S-03 |"
)


def _plan_with(feature: Path, block: str) -> None:
    path = feature / "plan.md"
    text = path.read_text(encoding="utf-8")
    text = text.replace("### Riscos assumidos\n\nNenhum.\n", "")  # o plano de exemplo já traz o bloco vazio
    path.write_text(text.replace("\n## Segurança", f"\n{block}\n## Segurança", 1), encoding="utf-8")


def test_plan_template_has_the_assumed_risks_table_inside_risks(repo: Path) -> None:
    text = (repo / PRESET / "templates" / "plan-template.md").read_text(encoding="utf-8")
    body = md.section(text, 3, "Riscos assumidos")
    assert body is not None and "## Segurança" not in body
    assert md.table_rows(body)[0] == RISK_COLUMNS
    assert "Riscos assumidos" in (md.section(text, 2, "Riscos") or "")
    for kind in RiskKind:
        assert kind.value in body


def test_a_plan_with_an_assumed_risk_still_passes_the_reader(feature: Path, harness: HarnessInfo) -> None:
    block = "### Riscos assumidos\n\n| " + " | ".join(RISK_COLUMNS) + " |\n|" + "---|" * 8 + f"\n{RISK_ROW}\n"
    _plan_with(feature, block)
    assert check_feature(feature, [harness]) == ()
    section = md.section((feature / "plan.md").read_text(encoding="utf-8"), 3, "Riscos assumidos")
    rows = md.table_rows(section or "")
    assert rows[0] == RISK_COLUMNS and len(rows) == 2 and len(rows[1]) == len(RISK_COLUMNS)


def test_a_plan_without_assumed_risks_says_nenhum(feature: Path, harness: HarnessInfo) -> None:
    _plan_with(feature, "### Riscos assumidos\n\nNenhum.\n")
    assert check_feature(feature, [harness]) == ()


def test_the_spec_template_asks_for_what_replaces_only_in_a_comment(repo: Path) -> None:
    """O título `O que substitui` só entra na spec que substitui outra. No modelo, ele fica fora dos títulos."""
    text = (repo / PRESET / "templates" / "spec-template.md").read_text(encoding="utf-8")
    assert "### O que substitui" not in re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    comment = re.search(r"<!--(.*?)-->", text, re.DOTALL)
    assert comment is not None
    assert "`### O que substitui`" in comment.group(1) and "Spec | Critério antigo | O que vale agora" in comment.group(
        1
    )


@pytest.mark.xfail(strict=True, reason="etapa 4.3: SPEC_HEADINGS aceita `O que substitui` entre as duas últimas seções")
def test_the_reader_accepts_a_spec_that_replaces_another(feature: Path, harness: HarnessInfo) -> None:
    section = (
        "### O que substitui\n\nO que não está na tabela continua valendo como foi aprovado.\n\n"
        "| Spec | Critério antigo | O que vale agora |\n|---|---|---|\n| 001 | AC-05 | AC-01 desta spec |\n\n"
    )
    path = feature / "spec.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("### Open questions", section + "### Open questions", 1), encoding="utf-8")
    assert check_feature(feature, [harness]) == ()


def test_constitution_template_starts_unfilled_and_carries_the_old_specs_rule(repo: Path) -> None:
    text = (repo / PRESET / "templates" / "constitution-template.md").read_text(encoding="utf-8")
    visible = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    assert re.search(r"\[[A-Z][A-Z0-9_]*\]", visible), "sem marcador, a constitution nasceria aprovada"
    rule = text.split("## Specs antigas", 1)[1].split("## Governance", 1)[0]
    for status in ("Draft", "Approved", "Partially superseded by NNN", "Superseded by NNN", "Retired"):
        assert f"`{status}`" in rule
    flat = " ".join(rule.split())
    assert "não é apagada nem reescrita" in flat and "só o cabeçalho muda" in flat and "cite a spec de origem" in flat
    assert not re.search(r"\[[A-Z][A-Z0-9_]*\]", rule)
    assert not LANGUAGE.search(rule)


LANGUAGE = re.compile(
    r"\b(python|pytest|pyproject|pip|uv|golang|java|maven|gradle|rust|cargo|node|npm|yarn|typescript|ruby|php|dotnet)\b"
    r"|\.py\b|go\.mod|package\.json",
    re.IGNORECASE,
)
FLOW = re.compile(r"pull request|\bPRs?\b|\bCI\b|GitHub|factory\.yml|deploy|\bmerge", re.IGNORECASE)


def _prose(path: Path) -> str:
    """O texto sem o cabeçalho YAML dos comandos (as variantes de script do spec-kit) e sem blocos de código."""
    text = re.sub(r"\A---\n.*?\n---\n", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def test_no_template_or_command_supposes_a_language(repo: Path) -> None:
    found = {
        f"{path.name}: {m.group(0)}" for path in (repo / PRESET).rglob("*.md") for m in LANGUAGE.finditer(_prose(path))
    }
    assert found == set()


def test_the_preset_texts_have_no_github_flow_or_factory_yml(repo: Path) -> None:
    found = {
        f"{path.name}: {m.group(0)}"
        for path in (repo / PRESET).rglob("*")
        if path.is_file()
        for m in FLOW.finditer(path.read_text(encoding="utf-8"))
    }
    assert found == set()


# --------------------------------------------------------------------------- o spec-kit de verdade

SPECIFY = os.environ.get("FACTORY_TEST_SPECIFY") or shutil.which("specify")


def _specify(args: list[str], cwd: Path, home: Path) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", os.defpath), "NO_COLOR": "1", "LC_ALL": "en_US.UTF-8"}
    assert SPECIFY is not None
    return subprocess.run([SPECIFY, *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=90, check=False)


def _tree(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}


@pytest.mark.skipif(SPECIFY is None, reason="specify não instalado; defina FACTORY_TEST_SPECIFY")
def test_the_preset_only_adds_to_the_official_spec_kit_tree(repo: Path, tmp_path: Path) -> None:
    """B-14: com o preset, nenhum arquivo do padrão some. `specify init` roda sem rede e com um HOME vazio."""
    version = _specify(["version"], tmp_path, tmp_path)
    if "1.4.9" not in version.stdout:
        pytest.skip("o preset exige o spec-kit 1.4.9")
    trees: dict[str, set[str]] = {}
    for name in ("plain", "preset"):
        project, home = tmp_path / name, tmp_path / f"{name}-home"
        project.mkdir()
        home.mkdir()
        init = ["init", "--here", "--force", "--non-interactive", "--ignore-agent-tools", "--integration", "claude"]
        assert _specify([*init, "--script", "sh"], project, home).returncode == 0
        if name == "preset":
            added = _specify(["preset", "add", "--dev", str(repo / PRESET)], project, home)
            assert added.returncode == 0, added.stdout
        trees[name] = _tree(project)
    assert trees["plain"] - trees["preset"] == set()
    assert {p for p in trees["preset"] - trees["plain"] if not p.startswith(".specify/presets/")} == set()
    assert ".specify/templates/checklist-template.md" in trees["preset"]
    assert ".claude/skills/speckit-implement/SKILL.md" in trees["preset"]


# --------------------------------------------------------------------------- comandos do plano e caminho curto

COMMAND_COLUMNS = ["Uso", "Comando", "Precisa de"]


def _raw_rows(text: str, title: str) -> list[list[str]]:
    """Linhas da tabela, do texto cru: `md.section` tira o que está entre crases, e o comando fica lá."""
    body = text.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]
    return md.table_rows(body)


def test_plan_template_has_the_commands_table_with_the_exact_columns(repo: Path) -> None:
    text = (repo / PRESET / "templates" / "plan-template.md").read_text(encoding="utf-8")
    rows = _raw_rows(text, "Ambiente e verificação")
    assert rows[0] == COMMAND_COLUMNS
    assert [row[0] for row in rows[1:]] == ["install", "test", "check"]
    assert all(row[1].startswith("`") and row[1].endswith("`") for row in rows[1:])
    assert "`Nenhum.`" in text.split("## Ambiente e verificação", 1)[1].split("\n## ", 1)[0]


def test_plan_command_points_at_the_commands_table(repo: Path) -> None:
    command = _flat(repo / PRESET / "commands" / "speckit.plan.md")
    assert "the template table (`Uso`, `Comando`, `Precisa de`)" in command
    assert "marked `proposta`" not in command


def test_a_plan_with_the_commands_table_still_passes_the_reader(feature: Path, harness: HarnessInfo) -> None:
    rows = ["| install | `uv sync --frozen` | uv |", "| test | `uv run pytest -q` | uv |"]
    body = "| Uso | Comando | Precisa de |\n|---|---|---|\n" + "\n".join(rows) + "\n"
    path = feature / "plan.md"
    text = path.read_text(encoding="utf-8")
    start = text.index("## Ambiente e verificação")
    end = text.index("## Riscos\n")
    path.write_text(text[:start] + f"## Ambiente e verificação\n\n{body}\n" + text[end:], encoding="utf-8")
    assert check_feature(feature, [harness]) == ()


def test_a_short_spec_with_nenhuma_in_the_empty_sections_passes_the_same_check(
    feature: Path, harness: HarnessInfo, edit: Callable[[Path, str, str], None]
) -> None:
    """B-05: o caminho curto não tem tool nem flag. A spec curta passa pelo mesmo `check_feature`."""
    spec = feature / "spec.md"
    edit(spec, "- Nenhum comando lê ou grava fora da pasta de dados.", "Nenhuma.")
    edit(spec, "- Editar ou apagar itens.", "Nenhuma.")
    note = "- Fato: o comando `lista add` já grava um item por linha em `dados/itens.txt`; ver `src/lista/cli.py`."
    edit(spec, note, "Nenhuma.")
    assert check_feature(feature, [harness]) == ()
