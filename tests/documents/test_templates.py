"""Os modelos da factory, o preset e os leitores falam do mesmo formato."""

from __future__ import annotations

from pathlib import Path

import yaml

from factory.documents import load_scenarios, load_team_build

FIXTURES = Path(__file__).parent / "fixtures" / "templates"
PRESET = Path("spec-kit-preset") / "factory-cycle"


def test_example_team_build_and_scenarios_load(repo: Path) -> None:
    team = load_team_build(FIXTURES / "team-build-template.md")
    assert len(team.stages) == 6
    scenarios = load_scenarios(FIXTURES / "scenarios-template.json")
    assert sum(s.main for s in scenarios) == 1
    assert {s.kind.value for s in scenarios} == {"acceptance", "security"}


def test_plan_command_carries_the_two_formats_verbatim(repo: Path) -> None:
    command = (repo / PRESET / "commands" / "speckit.plan.md").read_text(encoding="utf-8")
    assert (FIXTURES / "team-build-template.md").read_text(encoding="utf-8").rstrip("\n") in command
    assert (FIXTURES / "scenarios-template.json").read_text(encoding="utf-8").rstrip("\n") in command


def test_plan_command_forbids_the_four_extra_files(repo: Path) -> None:
    command = (repo / PRESET / "commands" / "speckit.plan.md").read_text(encoding="utf-8")
    for name in ("research.md", "data-model.md", "contracts/", "quickstart.md"):
        assert f"`{name}`" in command
    assert "Phase 0" not in command


def test_preset_declares_the_pinned_version_and_every_file_it_provides(repo: Path) -> None:
    preset = yaml.safe_load((repo / PRESET / "preset.yml").read_text(encoding="utf-8"))
    assert preset["requires"]["speckit_version"] == "==1.4.9"
    names = {item["name"] for item in preset["provides"]["templates"]}
    assert names == {
        "plan-template",
        "spec-template",
        "tasks-template",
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
