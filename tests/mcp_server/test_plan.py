"""Objetivo, comandos, riscos e crítica no caminho até o plano aprovado (B-06, B-09 a B-13, B-18), e o histórico local.

Cliente real do SDK, em memória, nos dois modos de levar o form. O registro e o Git são reais.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp_types import Implementation

from factory.contracts import INSTALL_COMMAND, InboxKind, Limit, LimitKind, RiskKind
from factory.documents import critique as critiques
from factory.mcp_server import desk as desk_module
from factory.mcp_server import person as person_module
from factory.mcp_server.person import build_refusal_server
from factory.registry import open_executor_registry, open_person_registry
from tests.mcp_server.test_person import APPROVED, PLAN, TEAM, FakeClock, Room, accept, criticize, respond

COMMANDS = (
    "| Uso | Comando | Precisa de |\n|---|---|---|\n| install | `go mod download` | — |\n"
    "| test | `go test ./...` | — |\n| check | `go vet ./...` | — |\n"
)
RISKS = (
    "| ID | Tipo | Decisão | Quem decidiu | Data | Evidência contra | O que pode acontecer | Como conferir |\n"
    "|---|---|---|---|---|---|---|---|\n"
    "| R-01 | security | o arquivo fica legível a outras contas | pessoa | 2026-12-14 | nenhuma | vazamento | "
    "ler as permissões |\n"
    "| R-02 | data_loss | sem cópia antes de gravar | pessoa | 2026-12-14 | nenhuma | perder itens | "
    "gravar duas vezes |\n"
    "| R-03 | other | arquivo lido inteiro | pessoa | 2026-12-14 | nenhuma | lentidão | ler 3 itens |\n"
)
FULL_PLAN = PLAN.replace("## Ambiente e verificação\n\nNenhum.\n", f"## Ambiente e verificação\n\n{COMMANDS}").replace(
    "### Riscos assumidos\n\nNenhum.\n", f"### Riscos assumidos\n\n{RISKS}"
)
ALL_RISKS = {"assumo_r_01": True, "assumo_r_02": True}


@pytest.fixture(params=["legacy", "2026-07-28"])
def room(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Room:
    monkeypatch.setattr(desk_module, "check_feature", lambda folder, harnesses: ())
    monkeypatch.setattr(person_module, "TEST_VERSION", None)
    return Room(tmp_path, request.param)


def approved(room: Room, run_id: str) -> bool:
    run = room.registry.get_run(run_id)
    return run is not None and run.plan is not None


# --------------------------------------------------------------------------- check_plan (B-09, B-18)


def test_check_plan_shows_the_goal_the_commands_the_risks_and_what_will_not_be_verified(room: Room) -> None:
    run_id = room.draft(FULL_PLAN)
    room.packages.found = [Limit(LimitKind.PACKAGES, "a factory ainda não confere idade e licença com `go`")]
    data = room.call("check_plan", {"run_id": run_id})["data"]
    assert (data["ready"], data["goal"], data["next_step"]) == (True, "listar os runs", "review_spec")
    assert data["commands"]["install"] == {"argv": ["go", "mod", "download"], "needs": []}
    assert [item["argv"] for item in data["commands"]["test"]] == [["go", "test", "./..."]]
    assert [(item["id"], item["kind"]) for item in data["risks"]] == [
        ("R-01", "security"), ("R-02", "data_loss"), ("R-03", "other")
    ]  # fmt: skip
    assert "a factory ainda não confere idade e licença com `go`" in data["not_verified"]
    assert room.forms == []


def test_check_plan_before_the_constitution_is_approved_is_out_of_order(room: Room) -> None:
    run_id = room.draft()
    (room.project / ".specify" / "memory" / "constitution.md").write_text("# outra\n", encoding="utf-8")
    error = room.call("check_plan", {"run_id": run_id})["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "commit_constitution")


# --------------------------------------------------------------------------- review_spec (B-13)


def test_review_spec_freezes_a_copy_asks_the_executor_and_shows_the_findings(room: Room) -> None:
    run_id = room.draft(criticized=False)
    first = room.call("review_spec", {"run_id": run_id})["data"]
    assert (first["status"], first["next_step"], first["findings"]) == ("started", "review_spec", [])
    place = critiques.folder_of(room.home / "runs" / run_id, first["files_sha256"])
    folder = room.project / "specs" / TEAM.feature
    assert (place / "files" / "spec.md").read_bytes() == (folder / "spec.md").read_bytes()
    assert (place / "files" / "spec.md").stat().st_mode & 0o777 == 0o600
    (item,) = room.executor.take_inbox(room.executor.acquire(run_id))
    assert (item.kind, item.payload) == (InboxKind.SPEC_REVIEW, {"files_sha256": first["files_sha256"]})
    assert run_id in room.launcher.started

    again = room.call("review_spec", {"run_id": run_id})["data"]
    assert again["status"] == "started" and again["files_sha256"] == first["files_sha256"]
    finding = {"severity": "important", "file": "spec.md", "problem": "AC-02 sem cenário", "suggestion": "crie S-03"}
    criticize(room.home, run_id, folder, {"summary": "Um achado.", "findings": [finding]})
    done = room.call("review_spec", {"run_id": run_id})["data"]
    assert (done["status"], done["summary"], done["findings"], done["next_step"]) == (
        "done", "Um achado.", [finding], "plan"
    )  # fmt: skip
    assert room.forms == []


def test_a_failed_critique_is_asked_again(room: Room) -> None:
    run_id = room.draft(criticized=False)
    folder = room.project / "specs" / TEAM.feature
    criticize(room.home, run_id, folder, {"status": "failed", "summary": "", "error": "a cota do harness acabou"})
    data = room.call("review_spec", {"run_id": run_id})["data"]
    assert (data["status"], data["previous_error"]) == ("started", "a cota do harness acabou")
    assert room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["error"]["next_step"] == "review_spec"


def test_a_draft_with_a_critique_asked_revives_the_executor(room: Room) -> None:
    run_id = room.draft(criticized=False)
    room.call("review_spec", {"run_id": run_id})
    room.launcher.started.clear()
    room.call("run_status", {"run_id": run_id})
    assert room.launcher.started == [run_id]


def test_without_the_critique_of_these_same_files_the_plan_is_not_shown(room: Room) -> None:
    run_id = room.draft()
    (room.project / "specs" / TEAM.feature / "tasks.md").write_text("mudou depois da crítica\n", encoding="utf-8")
    error = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED))["error"]
    assert (error["code"], error["next_step"]) == ("wrong_state", "review_spec")
    assert room.forms == [] and not approved(room, run_id)


# --------------------------------------------------------------------------- confirm_plan (B-06, B-11, B-13, B-18)


def test_the_plan_form_shows_goal_commands_risks_critique_team_and_gates(room: Room) -> None:
    run_id = room.draft(FULL_PLAN, criticized=False)
    finding = {"severity": "minor", "file": "plan.md", "problem": "R-03 sem medida", "suggestion": "meça"}
    criticize(room.home, run_id, room.project / "specs" / TEAM.feature, {"findings": [finding]})
    room.packages.found = [Limit(LimitKind.PACKAGES, "a factory ainda não confere idade e licença com `go`")]
    room.call("confirm_plan", {"run_id": run_id}, respond("cancel"))
    (form,) = room.forms
    text = form.message
    for expected in (
        "Objetivo: listar os runs",
        "- install: go mod download",
        "- test: go test ./...",
        "- check: go vet ./...",
        "não será verificado: a factory ainda não confere idade e licença com `go`",
        "- R-01 (security) (marque a caixa dele)",
        "- R-03 (other): arquivo lido inteiro",
        "Nada material.",
        "[minor] plan.md: R-03 sem medida",
        "- developer-factory: claude-code, opus",
        "Gates:",
    ):
        assert expected in text, expected
    fields = form.requested_schema["properties"]
    assert {name: item["default"] for name, item in fields.items()} == {
        "aprovar_plano": False, "aprovar_time": False, "review_gate": "manual", "uat_gate": "manual",
        "assumo_r_01": False, "assumo_r_02": False,
    }  # fmt: skip


@pytest.mark.parametrize("boxes", [{}, {"assumo_r_01": True}, {"assumo_r_02": True}])
def test_each_security_or_data_loss_risk_needs_its_own_box(room: Room, boxes: dict[str, bool]) -> None:
    run_id = room.draft(FULL_PLAN)
    body = room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED, **boxes))
    assert body["error"]["code"] == "not_confirmed" and "R-0" in body["error"]["message"]
    assert not approved(room, run_id) and room.launcher.started == []


def test_with_every_box_the_plan_keeps_the_commands_and_the_risks(room: Room) -> None:
    run_id = room.draft(FULL_PLAN)
    assert room.call("confirm_plan", {"run_id": run_id}, accept(**APPROVED, **ALL_RISKS))["ok"]
    run = room.registry.get_run(run_id)
    assert run is not None and run.plan is not None and run.plan.commands is not None
    assert run.plan.commands.install is not None and run.plan.commands.install.argv == ("go", "mod", "download")
    assert [risk.kind for risk in run.plan.risks] == [RiskKind.SECURITY, RiskKind.DATA_LOSS, RiskKind.OTHER]


def test_the_registry_checks_the_boxes_again(room: Room) -> None:
    """Mesmo que o servidor deixasse passar, o registro recusa a aprovação sem a confirmação de cada risco."""
    from factory.contracts import InvalidContractError, PersonAnswer, StaleShaError

    run_id = room.draft(FULL_PLAN)
    subject = room.desk.plan_subject(run_id)
    decision = subject.decision
    for fields in ({}, {"risk:R-01": "assumido"}, {"risk:R-01": "assumido", "risk:R-02": "sim"}):
        answer = PersonAnswer(
            decision.decision_id, decision.subject_sha256, "aprovar", fields, "claude-code", room.clock.now()
        )
        with pytest.raises((InvalidContractError, StaleShaError)):
            room.registry.answer(answer)
    assert not approved(room, run_id)
    fields = {"risk:R-01": "assumido", "risk:R-02": "assumido"}
    room.registry.answer(
        PersonAnswer(decision.decision_id, decision.subject_sha256, "aprovar", fields, "x", room.clock.now())
    )
    assert approved(room, run_id)


# --------------------------------------------------------------------------- enable_history


def test_without_docker_there_is_nothing_to_offer(room: Room) -> None:
    room.history_setup.has_docker = False
    data = room.call("enable_history", {}, accept(confirmar=True))["data"]
    assert (data["history"], data["start_command"]) == ("no_docker", None)
    assert room.forms == [] and not room.history_setup.written


def test_enable_history_asks_writes_the_keys_and_hands_back_the_command(room: Room) -> None:
    for person in (respond("decline"), accept(confirmar=False), None):
        assert room.call("enable_history", {}, person)["ok"] is False
    assert not room.history_setup.written
    data = room.call("enable_history", {}, accept(confirmar=True))["data"]
    assert room.history_setup.written and data["history"] == "starting"
    assert data["start_command"][:2] == ["docker", "compose"] and "Rode start_command" in data["message"]
    forms = len(room.forms)
    room.history_setup.state = "keys_rejected"
    rejected = room.call("enable_history", {}, accept(confirmar=True))["data"]
    assert rejected["history"] == "keys_rejected" and "apagar" in rejected["ways_out"]
    room.history_setup.state = "on"
    on = room.call("enable_history", {})["data"]
    assert (on["history"], on["start_command"], on["ways_out"]) == ("on", None, None)
    assert len(room.forms) == forms  # com as senhas prontas, não há o que perguntar


# --------------------------------------------------------------------------- registro de outra versão


def old_registry(home: Path, runs: int) -> None:
    home.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(home / "factory.db") as connection:
        connection.execute("CREATE TABLE runs (run_id TEXT)")
        connection.executemany("INSERT INTO runs VALUES (?)", [(f"r-{n}",) for n in range(runs)])
        connection.execute("PRAGMA user_version = 1")


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_an_old_registry_reaches_the_person_as_plain_text(tmp_path: Path, mode: str) -> None:
    home = tmp_path / "factory"
    old_registry(home, 2)
    with pytest.raises(Exception) as refused:
        open_person_registry(home, FakeClock())
    server = build_refusal_server(refused.value)

    async def talk() -> tuple[str, Any, Any]:
        info = Implementation(name="claude-code", version="1")
        async with Client(server, mode=mode, client_info=info) as client:
            status = await client.call_tool("project_status", {"project_path": str(tmp_path)})
            other = await client.call_tool("run_status", {})
            return client.instructions or "", status, other

    instructions, status, other = anyio.run(talk)
    error = status.structured_content["error"]
    assert error["code"] == "unavailable" and other.structured_content["error"] == error
    text = error["message"]
    print(f"\nTEXTO DA RECUSA:\n{text}\n")
    assert text.startswith("A factory não abriu o registro deste Mac. O registro ")
    assert "versão anterior da factory e tem 2 runs" in text and "continuam lá, inteiros" in text
    assert text.endswith(INSTALL_COMMAND) and "Tirar" in text and "Traceback" not in text
    assert text in server.instructions and "Diga isso à pessoa" in (server.instructions or "")
    assert mode != "legacy" or text in instructions  # o modo novo não leva as instruções na abertura
    with sqlite3.connect(home / "factory.db") as connection:  # nada mudou no banco antigo
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1


def test_the_executor_registry_still_refuses_the_old_one(tmp_path: Path) -> None:
    old_registry(tmp_path / "f", 1)
    with pytest.raises(Exception, match="versão anterior"):
        open_executor_registry(tmp_path / "f", FakeClock())


def test_the_critique_payload_never_carries_more_than_the_key(room: Room) -> None:
    run_id = room.draft(criticized=False)
    data = room.call("review_spec", {"run_id": run_id})["data"]
    asked = json.loads(
        (critiques.folder_of(room.home / "runs" / run_id, data["files_sha256"]) / "asked.json").read_text()
    )
    assert asked == {"files_sha256": data["files_sha256"], "request": 1}
