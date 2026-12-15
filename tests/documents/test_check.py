from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from factory.contracts import HarnessInfo
from factory.documents import _markdown as md
from factory.documents import check_feature
from factory.documents.check import PLAN_HEADINGS, SPEC_HEADINGS, TASKS_HEADINGS

Edit = Callable[[Path, str, str], None]
FILES = ("spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json")
PRESET_TEMPLATES = Path("spec-factory") / "factory-cycle" / "templates"
FIXTURES = Path(__file__).parent / "fixtures" / "templates"


def _problems(feature: Path, harness: HarnessInfo) -> tuple[str, ...]:
    return check_feature(feature, [harness])


def test_a_complete_feature_is_ready(feature: Path, harness: HarnessInfo) -> None:
    assert _problems(feature, harness) == ()


def test_every_problem_names_a_file_and_how_to_fix(feature: Path, harness: HarnessInfo, edit: Edit) -> None:
    edit(feature / "plan.md", "Total | - | - | - | 10 | 25 | 60 | 28", "Total | - | - | - | 10 | 25 | 61 | 90")
    edit(feature / "spec.md", "Owner: @pessoa-exemplo", "Owner:")
    found = _problems(feature, harness)
    assert found
    assert all("Como corrigir:" in item and item.split(",")[0].endswith((".md", ".json")) for item in found)


T2_ROW = "| T2 | software-engineer | claude-code, sonnet, high | cenário de segurança | 5 | 10 | 20 | 11 |"
CASES: list[tuple[str, str, str, str, str]] = [
    # (arquivo, trecho antigo, trecho novo, texto esperado no problema, nome do caso)
    ("spec.md", "Owner: @pessoa-exemplo", "Owner:", "Owner", "campo do cabeçalho vazio"),
    ("spec.md", "- Nenhum comando lê", "- [descrever]", "descrever", "marcador deixado na spec"),
    ("spec.md", "- Nenhuma.", "- TODO", "TODO", "TODO deixado"),
    ("plan.md", "Nenhum. É o primeiro run.", "", "Aprendizados usados", "seção vazia"),
    ("plan.md", "| o comando diz que não há itens e sai com 0 |", "|  |", "célula vazia", "célula vazia"),
    ("plan.md", "| 5 | 15 | 40 | 18 |", "| 5 | 15 | 40 | 30 |", "esperado 30", "esperado errado"),
    ("plan.md", "| 10 | 25 | 60 | 28 |", "| 10 | 25 | 70 | 28 |", "total pessimista", "total errado"),
    (
        "plan.md",
        T2_ROW,
        T2_ROW + "\n| T9 | architect | claude-code, sonnet, high | sobra | 1 | 1 | 1 | 1 |",
        "T9",
        "tarefa que não está no time",
    ),
    (
        "plan.md",
        "| T1 | software-engineer | claude-code, sonnet, high | mudança pequena e testável | 5 | 15 | 40 | 18 |",
        "| T1 | software-engineer | claude-code, sonnet, high | mudança pequena e testável | 6 | 15 | 40 | 18 |",
        "minutos",
        "minutos diferentes do time",
    ),
    ("plan.md", "Rodadas antes de parar: 5", "Rodadas antes de parar: 9", "9 rodadas", "limite de rodadas diferente"),
    ("plan.md", "antes de parar: 510 min", "antes de parar: 8,5 h", "Tempo de agente", "limite em horas"),
    ("plan.md", "uat_gate = manual", "uat_gate = talvez", "gates", "gate inválido"),
    ("plan.md", "Status: rascunho", "Status: pronto", "linha de status", "status do plano inválido"),
    (
        "plan.md",
        "| O arquivo de dados não existe | o comando diz que não há itens e sai com 0 |\n",
        "",
        "Riscos",
        "sem riscos",
    ),
    (
        "plan.md",
        "| Caminho com `..` sai da pasta de dados | pedir `lista ver ../segredo` e esperar recusa | S-02 |\n",
        "",
        "Segurança",
        "sem risco de segurança",
    ),
    ("plan.md", "| S-02 |", "| nenhum |", "S-02", "teste de segurança fora do plano"),
    ("plan.md", "## Segurança", "## Segurança e abuso", "títulos", "título trocado"),
    ("tasks.md", "- [ ] T003 (AC-02)", "- [ ] T005 (AC-02)", "ids", "ids fora de sequência"),
    (
        "tasks.md",
        "T003 (AC-02) Recusar nome com `..` em `src/lista/cli.py` e testar em `tests/test_ver.py`",
        "T003 Recusar nome com `..` em `src/lista/cli.py` e testar em `tests/test_ver.py`",
        "AC-02",
        "critério sem tarefa",
    ),
    (
        "tasks.md",
        "| AC-02 | T003 | cenário S-02 |\n",
        "",
        "Cobertura dos critérios",
        "critério fora da tabela de cobertura",
    ),
    ("tasks.md", "T002 (AC-01)", "T002 (AC-07)", "AC-07", "tarefa cita critério que não existe"),
    ("scenarios.json", '"main": false', '"main": true', "2 cenários `main`", "dois cenários main"),
    ("scenarios.json", '"main": true', '"main": false', "0 cenários `main`", "nenhum cenário main"),
    (
        "scenarios.json",
        '"kind": "security"',
        '"kind": "acceptance"',
        "cenário de segurança",
        "sem cenário de segurança",
    ),
    ("scenarios.json", '"criterion": "AC-02"', '"criterion": "AC-01"', "AC-02", "critério sem cenário"),
    ("scenarios.json", '"command": ["python3", "bin/lista", "ver"]', '"command": []', "command", "aceite sem comando"),
    (
        "team-build.md",
        "model: sonnet, effort: high}\n  reviewer",
        "model: session, effort: high}\n  reviewer",
        "session",
        "modelo session",
    ),
    (
        "team-build.md",
        "limits: {max_rounds: 5, max_agent_minutes: 510}",
        "limits: {max_rounds: 5, max_agent_minutes: 400}",
        "400",
        "limite de minutos diferente do plano",
    ),
]


@pytest.mark.parametrize(("name", "old", "new", "expected", "case"), CASES, ids=[c[4] for c in CASES])
def test_problem_is_found_with_file_and_fix(
    feature: Path, harness: HarnessInfo, edit: Edit, name: str, old: str, new: str, expected: str, case: str
) -> None:
    edit(feature / name, old, new)
    found = _problems(feature, harness)
    hits = [item for item in found if expected in item]
    assert hits, found
    assert all(item.startswith(FILES) for item in hits), hits
    assert all("Como corrigir:" in item for item in found)


def test_unavailable_harness_and_model_and_effort_are_named(feature: Path, harness: HarnessInfo) -> None:
    gone = dataclasses.replace(harness, available=False)
    assert any("harness `claude-code` não está disponível" in p for p in _problems(feature, gone))
    assert any("não está disponível" in p for p in check_feature(feature, []))
    no_model = dataclasses.replace(harness, models=("opus",))
    found = _problems(feature, no_model)
    assert any("modelo `sonnet`" in p and "Disponíveis: opus" in p for p in found)
    no_effort = dataclasses.replace(harness, efforts=("low",))
    assert any("esforço `high`" in p for p in _problems(feature, no_effort))
    logged_out = dataclasses.replace(harness, logged_in=False)
    assert any("login" in p for p in _problems(feature, logged_out))
    missing = dataclasses.replace(harness, missing=("saída estruturada",))
    assert any("saída estruturada" in p for p in _problems(feature, missing))


def test_login_not_informed_is_not_a_problem(feature: Path, harness: HarnessInfo) -> None:
    assert _problems(feature, dataclasses.replace(harness, logged_in=None)) == ()


def test_missing_files_are_reported_not_raised(tmp_path: Path, harness: HarnessInfo) -> None:
    found = check_feature(tmp_path, [harness])
    for name in ("spec.md", "plan.md", "tasks.md", "team-build.md", "scenarios.json"):
        assert any(item.startswith(name) for item in found), name


def test_criterion_without_scenario_and_task_is_found_for_a_new_criterion(
    feature: Path, harness: HarnessInfo, edit: Edit
) -> None:
    edit(feature / "spec.md", "### Invariants", "### Invariants")
    edit(feature / "spec.md", "- [ ] AC-02:", "- [ ] AC-03: algo novo e observável.\n- [ ] AC-02:")
    found = _problems(feature, harness)
    assert any(p.startswith("scenarios.json") and "AC-03" in p for p in found)
    assert any(p.startswith("tasks.md") and "AC-03" in p for p in found)


def test_scenarios_file_can_be_checked_after_json_edit(feature: Path, harness: HarnessInfo) -> None:
    path = feature / "scenarios.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["scenarios"][1]["id"] = "S-01"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert any("duas vezes" in p for p in _problems(feature, harness))


def test_section_lists_agree_with_the_templates(repo: Path) -> None:
    templates = repo / PRESET_TEMPLATES
    assert tuple(md.titles((templates / "spec-template.md").read_text(encoding="utf-8"), 3)) == SPEC_HEADINGS
    assert tuple(md.titles((templates / "plan-template.md").read_text(encoding="utf-8"), 2)) == PLAN_HEADINGS
    assert tuple(md.titles((templates / "tasks-template.md").read_text(encoding="utf-8"), 2)) == TASKS_HEADINGS


def test_an_untouched_template_is_not_ready(repo: Path, harness: HarnessInfo, tmp_path: Path) -> None:
    for name in ("spec", "plan", "tasks"):
        (tmp_path / f"{name}.md").write_text(
            (repo / PRESET_TEMPLATES / f"{name}-template.md").read_text(encoding="utf-8")
        )
    (tmp_path / "team-build.md").write_text((FIXTURES / "team-build-template.md").read_text(encoding="utf-8"))
    (tmp_path / "scenarios.json").write_text((FIXTURES / "scenarios-template.json").read_text(encoding="utf-8"))
    found = check_feature(tmp_path, [harness])
    assert any("marcador" in p for p in found)
