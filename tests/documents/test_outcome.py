"""Defeito, limite e "não rodou" são decididos pelo código; a prova de que rodou vem da conversa gravada (B-19)."""

from __future__ import annotations

import json
import shlex
from datetime import UTC, datetime
from pathlib import Path

import pytest

from factory.contracts import Decision, EvidenceRecord, LimitKind, Scenario, ScenarioKind, ScenarioStatus, ShellRun
from factory.documents.outcome import Attempt, Outcome, classify, decide, proof_problem, recorder_calls

RECORDER = "/assets/team-factory/skills/acceptance-testing/scripts/record_scenario.py"
OUT = Path("/work/.factory-out")
NOW = datetime(2026, 12, 14, tzinfo=UTC)
ACTIVE = {LimitKind.LOCAL_PORT: "a proteção dos agentes não deixa abrir porta local"}


def scenario(needs: tuple[LimitKind, ...] = ()) -> Scenario:
    return Scenario("CMD-test-1", "test", ScenarioKind.COMMAND, "t", "s", "sai com 0", command=("go", "test", "./..."),
                    needs=needs)  # fmt: skip


def record(attempt: int = 1, code: int | None = 0, timed_out: bool = False, spawn: str | None = None) -> EvidenceRecord:
    path = f"step-1/CMD-test-1/attempt-{attempt}.json"
    return EvidenceRecord(path, "a" * 64, "s" * 40, ("go", "test", "./..."), NOW, NOW, code, timed_out, spawn)


def run(argv: tuple[str, ...] = ("go", "test", "./..."), attempt: int = 1, code: int = 0, sid: str = "CMD-test-1",
        prefix: str = "", failed: bool = False) -> ShellRun:  # fmt: skip
    line = shlex.join(["python3", RECORDER, "--id", sid, "--out-dir", ".factory-out", "--", *argv])
    answer = {"record": str(OUT / sid / f"attempt-{attempt}.json"), "exit_code": code, "timed_out": False,
              "attempt": attempt}  # fmt: skip
    return ShellRun(prefix + line, json.dumps(answer), failed)


# --------------------------------------------------------------------------- classificação


def test_passed_only_when_every_attempt_has_the_expected_exit() -> None:
    assert classify(scenario(), [Attempt(record(), "")], {}, False).outcome is Outcome.PASSED
    mixed = [Attempt(record(1), ""), Attempt(record(2, 1), "--- FAIL")]
    assert classify(scenario(), mixed, {}, False).status is ScenarioStatus.FAILED


@pytest.mark.parametrize(("code", "timed_out", "spawn"), [(1, False, None), (None, True, None), (None, False, "nope")])
def test_wrong_exit_timeout_or_program_that_did_not_open_is_a_defect(
    code: int | None, timed_out: bool, spawn: str | None
) -> None:
    found = classify(scenario(), [Attempt(record(code=code, timed_out=timed_out, spawn=spawn), "")], {}, False)
    assert (found.outcome, found.status, found.limit) == (Outcome.FAILED, ScenarioStatus.FAILED, None)


def test_a_known_limit_blocks_without_running_and_carries_the_reason() -> None:
    found = classify(scenario((LimitKind.LOCAL_PORT,)), [], ACTIVE, False)
    assert (found.outcome, found.status) == (Outcome.KNOWN_LIMIT, ScenarioStatus.BLOCKED)
    assert found.limit is not None and found.limit.kind is LimitKind.LOCAL_PORT


def test_a_need_that_is_not_active_runs_normally() -> None:
    assert classify(scenario((LimitKind.LOCAL_PORT,)), [Attempt(record(), "")], {}, False).outcome is Outcome.PASSED


@pytest.mark.parametrize(
    "output",
    [
        "listen tcp 127.0.0.1:0: bind: Operation not permitted",
        "go: example.com/x@v1: module lookup disabled by GOPROXY=off",
        "proxy: host is not on the allow list",
    ],
)
def test_a_failure_with_an_environment_signal_is_only_suspected_and_never_a_limit(output: str) -> None:
    found = classify(scenario(), [Attempt(record(code=1), f"--- FAIL\n{output}\n")], ACTIVE, False)
    assert (found.outcome, found.status, found.limit) == (Outcome.SUSPECTED, ScenarioStatus.BLOCKED, None)
    assert found.signal == output


def test_the_person_accepted_the_limit_for_this_scenario_and_sha() -> None:
    attempt = Attempt(record(code=1), "bind: operation not permitted")
    found = classify(scenario(), [attempt], {}, True)
    assert found.outcome is Outcome.KNOWN_LIMIT and found.limit is not None
    assert found.limit.kind is LimitKind.LOCAL_PORT and "a pessoa confirmou" in found.limit.detail


def test_no_record_is_not_run() -> None:
    assert classify(scenario(), [], {}, False).outcome is Outcome.NOT_RUN


@pytest.mark.parametrize(
    ("outcomes", "reservations", "decision"),
    [
        ([Outcome.PASSED], False, Decision.APPROVE),
        ([Outcome.PASSED], True, Decision.RESERVATIONS),
        ([Outcome.PASSED, Outcome.KNOWN_LIMIT], False, Decision.RESERVATIONS),
        ([Outcome.KNOWN_LIMIT, Outcome.NOT_RUN], False, Decision.INCONCLUSIVE),
        ([Outcome.NOT_RUN, Outcome.SUSPECTED], False, Decision.LIMIT_SUSPECTED),
        ([Outcome.SUSPECTED, Outcome.FAILED], True, Decision.REJECT),
        ([], False, Decision.APPROVE),
    ],
)
def test_the_decision_follows_the_precedence(outcomes: list[Outcome], reservations: bool, decision: Decision) -> None:
    assert decide(outcomes, reservations) is decision


# --------------------------------------------------------------------------- B-19


def test_a_record_backed_by_the_saved_conversation_is_proof() -> None:
    calls = recorder_calls([run(code=1), run(attempt=2, code=0)])
    records = [record(1, 1), record(2, 0)]
    assert proof_problem("CMD-test-1", ("go", "test", "./..."), records, calls, OUT) is None


@pytest.mark.parametrize(
    "shell",
    [
        run(prefix="cd /tmp && "),
        run(argv=("go", "test", "./...", ">", "x")),  # já entre aspas pelo join: é só argumento, e não o confirmado
        ShellRun("python3 " + RECORDER + " --id CMD-test-1 --out-dir .factory-out -- go test ./... | tee x", "", False),
        ShellRun("python3 " + RECORDER + " --id CMD-test-1 --out-dir $OUT -- go test ./...", "", False),
        ShellRun("python3 " + RECORDER + " --id CMD-test-1 --id S-01 --out-dir o -- go test ./...", "", False),
        ShellRun("python3 " + RECORDER + " --id CMD-test-1 --out-dir o --evil 1 -- go test ./...", "", False),
        run(failed=True),
    ],
)
def test_anything_but_a_clean_recorder_call_does_not_prove(shell: ShellRun) -> None:
    calls = recorder_calls([shell])
    assert proof_problem("CMD-test-1", ("go", "test", "./..."), [record(1, 0)], calls, OUT) is not None


def test_a_record_written_without_the_recorder_in_the_conversation_is_refused() -> None:
    problem = proof_problem("CMD-test-1", ("go", "test", "./..."), [record(1, 0)], [], OUT)
    assert problem is not None and "não mostra a tentativa 1" in problem


def test_another_command_is_refused_even_if_it_exits_zero() -> None:
    calls = recorder_calls([run(argv=("go", "vet", "./..."))])
    problem = proof_problem("CMD-test-1", ("go", "test", "./..."), [record(1, 0)], calls, OUT)
    assert problem is not None and "outro comando" in problem


def test_an_exit_code_edited_after_the_run_is_refused() -> None:
    calls = recorder_calls([run(code=1)])
    problem = proof_problem("CMD-test-1", ("go", "test", "./..."), [record(1, 0)], calls, OUT)
    assert problem is not None and "não é a que a conversa mostra" in problem


def test_a_deleted_and_redone_attempt_is_refused() -> None:
    calls = recorder_calls([run(code=1), run(code=0)])  # a primeira sumiu do disco e foi refeita
    problem = proof_problem("CMD-test-1", ("go", "test", "./..."), [record(1, 0)], calls, OUT)
    assert problem is not None and "apagada e refeita" in problem


def test_a_run_in_the_conversation_without_a_record_is_refused() -> None:
    calls = recorder_calls([run(code=1), run(attempt=2)])
    problem = proof_problem("CMD-test-1", ("go", "test", "./..."), [record(2, 0)], calls, OUT)
    assert problem is not None and "não está na evidência" in problem


def test_a_record_out_of_the_evidence_folder_is_refused() -> None:
    calls = recorder_calls([run()])
    problem = proof_problem("CMD-test-1", ("go", "test", "./..."), [record(1, 0)], calls, Path("/outra"))
    assert problem is not None and "fora da pasta" in problem


def test_without_a_confirmed_command_only_the_run_is_checked() -> None:
    calls = recorder_calls([run(argv=("python3", "-m", "pytest"), sid="CMD-test-1")])
    assert proof_problem("CMD-test-1", None, [record(1, 0)], calls, OUT) is None
