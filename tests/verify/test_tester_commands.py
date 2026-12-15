"""TestVerifier: comandos confirmados, prova pela conversa gravada (B-19), classificação e riscos assumidos."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from verify_support import CMD_TEST, FakeGit, FakeRedactor, OutWorld, conversation, recorder_line, write_attempt

from factory.assets import assets_dir
from factory.contracts import (
    AssumedRisk,
    Decision,
    LimitKind,
    RiskKind,
    RiskOutcome,
    ScenarioStatus,
    ShellRun,
    StepName,
    VerdictRecord,
    VerdictStatus,
)
from factory.verify import TestVerifier
from factory.verify.tester import NO_TEST

RISK = AssumedRisk("R-01", RiskKind.OTHER, "seguir", "Ana", date(2026, 12, 10), "nada", "lento", "medir o tempo")
PORT = replace(CMD_TEST, id="CMD-test-2", command=("app", "serve"), needs=(LimitKind.LOCAL_PORT,))


def collect(
    tw: OutWorld, redactor: FakeRedactor, runs: tuple[ShellRun, ...] | None = None, **ctx: Any
) -> VerdictRecord:
    outcome = tw.world.outcome(StepName.TEST, None, shell_runs=tw.runs() if runs is None else runs)
    return TestVerifier(assets_dir(), redactor, FakeGit()).collect(tw.ctx(**ctx), (outcome,))


def valid(record: VerdictRecord) -> Any:
    assert record.status is VerdictStatus.VALID, record.reason
    return record.verdict


def invalid(record: VerdictRecord, *words: str) -> None:
    assert record.status is VerdictStatus.INVALID and record.verdict is None
    assert all(word in (record.reason or "") for word in words), record.reason


# --------------------------------------------------------------------------- o prompt


def test_the_prompt_has_the_exact_recorder_line_of_each_command_and_scenario(tester_world: OutWorld) -> None:
    ctx = tester_world.ctx(commands=(CMD_TEST, PORT), limits=(LimitKind.LOCAL_PORT,), risks=(RISK,))
    (task,) = TestVerifier(assets_dir(), FakeRedactor()).next_tasks(ctx, ()).tasks
    assert f"- CMD-test-1: `{recorder_line('CMD-test-1', ('app', 'test'))}`" in task.prompt
    assert f"- S-01: `{recorder_line('S-01', ('app', 'runs'))}`" in task.prompt
    assert "- CMD-test-2: do not run it" in task.prompt and "app serve" not in task.prompt
    assert "risks.json" in task.prompt and "R-01: medir o tempo." in task.prompt
    assert "600000" in task.prompt and "&&" in task.prompt


def test_the_prompt_says_when_there_is_no_command(tester_world: OutWorld) -> None:
    (task,) = TestVerifier(assets_dir(), FakeRedactor()).next_tasks(tester_world.ctx(commands=()), ()).tasks
    assert "The plan confirmed no project command." in task.prompt and "risks.json" not in task.prompt


# --------------------------------------------------------------------------- o código decide


def test_the_status_comes_from_the_record_and_not_from_what_the_agent_said(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    write_attempt(tw.out, "S-01", 1, exit_code=1)  # o relatório continua dizendo "passed"
    verdict = valid(collect(tw, redactor))
    assert verdict.decision is Decision.REJECT
    assert [c.status for c in verdict.criteria] == [ScenarioStatus.FAILED, ScenarioStatus.BLOCKED]
    assert "S-01" in (verdict.criteria[1].reason or "")
    assert [f.location for f in verdict.findings] == ["S-01"]


def test_a_failed_command_rejects_with_a_finding_of_the_command(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    write_attempt(tw.out, "CMD-test-1", 1, exit_code=1, command=CMD_TEST.command, stdout="--- FAIL: TestRuns\n")
    verdict = valid(collect(tw, redactor))
    assert verdict.decision is Decision.REJECT
    (finding,) = verdict.findings
    assert finding.title == "Comando CMD-test-1 falhou" and finding.criterion is None
    assert verdict.commands[0].observed == "saiu com 1"


def test_an_environment_signal_only_asks_the_person(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    text = "listen tcp 127.0.0.1:0: bind: operation not permitted\n"
    write_attempt(tw.out, "CMD-test-1", 1, exit_code=1, command=CMD_TEST.command, stdout=text)
    verdict = valid(collect(tw, redactor))
    assert verdict.decision is Decision.LIMIT_SUSPECTED
    (command,) = verdict.commands
    assert (command.status, command.limit) == (ScenarioStatus.BLOCKED, None)
    assert "operation not permitted" in (command.reason or "")


def test_the_person_said_it_is_a_limit_for_this_sha_and_it_becomes_reservations(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    text = "bind: operation not permitted\n"
    write_attempt(tw.out, "CMD-test-1", 1, exit_code=1, command=CMD_TEST.command, stdout=text)
    head = tw.ctx().shas.head
    verdict = valid(collect(tw, redactor, accepted_limits=(f"CMD-test-1@{head}",)))
    assert verdict.decision is Decision.RESERVATIONS
    assert verdict.commands[0].limit is not None and verdict.commands[0].status is ScenarioStatus.BLOCKED
    other = valid(collect(tw, redactor, accepted_limits=("CMD-test-1@" + "0" * 40,)))
    assert other.decision is Decision.LIMIT_SUSPECTED  # vale só para aquele commit


def test_a_known_limit_is_not_run_and_gives_reservations(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    verdict = valid(collect(tester_world, redactor, commands=(CMD_TEST, PORT), limits=(LimitKind.LOCAL_PORT,)))
    assert verdict.decision is Decision.RESERVATIONS
    blocked = verdict.commands[1]
    assert (blocked.status, blocked.records) == (ScenarioStatus.BLOCKED, ())
    assert blocked.limit is not None and blocked.limit.kind is LimitKind.LOCAL_PORT
    assert any("CMD-test-2" in text for text in verdict.not_verified)


def test_a_project_without_a_test_command_is_not_verified_and_never_a_false_failure(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    shutil.rmtree(tw.out / "CMD-test-1")
    verdict = valid(collect(tw, redactor, commands=()))
    assert verdict.decision is Decision.RESERVATIONS and verdict.findings == ()
    assert verdict.not_verified[0] == NO_TEST


def test_the_reservations_of_the_context_are_kept(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    note = "dependências: a factory ainda não confere idade, licença e falhas conhecidas com `go`"
    verdict = valid(collect(tester_world, redactor, reservations=(note,)))
    assert verdict.decision is Decision.RESERVATIONS and note in verdict.not_verified


# --------------------------------------------------------------------------- B-19


def test_a_command_that_did_not_run_through_the_recorder_is_invalid(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    shutil.rmtree(tw.out / "CMD-test-1")
    invalid(collect(tw, redactor), "CMD-test-1", "não rodou pelo gravador")


def test_a_record_written_by_hand_is_not_proof(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    runs = tuple(item for item in tw.runs() if "CMD-test-1" not in item.command)
    invalid(collect(tw, redactor, runs), "CMD-test-1", "conversa gravada")


def test_another_command_than_the_confirmed_one_is_refused(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    write_attempt(tw.out, "CMD-test-1", 1, command=("app", "--version"))
    invalid(collect(tw, redactor), "CMD-test-1", "outro comando")


def test_a_command_chained_with_another_in_the_shell_is_not_proof(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    tw = tester_world
    runs = tuple(
        replace(item, command=f"cd /tmp && {item.command}") if "CMD-test-1" in item.command else item
        for item in tw.runs()
    )
    invalid(collect(tw, redactor, runs), "CMD-test-1")


def test_an_exit_code_edited_after_the_run_is_refused(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    runs = tw.runs()
    path = tw.out / "CMD-test-1" / "attempt-1.json"
    data = json.loads(path.read_text())
    write_attempt(tw.out, "CMD-test-1", 1, exit_code=0, command=CMD_TEST.command)
    edited = tuple(
        replace(item, output=item.output.replace('"exit_code": 0', '"exit_code": 1'))
        if "CMD-test-1" in item.command
        else item
        for item in runs
    )
    assert data["exit_code"] == 0
    invalid(collect(tw, redactor, edited), "CMD-test-1", "a conversa mostra")


def test_an_acceptance_scenario_needs_its_proof_too(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    runs = tuple(item for item in tw.runs() if "S-01" not in item.command)
    invalid(collect(tw, redactor, runs), "S-01")


def test_a_record_run_elsewhere_is_refused(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    tw = tester_world
    path = tw.out / "CMD-test-1" / "attempt-1.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps(data | {"cwd": "/tmp"}))
    invalid(collect(tw, redactor), "fora da pasta")


def test_the_conversation_from_disk_matches_what_the_harness_would_record(tester_world: OutWorld) -> None:
    runs = conversation(tester_world.out)
    assert {item.command.split(" --id ")[1].split()[0] for item in runs} == {"S-01", "S-02", "CMD-test-1"}


# --------------------------------------------------------------------------- riscos assumidos


def risks(tw: OutWorld, *items: dict[str, str]) -> None:
    (tw.out / "risks.json").write_text(json.dumps({"risks": list(items)}))


@pytest.mark.parametrize(
    ("said", "outcome", "decision"),
    [
        ("not_happened", RiskOutcome.NOT_HAPPENED, Decision.APPROVE),
        ("happened", RiskOutcome.HAPPENED, Decision.RESERVATIONS),
        ("not_verified", RiskOutcome.NOT_VERIFIED, Decision.RESERVATIONS),
    ],
)
def test_each_assumed_risk_is_recorded_with_what_the_tester_saw(
    tester_world: OutWorld, redactor: FakeRedactor, said: str, outcome: RiskOutcome, decision: Decision
) -> None:
    risks(tester_world, {"id": "R-01", "outcome": said, "observed": "levou 2 s"})
    verdict = valid(collect(tester_world, redactor, risks=(RISK,)))
    assert verdict.decision is decision
    assert [(r.risk_id, r.outcome, r.observed) for r in verdict.risks] == [("R-01", outcome, "levou 2 s")]


def test_a_risk_without_a_report_is_not_verified_and_never_not_happened(
    tester_world: OutWorld, redactor: FakeRedactor
) -> None:
    verdict = valid(collect(tester_world, redactor, risks=(RISK,)))
    assert verdict.risks[0].outcome is RiskOutcome.NOT_VERIFIED
    assert verdict.decision is Decision.RESERVATIONS
    assert any(text.startswith("risco R-01: não verificado") for text in verdict.not_verified)


@pytest.mark.parametrize(
    "items",
    [
        [{"id": "R-09", "outcome": "happened"}],
        [{"id": "R-01", "outcome": "maybe"}],
    ],
)
def test_a_risk_report_out_of_the_plan_is_invalid(
    tester_world: OutWorld, redactor: FakeRedactor, items: list[dict[str, str]]
) -> None:
    risks(tester_world, *items)
    invalid(collect(tester_world, redactor, risks=(RISK,)), "risks.json")


def test_an_unreadable_risk_report_is_invalid(tester_world: OutWorld, redactor: FakeRedactor) -> None:
    (tester_world.out / "risks.json").write_text("{não")
    invalid(collect(tester_world, redactor, risks=(RISK,)), "risks.json")
