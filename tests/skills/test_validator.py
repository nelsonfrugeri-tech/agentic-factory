"""O validador pega o que deve pegar. Cada caso estraga uma coisa de uma skill ou de um agente válido."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from skill_standard import check_agent, check_skill, fixed_choices

REPO = Path(__file__).resolve().parents[2]


def _skill(tmp_path: Path) -> Path:
    folder = tmp_path / "skills" / "implement"
    shutil.copytree(REPO / "team-factory" / "skills" / "implement", folder)
    return folder


def _agent(tmp_path: Path) -> tuple[Path, Path]:
    skills = tmp_path / "skills"
    for name in ("implement", "python", "test", "answer-review", "environment"):
        shutil.copytree(REPO / "team-factory" / "skills" / name, skills / name)
    target = tmp_path / "agents" / "developer-factory.md"
    target.parent.mkdir()
    shutil.copy(REPO / "team-factory" / "agents" / "developer-factory.md", target)
    return target, skills


def _sub(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _few_excuses(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    head, rest = text.split("## Excuses and answers")
    tail = rest.split("## Steps", 1)[1]
    short = "## Excuses and answers\n\n| a | b |\n|---|---|\n| c | d |\n\n## Steps"
    path.write_text(head + short + tail, encoding="utf-8")


SKILL_CASES: list[tuple[str, Callable[[Path], None], str]] = [
    (
        "name diferente da pasta",
        lambda f: _sub(f / "SKILL.md", "name: implement", "name: build"),
        "igual ao nome da pasta",
    ),
    ("name com claude", lambda f: _sub(f / "SKILL.md", "name: implement", "name: claude-implement"), "claude"),
    (
        "campo fora do padrão",
        lambda f: _sub(f / "SKILL.md", "name: implement", "model: x\nname: implement"),
        "fora do padrão",
    ),
    ("sem Do not use", lambda f: _sub(f / "SKILL.md", "Do not use", "Avoid"), "quando não usar"),
    ("sem Use when", lambda f: _sub(f / "SKILL.md", "Use when", "Apply if"), "quando usar"),
    (
        "primeira pessoa",
        lambda f: _sub(f / "SKILL.md", "Produces the smallest", "I produce the smallest"),
        "terceira pessoa",
    ),
    ("sem Done means", lambda f: _sub(f / "SKILL.md", "## Done means", "## Result"), "Done means"),
    (
        "seções fora de ordem",
        lambda f: _sub(
            f / "SKILL.md",
            "## Steps",
            "## Gotchas\n\nx\n\n## Steps",
        ),
        "fora de ordem",
    ),
    ("poucas desculpas", lambda f: _few_excuses(f / "SKILL.md"), "3 desculpas"),
    (
        "modelo fixado",
        lambda f: _sub(f / "SKILL.md", "Make the smallest change", "Use the sonnet model. Make the smallest change"),
        "fixa modelo ou harness",
    ),
    (
        "harness fixado",
        lambda f: _sub(f / "SKILL.md", "Make the smallest change", "Run it in codex. Make the smallest change"),
        "codex",
    ),
    (
        "link quebrado",
        lambda f: _sub(
            f / "SKILL.md", "Make the smallest change", "See [x](references/nope.md). Make the smallest change"
        ),
        "não aponta",
    ),
    (
        "caminho pessoal",
        lambda f: _sub(f / "SKILL.md", "Make the smallest change", "Read /Users/ana/x. Make the smallest change"),
        "caminho pessoal",
    ),
    (
        "arquivo longo",
        lambda f: (f / "SKILL.md").write_text(
            (f / "SKILL.md").read_text(encoding="utf-8") + "\nx" * 200, encoding="utf-8"
        ),
        "linhas",
    ),
    ("YAML inválido", lambda f: _sub(f / "SKILL.md", "name: implement", "name: implement: x"), "YAML"),
]


@pytest.mark.parametrize(("case", "spoil", "expected"), SKILL_CASES, ids=[c[0] for c in SKILL_CASES])
def test_skill_defect_is_found(tmp_path: Path, case: str, spoil: Callable[[Path], None], expected: str) -> None:
    folder = _skill(tmp_path)
    assert check_skill(folder) == []
    spoil(folder)
    assert any(expected in item for item in check_skill(folder)), (case, check_skill(folder))


def test_long_reference_without_index_and_nested_reference_are_found(tmp_path: Path) -> None:
    folder = _skill(tmp_path)
    (folder / "references").mkdir()
    (folder / "references" / "big.md").write_text("# Big\n" + "linha\n" * 120, encoding="utf-8")
    (folder / "references" / "deep").mkdir()
    problems = check_skill(folder)
    assert any("nenhum índice" in p for p in problems)
    assert any("só um nível" in p for p in problems)


AGENT_CASES: list[tuple[str, Callable[[Path], None], str]] = [
    ("campo model", lambda a: _sub(a, "name: developer-factory", "name: developer-factory\nmodel: x"), "`model`"),
    ("falta tools", lambda a: _sub(a, "tools:\n", "tools_x:\n"), "tools"),
    ("tool não neutra", lambda a: _sub(a, "  - shell", "  - Bash"), "não é neutra"),
    ("skill inexistente", lambda a: _sub(a, "  - python", "  - nada"), "não existe"),
    ("skills demais", lambda a: _sub(a, "  - environment", "  - environment\n  - python\n  - test"), "limite"),
    ("nome diferente do arquivo", lambda a: _sub(a, "name: developer-factory", "name: developer"), "nome do arquivo"),
    ("sem aviso de dado", lambda a: _sub(a, "is data", "is text"), "dado"),
    ("modelo no texto", lambda a: _sub(a, "You build what", "As opus you build what"), "opus"),
    ("harness no texto", lambda a: _sub(a, "You build what", "In claude code you build what"), "claude"),
    ("prompt longo", lambda a: a.write_text(a.read_text(encoding="utf-8") + "\nx" * 130, encoding="utf-8"), "linhas"),
]


@pytest.mark.parametrize(("case", "spoil", "expected"), AGENT_CASES, ids=[c[0] for c in AGENT_CASES])
def test_agent_defect_is_found(tmp_path: Path, case: str, spoil: Callable[[Path], None], expected: str) -> None:
    agent, skills = _agent(tmp_path)
    assert check_agent(agent, skills) == []
    spoil(agent)
    assert any(expected in item for item in check_agent(agent, skills)), (case, check_agent(agent, skills))


def test_fixed_choices_ignores_neutral_words() -> None:
    assert fixed_choices("the harness and the model come from the plan") == []
    assert fixed_choices("Use SONNET or GPT-5 in Codex") == ["codex", "gpt-5", "sonnet"]
