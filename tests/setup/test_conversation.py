"""M-04 e spec 004: o conteúdo exato do plugin da conversa, com as duas personas, gerado do team-factory."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from factory.assets import assets_dir
from factory.contracts import AgentRole, PermanentError
from factory.setup.conversation import AGENTS, MAX_DESCRIPTION, MODE_SKILLS, SCOPE_PREFIX, plugin_files

COMMAND = "/opt/factory/bin/factory"
HOME = Path("/opt/factory-home")
VERSION = "0.1.0"
KIT = assets_dir()


def generated(assets: Path = KIT) -> dict[str, bytes]:
    return plugin_files(assets, COMMAND, HOME, VERSION)


def front(text: str) -> tuple[dict[str, object], str]:
    _, header, body = text.split("---\n", 2)
    return yaml.safe_load(header), body


def kit_agent(name: str) -> tuple[dict[str, object], str]:
    return front((KIT / "team-factory" / "agents" / f"{name}.md").read_text(encoding="utf-8"))


def listed_skills() -> list[str]:
    found: dict[str, None] = {}
    for name in AGENTS:
        skills = kit_agent(name)[0]["skills"]
        assert isinstance(skills, list)
        found |= dict.fromkeys(str(skill) for skill in skills)
    return list(found)


# --------------------------------------------------------------------------- o conjunto de arquivos


def test_the_plugin_has_the_two_personas_the_listed_skills_and_the_mcp() -> None:
    files = generated()
    skills = {parts[2] for key in files if (parts := key.split("/"))[:2] == ["agentic-factory", "skills"]}
    assert skills == set(listed_skills()) and {"evidence", "research"} <= skills
    assert [key for key in files if key.startswith("agentic-factory/agents/")] == [
        "agentic-factory/agents/architect-factory.md",
        "agentic-factory/agents/builder-factory.md",
    ]
    others = {key for key in files if not key.startswith(("agentic-factory/agents/", "agentic-factory/skills/"))}
    assert others == {
        ".claude-plugin/marketplace.json",
        "agentic-factory/.claude-plugin/plugin.json",
        "agentic-factory/.mcp.json",
    }


def test_no_agent_or_skill_of_the_run_reaches_the_conversation() -> None:
    files = generated()
    shipped_skills = {key.split("/")[2] for key in files if key.startswith("agentic-factory/skills/")}
    assert not shipped_skills & {"review", "implement", "test", "security-review", "environment", "python"}
    assert not any(f"agents/{name}.md" in key for key in files for name in (*AgentRole, "architect"))


def test_every_skill_file_of_the_listed_skills_is_shipped_unchanged_except_the_description() -> None:
    files = generated()
    for skill in listed_skills():
        source = KIT / "team-factory" / "skills" / skill
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            if not path.is_file() or relative.parts[0] == "evals" or "__pycache__" in relative.parts:
                continue
            if relative.name == "SKILL.md":
                continue
            assert files[f"agentic-factory/skills/{skill}/{relative.as_posix()}"] == path.read_bytes()


# --------------------------------------------------------------------------- manifestos e MCP


def test_marketplace_plugin_and_mcp_are_exact() -> None:
    files = generated()
    assert json.loads(files[".claude-plugin/marketplace.json"]) == {
        "name": "agentic-factory",
        "description": "Factory instalada neste Mac",
        "owner": {"name": "agentic-factory"},
        "plugins": [{"name": "agentic-factory", "source": "./agentic-factory"}],
    }
    assert json.loads(files["agentic-factory/.claude-plugin/plugin.json"]) == {
        "name": "agentic-factory",
        "version": "0.1.0",
        "description": "Conversa com a agentic-factory",
    }
    assert json.loads(files["agentic-factory/.mcp.json"]) == {
        "mcpServers": {"builder-factory": {"command": COMMAND, "args": ["mcp"], "env": {"FACTORY_HOME": str(HOME)}}}
    }


def test_the_version_comes_from_the_caller() -> None:
    files = plugin_files(KIT, COMMAND, HOME, "7.8.9")
    assert json.loads(files["agentic-factory/.claude-plugin/plugin.json"])["version"] == "7.8.9"


# --------------------------------------------------------------------------- as personas


@pytest.mark.parametrize("name", AGENTS)
def test_conversation_agents_have_no_tools_and_keep_the_rest(name: str) -> None:
    kit_fields, kit_body = kit_agent(name)
    fields, body = front(generated()[f"agentic-factory/agents/{name}.md"].decode())
    assert "tools" in kit_fields and "tools" not in fields
    assert fields == {key: value for key, value in kit_fields.items() if key != "tools"}
    assert body == kit_body


def test_the_builder_is_the_main_agent_and_the_architect_is_its_helper() -> None:
    builder = str(kit_agent("builder-factory")[0]["description"])
    assert "main agent" in builder and "Do not use as a delegated helper" in builder
    assert not re.search(r"^- Call `architect`", (KIT / "team-factory" / "agents" / "architect-factory.md").read_text(
        encoding="utf-8"), re.MULTILINE)  # fmt: skip


# --------------------------------------------------------------------------- as skills de apoio


@pytest.mark.parametrize("skill", ["evidence", "research"])
def test_support_skills_only_act_in_a_factory_conversation(skill: str) -> None:
    source = (KIT / "team-factory" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    kit_fields, kit_body = front(source)
    text = generated()[f"agentic-factory/skills/{skill}/SKILL.md"].decode()
    fields, body = front(text)
    assert str(fields["description"]).startswith("Only in a conversation with the agentic-factory. ")
    assert fields["description"] == SCOPE_PREFIX + str(kit_fields["description"])
    assert len(str(fields["description"])) <= MAX_DESCRIPTION == 1024
    assert {k: v for k, v in fields.items() if k != "description"} == {
        k: v for k, v in kit_fields.items() if k != "description"
    }
    assert body == kit_body
    assert not str(kit_fields["description"]).startswith("Only during")  # o arquivo do kit não muda


def test_the_mode_skills_are_shipped_byte_for_byte() -> None:
    files = generated()
    modes = [skill for skill in listed_skills() if skill in MODE_SKILLS]
    assert modes
    for skill in modes:
        source = KIT / "team-factory" / "skills" / skill / "SKILL.md"
        assert files[f"agentic-factory/skills/{skill}/SKILL.md"] == source.read_bytes()


# --------------------------------------------------------------------------- saída determinística


def test_output_is_deterministic_and_has_no_hidden_or_cache_files() -> None:
    first, second = generated(), generated()
    assert first == second and list(first) == sorted(first)
    for key in first:
        parts = key.split("/")
        hidden = [p for p in parts if p.startswith(".") and p not in (".claude-plugin", ".mcp.json")]
        assert not hidden, key
        assert "__pycache__" not in parts and "evals" not in parts and not key.endswith(".pyc"), key
    assert all(isinstance(value, bytes) for value in first.values())


def kit(tmp_path: Path, skills: dict[str, str] | None = None, listed: str = "[evidence, discovery]") -> Path:
    assets = tmp_path / "assets"
    agents = assets / "team-factory" / "agents"
    agents.mkdir(parents=True)
    for name, chosen in (("architect-factory", listed), ("builder-factory", "[discovery]")):
        (agents / f"{name}.md").write_text(
            f"---\nname: {name}\ndescription: Leads. Use when x.\ntools:\n  - read\nskills: {chosen}\n---\n\n# D\n",
            encoding="utf-8",
        )
    for name, description in (
        skills or {"evidence": "Keeps claims. Use when x.", "discovery": "Leads. Use when y."}
    ).items():
        folder = assets / "team-factory" / "skills" / name
        (folder / "references").mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n\n# S\n", encoding="utf-8"
        )
        (folder / "references" / "a.md").write_text("a\n", encoding="utf-8")
    return assets


def test_only_shipped_files_of_a_skill_are_copied(tmp_path: Path) -> None:
    assets = kit(tmp_path)
    folder = assets / "team-factory" / "skills" / "evidence"
    for hidden in (".DS_Store", ".gitkeep", "__pycache__/x.pyc", "evals/e.json", "references/.hidden", "tool.pyc"):
        (folder / hidden).parent.mkdir(exist_ok=True)
        (folder / hidden).write_text("x", encoding="utf-8")
    keys = [key for key in generated(assets) if key.startswith("agentic-factory/skills/evidence/")]
    assert keys == ["agentic-factory/skills/evidence/SKILL.md", "agentic-factory/skills/evidence/references/a.md"]


def test_generating_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assets = kit(tmp_path)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    generated(assets)
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*") if "cwd" not in p.parts) == before
    assert list(elsewhere.iterdir()) == []


def test_description_with_a_colon_stays_valid_yaml(tmp_path: Path) -> None:
    assets = kit(tmp_path, {"evidence": "'Keeps claims: all of them. Use when x.'", "discovery": "Leads."})
    fields, _ = front(generated(assets)["agentic-factory/skills/evidence/SKILL.md"].decode())
    assert fields["description"] == SCOPE_PREFIX + "Keeps claims: all of them. Use when x."


def test_description_is_not_prefixed_twice(tmp_path: Path) -> None:
    assets = kit(tmp_path, {"evidence": f"'{SCOPE_PREFIX}Keeps claims.'", "discovery": "Leads."})
    fields, _ = front(generated(assets)["agentic-factory/skills/evidence/SKILL.md"].decode())
    assert fields["description"] == f"{SCOPE_PREFIX}Keeps claims."


# --------------------------------------------------------------------------- erros claros


def test_description_at_the_limit_passes_and_one_over_fails(tmp_path: Path) -> None:
    room = MAX_DESCRIPTION - len(SCOPE_PREFIX)
    ok = kit(tmp_path / "ok", {"evidence": "a" * room, "discovery": "d"})
    fields, _ = front(generated(ok)["agentic-factory/skills/evidence/SKILL.md"].decode())
    assert len(str(fields["description"])) == MAX_DESCRIPTION
    over = kit(tmp_path / "over", {"evidence": "a" * (room + 1), "discovery": "d"})
    with pytest.raises(PermanentError, match=r"evidence.*1025.*1024"):
        generated(over)


@pytest.mark.parametrize("name", AGENTS)
def test_missing_conversation_agent(tmp_path: Path, name: str) -> None:
    assets = kit(tmp_path)
    (assets / "team-factory" / "agents" / f"{name}.md").unlink()
    with pytest.raises(PermanentError, match=rf"{name}\.md.*reinstale a factory"):
        generated(assets)


def test_missing_skill_names_the_skill(tmp_path: Path) -> None:
    assets = kit(tmp_path, listed="[evidence, discovery, research]")
    with pytest.raises(PermanentError, match=r"team-factory/skills/research/SKILL\.md.*reinstale a factory"):
        generated(assets)


@pytest.mark.parametrize("listed", ["[]", "x", "[../evidence]", "[Evidence]", "[1]"])
def test_bad_skill_list(tmp_path: Path, listed: str) -> None:
    with pytest.raises(PermanentError, match="skills"):
        generated(kit(tmp_path, listed=listed))


@pytest.mark.parametrize("content", ["sem cabecalho", "---\nname: [\n---\n", "---\n- a\n---\n", "---\nname: x\n"])
def test_unreadable_conversation_agent(tmp_path: Path, content: str) -> None:
    assets = kit(tmp_path)
    (assets / "team-factory" / "agents" / "architect-factory.md").write_text(content, encoding="utf-8")
    with pytest.raises(PermanentError, match=r"architect-factory\.md"):
        generated(assets)


@pytest.mark.parametrize("header", ["name: evidence", "name: evidence\ndescription:", "name: [", "- a"])
def test_skill_without_a_usable_description(tmp_path: Path, header: str) -> None:
    assets = kit(tmp_path)
    (assets / "team-factory" / "skills" / "evidence" / "SKILL.md").write_text(
        f"---\n{header}\n---\n\n# S\n", encoding="utf-8"
    )
    with pytest.raises(PermanentError, match=r"evidence/SKILL\.md"):
        generated(assets)


def test_skill_file_that_is_not_text(tmp_path: Path) -> None:
    assets = kit(tmp_path)
    (assets / "team-factory" / "skills" / "evidence" / "SKILL.md").write_bytes(b"\xff\xfe")
    with pytest.raises(PermanentError, match=r"evidence/SKILL\.md"):
        generated(assets)


def test_missing_kit(tmp_path: Path) -> None:
    with pytest.raises(PermanentError, match="reinstale a factory"):
        generated(tmp_path / "nada")


@pytest.mark.parametrize(
    ("command", "home", "version"),
    [("factory", HOME, VERSION), ("", HOME, VERSION), (COMMAND, Path("home"), VERSION), (COMMAND, HOME, " ")],
)
def test_bad_arguments(command: str, home: Path, version: str) -> None:
    with pytest.raises(PermanentError):
        plugin_files(KIT, command, home, version)
